"""the flavour pass. no network: every test drives a recording fake provider.

what these lock down is the design, not the prose: the two-stage order, the
cache, lineage awareness, and the guarantee that nothing here is reachable from
a tick.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from mores import db
from mores.config import FlavorCfg, HistoryCfg
from mores.engine import Simulation
from mores.flavor import (
    FlavorPass,
    FlavorStore,
    _drifted_phonology,
    profile_contradictions,
    profile_deficiencies,
    profile_fit,
    sounds_in,
)
from mores.history import PostgresSink
from mores.providers import Completion, OutputLimitError, ProviderError

from .conftest import tiny_config

DSN = os.environ.get("MORES_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="MORES_TEST_DATABASE_URL is not set")

TABLES = [
    "ecology_snapshot",
    "community_snapshot",
    "life_snapshot",
    "run_checkpoint",
    "settlement_region", "region",
    "flavor_text", "voice_profile", "trait_variant", "narrative_principal",
    "narrative_cause", "narrative_event", "culture_census", "culture_snapshot",
    "trait_change", "settlement_event", "life_event", "settlement", "run",
    "schema_migrations",
]


class FakeProvider:
    """records every call and answers from the schema it is handed."""

    name = "fake"
    model = "fake-model"

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.counter = 0

    @staticmethod
    def dimension_code(prompt: str) -> str:
        """a short deterministic token per dimension.

        variant ids restart per dimension, so a fake that names from the id alone
        produces the same name in two dimensions — which the run-scoped
        uniqueness guard correctly rejects. a real model has the same obligation.
        """
        import re

        m = re.search(r"they are all forms of ([a-z0-9 ]+)", prompt)
        return str(sum(ord(c) for c in (m.group(1) if m else "x")))

    def complete(self, system, prompt, schema, max_tokens) -> Completion:
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        keys = schema.get("properties", {})
        if "phonology" in keys:
            self.counter += 1
            n = self.counter
            return Completion(data={
                "phonology": {
                    "syllable_shapes": [f"CV{n}", "CVC", "CVCC"],
                    "consonants": ["k", "t", "p", "th", "sh", "z", "n", "r", "w"],
                    "vowels": ["a", "e", "i"],
                    "favoured_sounds": [f"k{n}", "th", "s", "r", "n", "a", "e"],
                    "avoided_sounds": ["b"],
                    "minimalist": False,
                    "feel": f"voice number {n}",
                },
                "naming": {
                    "practice_names": "compound of act and place",
                    "personal_names": "given plus parent's given",
                    "conventions": ["epithet after a deed"],
                    "name_shape": {"words_min": 1, "words_max": 3,
                                   "syllables_min": 1, "syllables_max": 3},
                },
                "register": "plain and concrete",
            })
        if "deviations" in keys:
            return Completion(data={
                "deviations": "vowels lengthened; the k softened",
                "sounds_taken_up": [], "sounds_given_up": [], "sound_shifts": [],
            })
        if "labels" in keys:
            labels = []
            for line in prompt.splitlines():
                if line.startswith("- variant "):
                    vid = int(line.split()[2].rstrip(":"))
                    labels.append({
                        "variant_id": vid,
                        "label": f"named-{self.dimension_code(prompt)}-{vid}",
                        "note": "changed",
                    })
            return Completion(data={"labels": labels})
        raise AssertionError(f"unexpected schema: {list(keys)}")


@pytest.fixture
def conn():
    connection = db.connect(DSN)
    with connection.cursor() as cur:
        for table in TABLES:
            cur.execute(f"drop table if exists {table} cascade")
    connection.commit()
    db.migrate(connection)
    yield connection
    connection.close()


def logged_run(conn, years=200, **culture):
    cfg = tiny_config(5, 6, 7, **culture)
    cfg = replace(
        cfg,
        history=HistoryCfg(enabled=True, census_every=25),
        flavor=FlavorCfg(provider="anthropic", batch_size=8, min_peak_holders=1),
    )
    sink = PostgresSink(DSN, cfg)
    sim = Simulation(cfg)
    sink.begin(sim)
    for _ in range(years):
        sink.record(sim, sim.step())
    sink.finish(sim)
    run_id = sink.run_id
    sink.close()
    return cfg, run_id


def scalar(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()[0]


@pytest.fixture(params=['memory', 'postgres'])
def description_store(request, monkeypatch):
    storage = request.param
    if storage == 'postgres':
        connection = request.getfixturevalue('conn')
        cfg, run_id = logged_run(connection, years=1)
        connection.execute('update settlement set parent_id=case when id=1 then 0 end where run_id=%s', (run_id,))
        connection.commit()
        store = FlavorStore(connection)
    else:
        monkeypatch.setattr(db, 'connect', lambda *a, **k: pytest.fail('unit case reached a database'))
        cfg, run_id = tiny_config(2, 2), 1
        class MemoryStore:
            def __init__(self):
                self.texts = {}
            def settlements(self, run_id):
                return [{'id': 0, 'parent': None}, {'id': 1, 'parent': 0}, {'id': 2, 'parent': None}]
            def existing_texts(self, run_id, kind):
                return dict(self.texts)
            def save_text(self, run_id, kind, subject, text, *args):
                self.texts.setdefault(subject, text)
        store = MemoryStore()
    cfg = replace(cfg, flavor=replace(cfg.flavor, description_batch_size=8))
    store.save_text(run_id, 'custom_description', 'custom:dim0:8', 'Owner cached prose', {}, 0, 'synthetic', '')

    return cfg, run_id, store


@pytest.mark.parametrize('interrupted', [False, True])
def test_custom_descriptions_keep_dimension_identity_and_cached_prose(description_store, monkeypatch, interrupted):
    """IDs repeat across dimensions; completed subjects survive retries."""
    import re
    from mores.flavor import DESCRIPTIONS_SCHEMA

    cfg, run_id, store = description_store

    class Describer(FakeProvider):
        def __init__(self):
            super().__init__()
            self.interrupt = interrupted
        def complete(self, system, prompt, schema, max_tokens):
            assert schema is DESCRIPTIONS_SCHEMA
            self.calls.append({'system': system, 'prompt': prompt})
            if self.interrupt and 'called "Bera"' in prompt:
                self.interrupt = False
                raise ProviderError('synthetic interruption')
            items = re.findall(r'^- variant_id (\d+):.*called "([^"]+)"', prompt, re.MULTILINE)
            return Completion(data={'descriptions': [
                {'variant_id': int(ident), 'description': f'Description of {name}.'}
                for ident, name in reversed(items)
            ]})

    provider = Describer()
    flavor = FlavorPass(cfg, store, provider)
    if not isinstance(store, FlavorStore):
        monkeypatch.setattr(flavor, 'material_for', lambda *args: {})
    variants = [
        dict(dimension=dimension, id=ident, label=label, born_in=home, peak=20)
        for dimension, ident, label, home in [
            ('dim0', 7, 'Aru', 0), ('dim1', 7, 'Bera', 1),
            ('dim0', 9, 'Alo', 1), ('dim1', 9, 'Boro', 2),
            ('dim0', 8, 'Cached', 0),
        ]
    ]
    if isinstance(store, FlavorStore):
        for variant in variants:
            store.conn.execute('''insert into trait_variant
                (run_id,dimension,variant_id,label,parent_id,born_year,born_in,peak_holders,is_seed)
                values (%s,%s,%s,%s,0,1,%s,%s,false)''',
                (run_id, variant['dimension'], variant['id'], variant['label'],
                 variant['born_in'], variant['peak']))
        store.conn.commit()
        variants = store.variants(run_id, min_peak=1)
    voices = {0: {'register': 'river voice'}, 2: {'register': 'mountain voice'}}
    if interrupted:
        with pytest.raises(ProviderError, match='synthetic interruption'):
            flavor.describe_customs(run_id, voices, variants, 1)
        assert store.existing_texts(run_id, 'custom_description') == {
            'custom:dim0:8': 'Owner cached prose',
            'custom:dim0:7': 'Description of Aru.', 'custom:dim0:9': 'Description of Alo.',
        }
    assert flavor.describe_customs(run_id, voices, variants, 1) == (2 if interrupted else 4)
    expected = {'custom:dim0:8': 'Owner cached prose', 'custom:dim0:7': 'Description of Aru.',
                'custom:dim0:9': 'Description of Alo.', 'custom:dim1:7': 'Description of Bera.',
                'custom:dim1:9': 'Description of Boro.'}
    assert store.existing_texts(run_id, 'custom_description') == expected
    assert sum('called "Aru"' in call['prompt'] for call in provider.calls) == 1
    for call in provider.calls:
        assert 'called "Cached"' not in call['prompt']
        expected_voice = 'mountain voice' if 'called "Boro"' in call['prompt'] else 'river voice'
        assert expected_voice in call['system']
    calls = len(provider.calls)
    assert flavor.describe_customs(run_id, voices, variants, 1) == 0
    assert len(provider.calls) == calls
    assert store.existing_texts(run_id, 'custom_description') == expected


@pytest.mark.parametrize('reply', ['duplicate', 'unrelated', 'blank', 'null'])
def test_custom_descriptions_guard_malformed_local_replies(description_store, monkeypatch, reply):
    """The actual local provider carries the schema; persisted subjects stay exact."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from mores.flavor import DESCRIPTIONS_SCHEMA
    from mores.providers import OpenAICompatibleProvider

    cfg, run_id, store = description_store
    variants = [dict(dimension='dim0', id=ident, label=label, born_in=0, peak=20)
                for ident, label in [(7, 'Aru'), (8, 'Cached'), (9, 'Alo')]]
    if isinstance(store, FlavorStore):
        for variant in variants:
            store.conn.execute('''insert into trait_variant
                (run_id,dimension,variant_id,label,parent_id,born_year,born_in,peak_holders,is_seed)
                values (%s,'dim0',%s,%s,0,1,0,20,false)''',
                (run_id, variant['id'], variant['label']))
        store.conn.commit()
        variants = store.variants(run_id, min_peak=1)

    def item(ident, text):
        return {'variant_id': ident, 'description': text}

    replies = {
        'duplicate': [item(7, 'First Aru description.'), item(7, 'Conflicting duplicate.'),
                      item(9, 'Alo description.')],
        'unrelated': [item(8, 'Attempted cache replacement.'), item(777, 'Unrequested.'),
                      item(9, 'Alo description.'), item(7, 'First Aru description.')],
        'blank': [item(7, ''), item(7, ' \n\t '), item(9, 'Alo description.')],
        # Null violates the advertised string schema, but local servers can
        # still return it; exercise the real adapter's current parsing boundary.
        'null': [item(7, None), item(9, 'Alo description.')],
    }
    descriptions = replies[reply]
    requests, progress = [], []

    class LocalModel(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass
        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            content = json.dumps({'descriptions': descriptions})
            body = json.dumps({'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(('127.0.0.1', 0), LocalModel) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        provider = OpenAICompatibleProvider('synthetic', f'http://127.0.0.1:{server.server_port}/v1')
        try:
            flavor = FlavorPass(cfg, store, provider)
            if not isinstance(store, FlavorStore):
                monkeypatch.setattr(flavor, 'material_for', lambda *args: {})
            callback = lambda variant, text: progress.append((variant['dimension'], variant['id'], text))
            voices = {0: {'register': 'river voice'}}
            incomplete = reply in {'blank', 'null'}
            assert flavor.describe_customs(run_id, voices, variants, 1, on_progress=callback) == (1 if incomplete else 2)
            expected = {'custom:dim0:8': 'Owner cached prose', 'custom:dim0:9': 'Alo description.'}
            if not incomplete:
                expected['custom:dim0:7'] = 'First Aru description.'
            assert store.existing_texts(run_id, 'custom_description') == expected
            assert len(progress) == len(expected) - 1
            if incomplete:
                descriptions[:] = [item(7, 'First Aru description.')]
                assert flavor.describe_customs(run_id, voices, variants, 1, on_progress=callback) == 1
            expected['custom:dim0:7'] = 'First Aru description.'
            assert store.existing_texts(run_id, 'custom_description') == expected
            assert sorted(progress) == [('dim0', 7, 'First Aru description.'), ('dim0', 9, 'Alo description.')]
            calls = len(requests)
            assert flavor.describe_customs(run_id, voices, variants, 1, on_progress=callback) == 0
            assert len(requests) == calls
            for path, request in requests:
                assert path == '/v1/chat/completions'
                assert request['response_format']['json_schema']['schema'] == DESCRIPTIONS_SCHEMA
                assert request['response_format']['json_schema']['strict'] is True
                assert 'called "Cached"' not in request['messages'][1]['content']
        finally:
            provider._client.close()
            server.shutdown()
            thread.join(timeout=2)
            assert not thread.is_alive()


# ------------------------------------------------------------ the guarantee


def test_nothing_in_the_tick_loop_can_reach_the_flavour_pass():
    """the hard rule. a tick must never be able to call a model."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "mores"
    banned = {"flavor", "providers", "anthropic", "httpx", "mores.flavor", "mores.providers"}
    for module in ("engine.py", "traits.py", "variants.py", "stats.py", "state.py", "narrative.py"):
        tree = ast.parse((root / module).read_text())
        found = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".")[0])
                found.add(node.module)
        assert not (found & banned), f"{module} imports {sorted(found & banned)}"


# ------------------------------------------------------------- two stages


def test_voice_profiles_are_generated_before_any_name(conn):
    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, store, provider)

    with pytest.raises(ProviderError, match="run stage 1 first"):
        pass_.generate_labels(run_id, {}, None)

    voices = pass_.generate_voices(run_id)
    assert voices
    assert scalar(conn, "select count(*) from voice_profile where run_id = %s", (run_id,)) == len(voices)


def test_a_founding_settlement_gets_a_full_profile_and_a_daughter_inherits_it(conn):
    cfg, run_id = logged_run(conn, years=300)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)

    roots = [v for v in voices.values() if v["parent"] is None]
    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert roots, "no founding settlement"
    assert daughters, "no daughter settlement — this test would prove nothing"

    for d in daughters:
        parent = voices[d["parent"]]
        # inherits the parent's sound-world wholesale...
        assert d["phonology"] == parent["phonology"]
        assert d["naming"] == parent["naming"]
        # ...with the drift stated beside it
        assert d["deviations"], "a daughter must state how it drifted"
        assert d["lineage"] == parent["lineage"]


def test_every_settlement_traces_to_a_founding_lineage(conn):
    cfg, run_id = logged_run(conn, years=300)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    roots = {v["settlement"] for v in voices.values() if v["parent"] is None}
    assert roots
    for v in voices.values():
        assert v["lineage"] in roots


# -------------------------------------------------------- voice in context


def test_labels_are_generated_with_their_culture_s_voice_in_context(conn):
    """the whole point of stage 1: the profile must reach the naming prompt."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)
    provider.calls.clear()
    written = pass_.generate_labels(run_id, voices)
    assert written > 0, "nothing was named — this test would prove nothing"

    for call in provider.calls:
        system = call["system"]
        assert "syllable shapes:" in system
        assert "sounds this culture does not use:" in system
        assert "no latin" in system, "the no-real-world-names rule must be in every prompt"
        assert "recognisable descendant" in system, "descent must be instructed"


def test_a_child_variant_is_named_with_its_parent_s_label_in_context(conn):
    cfg, run_id = logged_run(conn, years=300, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)
    provider.calls.clear()
    pass_.generate_labels(run_id, voices)

    prompts = "\n".join(c["prompt"] for c in provider.calls)
    assert "descended from" in prompts
    # a generated name must appear as a parent in some later prompt, which is
    # only possible if generation is ordered shallowest-ancestor-first
    generated = {
        r[0] for r in _rows(conn, "select text from flavor_text where run_id = %s "
                                  "and kind = 'variant_label'", (run_id,))
    }
    assert any(f'descended from "{name}"' in prompts for name in generated), (
        "no child was named with a generated parent — ordering is wrong"
    )


def _rows(conn, sql, params=()):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


# ------------------------------------------------------------------ cache


def test_generated_text_is_cached_and_never_regenerated(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)

    first = FakeProvider()
    p1 = FlavorPass(cfg, store, first)
    voices = p1.generate_voices(run_id)
    p1.generate_labels(run_id, voices)
    calls_first = len(first.calls)
    assert calls_first > 0

    before = dict(store.existing_texts(run_id, "variant_label"))

    second = FakeProvider()
    p2 = FlavorPass(cfg, store, second)
    voices2 = p2.generate_voices(run_id)
    written = p2.generate_labels(run_id, voices2)

    assert second.calls == [], "a fully-covered run must make no requests at all"
    assert written == 0
    assert store.existing_texts(run_id, "variant_label") == before, "cached text changed"
    assert len(voices2) == len(voices)


def test_the_plan_reports_what_is_left_and_shrinks_as_work_completes(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())

    plan = pass_.plan(run_id)
    assert plan.voices_full > 0
    assert plan.labels > 0
    assert plan.calls > 0
    assert plan.est_input_tokens > 0 and plan.est_output_tokens > 0
    assert plan.cost(5.0, 25.0) > 0

    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    after = pass_.plan(run_id)
    assert after.calls == 0, "a completed run must plan no further work"
    assert after.already_done["labels"] > 0


def test_labels_are_written_through_onto_the_variant(conn):
    """the opaque id is replaced, so every existing query shows the name."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    opaque = scalar(
        conn,
        "select count(*) from trait_variant where run_id = %s and not is_seed "
        "and label like '%%#%%' and peak_holders >= 1",
        (run_id,),
    )
    assert opaque == 0, f"{opaque} established variants still carry an opaque id"
    seeds_intact = scalar(
        conn, "select count(*) from trait_variant where run_id = %s and is_seed "
        "and label not like '%%#%%'", (run_id,),
    )
    assert seeds_intact > 0, "seed values must keep their configured names"


def test_only_variants_that_established_are_named(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    cfg = replace(cfg, flavor=replace(cfg.flavor, min_peak_holders=1000))
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    plan = pass_.plan(run_id)
    assert plan.labels == 0, "an impossible bar must select nothing"


def test_coverage_reports_the_gap(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    before = store.coverage(run_id)
    assert before["voices"] == 0
    assert before["labelled_variants"] == 0
    assert before["settlements"] > 0

    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    after = store.coverage(run_id)
    assert after["voices"] == after["settlements"]
    assert after["labelled_variants"] > 0


# ------------------------------------------------------- the invented-sounds rule


def test_the_leak_guard_catches_real_words_smuggled_into_a_name():
    """the hard rule is enforced, not merely requested.

    a weaker model agrees to invent sounds and then hands back the source word
    with a hyphen on it. these are verbatim outputs from a local 9B model.
    """
    from mores.flavor import leaked_words

    forbidden = {"turf", "mudbrick", "timber", "dowry", "skyward", "building", "material"}
    assert leaked_words("Turf-krot fire-stack", forbidden)
    assert leaked_words("Mud-drag brick-layer", forbidden)
    assert leaked_words("Grom-timber beam-weave", forbidden)
    assert leaked_words("Brick-mud stone-bond", forbidden)
    # invented names must survive
    for clean in ("TO-FE", "Velu Nashari", "eshtaneth", "Ka-mirru Vashek"):
        assert leaked_words(clean, forbidden) == [], clean


def test_the_guard_no_longer_rejects_invented_four_letter_syllables(monkeypatch):
    """this reverses an earlier deliberate choice, and the reason is measured.

    the guard used to err hard toward rejecting: web2 has 233k entries, so an
    invented name collides often — "Krag-grom" tripped on the dialect word
    "krag" — and the reasoning was that a false positive costs one retry while a
    missed leak is cached forever.

    at four letters that trade turned out to be far worse than "one retry":
    gemma-3-27b lost 10 of 16 names in a single run to lura/tula/sura/tara/sima
    and the proper noun Rita, and the retry re-derived the same name anyway. the
    dictionary now applies from five letters, where a match really does indicate
    an english word rather than a collision with an obscure headword.
    """
    from mores.flavor import english_words, leaked_words

    monkeypatch.setattr("mores.flavor._dictionary", {"krag", "stack"})
    assert "krag" in english_words()
    assert leaked_words("Krag-grom", set()) == [], "an invented name, not a leak"
    # five letters and up still catches real words
    assert leaked_words("Tevaron stack", set()) == ["stack"]


class LeakyProvider(FakeProvider):
    """names every variant with a real word the first time, cleanly on retry."""

    def __init__(self) -> None:
        super().__init__()
        self.label_calls = 0

    def complete(self, system, prompt, schema, max_tokens):
        if "labels" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        self.label_calls += 1
        first = self.label_calls == 1 or "BROKE THE HARD RULE" not in prompt
        labels = []
        for line in prompt.splitlines():
            if line.startswith("- variant "):
                vid = int(line.split()[2].rstrip(":"))
                labels.append({
                    "variant_id": vid,
                    "label": (f"Mud-brick stack {vid}" if first
                              else f"vethak-{self.dimension_code(prompt)}-{vid}"),
                    "note": "changed",
                })
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        return Completion(data={"labels": labels})


def test_a_leaked_name_is_re_asked_for_and_never_written(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = LeakyProvider()
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)
    written = pass_.generate_labels(run_id, voices)

    assert written > 0
    assert any("BROKE THE HARD RULE" in c["prompt"] for c in provider.calls), (
        "a leaked name must be re-asked for"
    )
    stored = list(store.existing_texts(run_id, "variant_label").values())
    assert stored
    from mores.flavor import leaked_words

    forbidden = pass_._forbidden_words()
    for label in stored:
        assert leaked_words(label, forbidden) == [], f"a leaked name was written: {label}"


def test_the_dictionary_catches_leaks_no_wordlist_would_have(monkeypatch):
    """a hand-written list only catches words someone thought of.

    every name below is real output from a local 9B model. the first four are
    plainly english and all passed the hand-written list; the rest are invented
    and must survive.
    """
    from mores.flavor import english_words, leaked_words

    from mores.flavor import _LEAKS
    monkeypatch.setattr("mores.flavor._dictionary", {"lexeme", "headword"})
    for word in english_words():
        assert word not in _LEAKS
        assert leaked_words(f"Tevaron {word}", set()) == [word]

    forbidden = {"turf", "skyward", "north", "elopement", "hearth", "trial_year"}
    for leaky in ("Tevaron Rise", "Tevoron Flow", "Tevaran Bend", "Kavorin Turn"):
        assert leaked_words(leaky, forbidden), f"{leaky} should have been rejected"
    for invented in (
        "Noktan Varulm", "Paelon Kramn", "Paelons Klavens", "Tevelm Lawsen",
        "Trokun yel", "Brelas ses", "Elosas yos", "Tevoranen Kervahm",
    ):
        assert leaked_words(invented, forbidden) == [], invented


def test_short_invented_syllables_are_not_mistaken_for_words():
    """invented names collide with short real words constantly ('ka', 'tev',
    'sen'); only substantial words count as a leak."""
    from mores.flavor import leaked_words

    for name in ("Ka Tev Sen", "Mi Ru Vo", "Ta-ne Ko"):
        assert leaked_words(name, set()) == [], name


# ------------------------------------------- obedience to the voice profile


def test_a_name_can_pass_the_dictionary_and_still_ignore_the_voice():
    """the failure the word check cannot see.

    a model that invents freely but ignores the profile produces names that are
    individually fine and collectively meaningless — no culture sounds like
    anything.
    """
    from mores.flavor import leaked_words, profile_fit

    phonology = {
        "favoured_sounds": ["p", "t", "k", "s", "m", "n"],
        "avoided_sounds": ["b", "d", "g", "l", "r"],
    }
    # invented, passes the dictionary, and uses sounds this culture never uses
    for voiceless in ("Bregdal Gorun", "Drolan Bardek"):
        assert leaked_words(voiceless, set()) == [], f"{voiceless} should pass the words check"
        assert not profile_fit(voiceless, phonology).obedient, voiceless
    for obedient in ("Kastem Nutta", "Sopani Takme"):
        assert profile_fit(obedient, phonology).obedient, obedient


def test_phonology_is_read_however_the_model_stated_it():
    """profiles come back as bare letters, slashed ipa, or a sentence."""
    from mores.flavor import sounds_in

    assert {"b", "d", "g"} <= sounds_in(["b", "d", "g"])
    assert {"p", "t", "k"} <= sounds_in(["/p/, /t/, /k/"])
    assert {"l", "r"} <= sounds_in(["No L or R sounds are used in any context."])
    # prose words must not be mistaken for sounds
    assert "no" not in sounds_in(["No L or R sounds are used"])


def test_a_sound_claimed_as_both_is_not_counted_against_the_name():
    """a self-contradictory profile is the profile's fault, not the name's."""
    from mores.flavor import profile_fit

    phonology = {"favoured_sounds": ["k", "r"], "avoided_sounds": ["r", "b"]}
    assert profile_fit("Karra Rukt", phonology).obedient


class VoicelessProvider(FakeProvider):
    """invents freely and ignores the profile completely."""

    def complete(self, system, prompt, schema, max_tokens):
        if "labels" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        labels = []
        for line in prompt.splitlines():
            if line.startswith("- variant "):
                vid = int(line.split()[2].rstrip(":"))
                # uses b/d/g, which every generated profile lists as avoided
                labels.append({
                    "variant_id": vid,
                    "label": f"Bdurgan Gadeb {self.dimension_code(prompt)}-{vid}",
                    "note": "changed"})
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        return Completion(data={"labels": labels})


def test_the_pass_stops_rather_than_caching_voiceless_names(conn):
    """Flag it rather than letting the cache fill."""
    from mores.providers import ProviderError

    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = VoicelessProvider()
    # the fake profile lists b/d/g as avoided, which the voiceless names use
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)

    # the abort is per batch now, not per run — one incoherent culture must not
    # cost the other fifty-nine their names — but the cache protection is
    # unchanged: a voiceless batch is still never written.
    pass_.generate_labels(run_id, voices)

    assert store.existing_texts(run_id, "variant_label") == {}, (
        "a voiceless batch must not reach the cache"
    )
    assert pass_.disobedient
    assert pass_.stats["batches_abandoned"] > 0
    assert pass_.failed, "abandoned variants must be reported, not silently dropped"


class ContradictoryVoiceProvider(FakeProvider):
    """writes a phonology it then breaks in its own example names.

    the real failure: qwen3-14b declared `o` avoided and illustrated the culture
    with `thok-th`, so every name generated under it was doomed before stage 2.
    """

    def __init__(self, keep_contradicting: bool = False) -> None:
        super().__init__()
        self.keep_contradicting = keep_contradicting
        self.voice_calls = 0

    def complete(self, system, prompt, schema, max_tokens):
        if "phonology" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        self.voice_calls += 1
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        broken = self.keep_contradicting or self.voice_calls == 1
        return Completion(data={
            "phonology": {
                "syllable_shapes": ["CVC", "CVCC"],
                "consonants": ["th", "z", "k", "t", "p", "sh", "n", "m", "v"],
                "vowels": ["a", "e"],
                "favoured_sounds": ["th", "z", "k", "s", "a", "e"],
                "avoided_sounds": ["o", "l", "r"],
                "minimalist": False,
                "feel": "harsh",
            },
            "naming": {
                # thok-th uses `o`, which this same profile calls avoided
                "practice_names": "root plus -th, for example: thok-th, keth"
                if broken else "root plus -th, for example: kath-th, keth",
                "personal_names": "the root names a deed",
                "conventions": ["hyphenated compounds"],
                "name_shape": {"words_min": 1, "words_max": 2,
                               "syllables_min": 1, "syllables_max": 3},
            },
            "register": "plain and concrete",
        })


def test_a_voice_profile_that_breaks_its_own_rules_is_retried(conn):
    """the contradiction is stage 1's, and stage 1 has committed to nothing yet."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    provider = ContradictoryVoiceProvider()
    pass_ = FlavorPass(cfg, FlavorStore(conn), provider)
    voices = pass_.generate_voices(run_id)

    assert pass_.stats["contradictory_profiles"] >= 1, "the contradiction went unseen"
    founding = [v for v in voices.values() if v["parent"] is None]
    assert founding, "expected at least one founding voice"
    for voice in founding:
        assert not profile_contradictions(voice), (
            f"a self-contradictory profile reached the cache: {voice['phonology']}"
        )


def test_a_profile_that_stays_contradictory_stops_the_pass(conn):
    """otherwise the failure surfaces at stage 2 and blames the wrong stage."""
    from mores.providers import ProviderError

    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, ContradictoryVoiceProvider(keep_contradicting=True))

    with pytest.raises(ProviderError, match="unusable on all 2 attempts"):
        pass_.generate_voices(run_id)
    assert store.existing_voices(run_id) == {}, "an unusable profile must not cache"


def test_a_daughters_stated_drift_reaches_the_obedience_check():
    """a daughter taking up a sound its parent refused is drifting, not disobeying.

    the sim's whole descent structure is mirrored here; a check that measures a
    daughter against its parent punishes exactly the behaviour that is wanted.
    """
    parent = {"avoided_sounds": ["l", "o", "r"], "favoured_sounds": ["k", "a"],
              "syllable_shapes": ["CVC"], "feel": "harsh"}
    drifted = _drifted_phonology(
        parent, {"sounds_taken_up": ["l"], "sounds_given_up": ["k"]}
    )

    assert "l" not in drifted["avoided_sounds"], "the taken-up sound is still forbidden"
    assert "l" in drifted["favoured_sounds"]
    assert "k" in drifted["avoided_sounds"], "the given-up sound is still permitted"
    assert "o" in drifted["avoided_sounds"], "untouched sounds must survive the drift"
    assert drifted["feel"] == "harsh", "drift must not discard the rest of the profile"

    # and the check now reads the daughter's phonology, not its parent's
    assert profile_fit("glesh-th", parent).used_avoided == ["l"]
    assert profile_fit("glesh-th", drifted).obedient


def test_drift_removes_one_sound_from_a_whole_inventory_stated_as_one_entry():
    """qwen3-14b listed ten favoured sounds in a single string.

    an all-or-nothing rule can never remove `k` from "k, t, p, m, n, l, r, i, e, o",
    so the sound stayed favoured, profile_fit's favoured-beats-avoided subtraction
    handed it back, and the daughter's whole stated drift became a silent no-op —
    with the obedience check reporting zero violations the entire time.
    """
    parent = {"favoured_sounds": ["k, t, p, m, n, l, r, i, e, o"],
              "avoided_sounds": ["a", "u", "y", "s"],
              "syllable_shapes": ["CVC"], "feel": "sharp"}
    drifted = _drifted_phonology(
        parent, {"sounds_taken_up": ["a", "u"], "sounds_given_up": ["k", "p"]}
    )

    assert profile_fit("mel-pel-kri", drifted).used_avoided == ["k", "p"], (
        "the daughter gave up k and p; a name using both must not read as obedient"
    )
    assert profile_fit("melo-ron", drifted).obedient, "untouched sounds still work"
    assert profile_fit("kret", parent).obedient, "the parent is unchanged by its child"
    # the sounds it kept survived the rewrite of that one entry
    assert sounds_in(drifted["favoured_sounds"]) >= {"t", "m", "n", "l", "r", "i", "e", "o"}


def test_a_sound_both_taken_up_and_given_up_leaves_the_parent_alone():
    """contradictory drift is not a licence to guess which half was meant."""
    parent = {"avoided_sounds": ["l"], "favoured_sounds": ["k"],
              "syllable_shapes": ["CVC"], "feel": "harsh"}
    drifted = _drifted_phonology(
        parent, {"sounds_taken_up": ["l"], "sounds_given_up": ["l"]}
    )
    assert drifted["avoided_sounds"] == ["l"]
    assert drifted["favoured_sounds"] == ["k"]


class CollidingProvider(FakeProvider):
    """names every variant the same thing, then differentiates once told.

    qwen3-14b produced `Zemt` for three distinct burial rites and `kemz tazin
    eza` for two kinship rules — a chronicle in which the name no longer
    identifies the practice.
    """

    def __init__(self, stubborn: bool = False) -> None:
        super().__init__()
        self.stubborn = stubborn

    def complete(self, system, prompt, schema, max_tokens):
        if "labels" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        told = "ALREADY TAKEN" in prompt
        labels = []
        for line in prompt.splitlines():
            if line.startswith("- variant "):
                vid = int(line.split()[2].rstrip(":"))
                labels.append({
                    "variant_id": vid,
                    "label": "Zemt" if (self.stubborn or not told)
                             else f"zemtaru-{self.dimension_code(prompt)}-{vid}",
                    "note": "changed",
                })
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        return Completion(data={"labels": labels})


def test_two_variants_never_share_a_name(conn):
    """a name that identifies two practices identifies neither."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, CollidingProvider())
    voices = pass_.generate_voices(run_id)
    written = pass_.generate_labels(run_id, voices)
    assert written > 0, "nothing was named — this test would prove nothing"

    with conn.cursor() as cur:
        cur.execute(
            "select label, count(*) from trait_variant where run_id = %s "
            "and not is_seed and label not like '%%#%%' "
            "group by label having count(*) > 1", (run_id,)
        )
        assert cur.fetchall() == [], "two variants were written under one name"
    assert pass_.stats["collided"] > 0, "the colliding provider must have collided"


def test_a_name_that_collides_twice_is_dropped_not_written(conn):
    """same policy as a leak: one retry, then drop and report."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, CollidingProvider(stubborn=True))
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    written = list(store.existing_texts(run_id, "variant_label").values())
    assert len(written) == len(set(map(pass_._name_key, written)))
    assert pass_.stats["dropped"] > 0, "a twice-colliding name must be dropped"
    assert any(r.get("collided") for r in pass_.rejected)


def test_an_invented_four_letter_syllable_is_not_a_leak(monkeypatch):
    """web2 has 233k entries; at 4 letters an invented syllable hits one often.

    gemma-3-27b lost 10 of 16 names to lura/tula/sura/tara/sima/Rita — none of
    which any reader would take for english. the dictionary now applies from 5
    letters up.
    """
    from mores.flavor import english_words, leaked_words

    monkeypatch.setattr("mores.flavor._dictionary", {"lura", "tula", "sura", "tara", "sima"})
    vocabulary = english_words()
    for syllable in ("lura", "tula", "sura", "tara", "sima"):
        assert syllable in vocabulary
        assert leaked_words(f"tupa'{syllable}", set()) == [], (
            f"{syllable} is an obscure headword, not a recognisable english word"
        )


def test_short_words_that_do_read_as_english_are_still_caught():
    """the cost of relaxing the dictionary: the curated list must cover 4-letter
    words that plainly read as english. these are leaks this pass has produced."""
    from mores.flavor import leaked_words

    for word in ("Rise", "Flow", "Bend", "Turn"):
        assert leaked_words(f"Tevaron {word}", set()) == [word.lower()], (
            f"{word} escaped once the dictionary stopped matching at 4 letters"
        )
    # and the world's own vocabulary stays strict at any length
    assert leaked_words("Mud-drag", {"mud", "brick"}) == ["mud"]


def test_a_leak_retry_forbids_the_opening_syllable_it_already_failed_on(conn):
    """quoting the rejected word is not enough — gemma returned samin'tula three
    times, re-deriving the same name from the same opening each retry."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    provider = LeakyProvider()
    pass_ = FlavorPass(cfg, FlavorStore(conn), provider)
    voices = pass_.generate_voices(run_id)
    provider.calls.clear()
    pass_.generate_labels(run_id, voices)

    retries = [c for c in provider.calls if "BROKE THE HARD RULE" in c["prompt"]]
    assert retries, "no leak retry happened — this test would prove nothing"
    for call in retries:
        assert "START EACH ONE DIFFERENTLY" in call["prompt"]
        assert "do not begin any replacement with" in call["prompt"]
        # the forbidden openings are the rejected names' own first syllables
        assert "mud" in call["prompt"], "the failed opening was never quoted back"


def test_a_single_item_batch_is_asked_in_the_singular(conn):
    """gemma-3-27b answered "name these 1 practices" with an empty array.

    both singleton batches in the line-0 run came back {"labels": []}, which no
    guard catches — it is not a leak, a collision, or a blank name.
    """
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, FlavorStore(conn), provider)
    voices = pass_.generate_voices(run_id)
    pass_._voices = voices
    voice = next(iter(voices.values()))

    one = {"voice": voice["settlement"], "dimension": "dim0", "sha": "x",
           "items": [{"id": 7, "parent": None, "born": 100, "peak": 12,
                      "born_settlement": voice["settlement"]}]}
    many = {**one, "items": one["items"] + [
        {"id": 8, "parent": None, "born": 120, "peak": 9,
         "born_settlement": voice["settlement"]}]}

    provider.calls.clear()
    pass_._label_batch(one, voice, {})
    single_prompt = provider.calls[-1]["prompt"]
    assert "name these 1 practices" not in single_prompt
    assert "name this practice" in single_prompt
    assert "exactly one entry" in single_prompt

    pass_._label_batch(many, voice, {})
    many_prompt = provider.calls[-1]["prompt"]
    assert "name these 2 practices" in many_prompt
    assert "exactly 2 entries" in many_prompt, "the count must be demanded explicitly"


def test_every_variant_ends_named_or_reported_as_failed(conn):
    """a variant the model omits is caught by no guard and simply vanishes."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, SilentProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    settlements = pass_.scoped(run_id, None)
    every = store.variants(run_id, cfg.flavor.min_peak_holders)
    covered = store.existing_texts(run_id, "variant_label")
    planned = [v for v in every if not v["is_seed"] and v["born_in"] in settlements]
    missing = [
        v for v in planned
        if f"variant:{v['dimension']}:{v['id']}" not in covered
    ]
    assert missing, "the silent provider must leave gaps — else this proves nothing"
    reported = {(u["dimension"], u["id"]) for u in pass_.unnamed}
    assert reported == {(v["dimension"], v["id"]) for v in missing}, (
        "a variant went unnamed without being reported as failed"
    )


def test_label_case_is_normalised_in_code():
    """gemma returned one dimension lowercase and the rest capitalised, same run."""
    from mores.flavor import _titlecase

    assert _titlecase("shath drilu gralnu") == "Shath Drilu Gralnu"
    assert _titlecase("Klav Pramu Vinu") == "Klav Pramu Vinu"
    # apostrophes are glottal stops inside a word, not word breaks — str.title()
    # would give Tupa'Lita
    assert _titlecase("tupa'lita") == "Tupa'lita"
    assert _titlecase("") == ""


def test_one_incoherent_culture_does_not_cost_the_others_their_names(conn):
    """the abort is per batch, not per run.

    a single settlement whose drift the model ignores used to stop the whole
    world: the 60-settlement run died after 65 of 399 labels.
    """
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, VoicelessProvider())
    voices = pass_.generate_voices(run_id)

    # no exception escapes; the run completes
    pass_.generate_labels(run_id, voices)
    assert pass_.stats["batches_abandoned"] > 0, "no batch was abandoned"
    assert pass_.failed, "abandoned variants must be recorded, not silently skipped"
    for f in pass_.failed:
        assert f["why"], "a failure must quote why it was abandoned"
        assert "dimension" in f and "id" in f
    assert store.existing_texts(run_id, "variant_label") == {}, (
        "a voiceless batch must still never reach the cache"
    )


def test_a_structural_consonant_cannot_be_dropped_only_shifted():
    """settlements 11, 21 and 33 each proposed giving up `k` — in cultures whose
    every example name was T'luka, K'tapa, R'tika.

    that is not drift the naming model failed to honour; it is drift no language
    performs. the incoherence was ours, upstream, in stage 1.
    """
    from mores.flavor import structural_sounds

    spine_culture = {
        "phonology": {"consonants": ["k", "t", "l", "m", "s", "p", "n", "r"],
                      "vowels": ["a", "i", "u"], "avoided_sounds": [],
                      "syllable_shapes": ["CV", "CVC"], "minimalist": False,
                      "feel": "clipped"},
        "naming": {"practice_names": "for example: t'luka, k'tapa, r'tika, s'mina",
                   "personal_names": "for example: k'tanu, luka'ti",
                   "conventions": ["glottal stop after the first consonant"],
                   "name_shape": {"words_min": 1, "words_max": 2,
                                  "syllables_min": 2, "syllables_max": 3}},
    }
    spine = structural_sounds(spine_culture)
    assert "k" in spine, f"k is the spine of these names, got {spine}"
    assert "t" in spine

    # a sound the culture genuinely uses sparingly is droppable — this is the
    # pr -> kl case that worked
    sparse_culture = {
        "phonology": {"consonants": ["kl", "pr", "sh", "th", "dr", "fl", "gr", "st"],
                      "vowels": ["a", "i", "u"], "avoided_sounds": [],
                      "syllable_shapes": ["CV", "CVC"], "minimalist": False,
                      "feel": "clustered"},
        "naming": {"practice_names": "for example: klavith, drilunu, grashu, flitha",
                   "personal_names": "for example: shathu, thruna",
                   "conventions": ["compound roots"],
                   "name_shape": {"words_min": 1, "words_max": 3,
                                  "syllables_min": 1, "syllables_max": 3}},
    }
    assert "pr" not in structural_sounds(sparse_culture), (
        "pr appears in no example name here — dropping it is coherent drift"
    )


class SpineDroppingProvider(FakeProvider):
    """proposes giving up the very consonant its names are built on."""

    def complete(self, system, prompt, schema, max_tokens):
        keys = schema.get("properties", {})
        if "phonology" in keys:
            self.counter += 1
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            return Completion(data={
                "phonology": {
                    "syllable_shapes": ["CV", "CVC"],
                    "consonants": ["k", "t", "l", "m", "s", "p", "n", "r"],
                    "vowels": ["a", "i", "u"], "avoided_sounds": [],
                    "minimalist": False, "feel": "clipped",
                },
                "naming": {
                    "practice_names": "for example: k'tula, k'tapa, k'mina, k'rana",
                    "personal_names": "for example: k'tanu, k'luka",
                    "conventions": ["glottal stop after k"],
                    "name_shape": {"words_min": 1, "words_max": 2,
                                   "syllables_min": 2, "syllables_max": 3},
                },
                "register": "clipped and plain",
            })
        if "deviations" in keys:
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            return Completion(data={
                "deviations": "the k was lost entirely.",
                "sounds_taken_up": [], "sounds_given_up": ["k"],
                "sound_shifts": [],
            })
        return super().complete(system, prompt, schema, max_tokens)


def test_a_refused_drift_deletion_survives_as_a_shift(conn):
    """the deletion is refused upstream, and the drift is not simply discarded."""
    cfg, run_id = logged_run(conn, years=300, mutation_rate=0.01)
    pass_ = FlavorPass(cfg, FlavorStore(conn), SpineDroppingProvider())
    voices = pass_.generate_voices(run_id)

    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert daughters, "no daughter settlement — this test would prove nothing"
    assert pass_.stats["drift_deletions_refused"] > 0, "the impossible drift stood"
    for d in daughters:
        assert "k" not in sounds_in(d["phonology"].get("avoided_sounds") or []), (
            "a structural consonant was still forbidden to the naming prompt"
        )
        assert "softened rather than disappearing" in d["deviations"], (
            "the refused drift vanished instead of becoming narrative"
        )
    # and the prompt warned it up front rather than only correcting afterwards
    drift_prompts = [c for c in pass_.provider.calls if "STRUCTURAL SOUNDS" in c["prompt"]]
    assert drift_prompts, "stage 1 never told the model which sounds are structural"


def test_a_cultures_spent_names_are_quoted_back_to_it(conn):
    """preventing a collision costs prompt tokens; detecting one costs a request.

    the 60-settlement run burned 28% of its calls re-asking for names that were
    already taken, and that share grows with scope — one lineage's phonology has
    to cover every practice it ever invents.
    """
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    issued = set(store.existing_texts(run_id, "variant_label").values())
    assert issued, "nothing was named — this test would prove nothing"

    # a second pass over the same run must open by telling each culture what it
    # has already spent, seeded from the cache rather than from this process
    second = FlavorPass(cfg, store, FakeProvider())
    second.generate_labels(run_id, voices)
    assert second._taken, "the spent-name list was not seeded from the cache"
    quoted = {n for names in second._taken.values() for n in names}
    assert quoted & issued, "cached names never reached the spent list"


def test_the_spent_name_list_is_capped_so_the_prompt_cannot_run_away(conn):
    """a lineage can accumulate hundreds of names; the prompt cannot carry them all."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    cfg = replace(cfg, flavor=replace(cfg.flavor, taken_names_shown=3))
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, FlavorStore(conn), provider)
    voices = pass_.generate_voices(run_id)
    pass_._voices = voices
    voice = next(iter(voices.values()))
    pass_._taken = {voice["settlement"]: [f"nameone-{i}" for i in range(20)]}

    provider.calls.clear()
    pass_._label_batch(
        {"voice": voice["settlement"], "dimension": "dim0", "sha": "x",
         "items": [{"id": 1, "parent": None, "born": 10, "peak": 5,
                    "born_settlement": voice["settlement"]}]},
        voice, {},
    )
    prompt = provider.calls[-1]["prompt"]
    assert "ALREADY USED" in prompt
    assert "nameone-19" in prompt, "the most recent names must be the ones shown"
    assert "nameone-0" not in prompt, "the list must be capped"
    assert "and 17 earlier names" in prompt, "the truncation must be stated, not silent"


def _narration_pass(cfg, store, provider):
    return FlavorPass(cfg, store, provider)


def test_a_real_name_from_another_event_is_still_a_fabrication(conn):
    """the allowlist is per event, not per world.

    the chronicle said "the custom of Pritha Klunu Drinu diminished in
    settlement 28" for an event whose only value was the seed `dowry`. the name
    is real; it just belongs to a different custom, born five years later. a
    world-wide allowlist waves that through.
    """
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    event = {
        "id": 1, "year": 634, "type": "trait_majority_lost", "settlement_id": 28,
        "other_id": None, "dimension": "marriage_custom", "from_name": "dowry",
        "to_name": None, "magnitude": 0.49, "detail": {"holders": 66},
        "causes": {"drift": 1.0}, "principals": 3,
    }
    _, numbers, names = pass_._event_facts(event)

    faults = pass_.narration_faults(
        "The custom of Pritha Klunu Drinu diminished in settlement 28.", numbers, names
    )
    assert any("Pritha" in f for f in faults), faults

    # the event's own custom is fine
    assert pass_.narration_faults(
        "Settlement 28 let the dowry custom lapse.", numbers, names
    ) == []


def test_invented_people_are_caught_and_figures_render_as_roles(conn):
    """8 of 58 narrations named individuals nobody had named."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    event = {
        "id": 2, "year": 636, "type": "settlement_conquered", "settlement_id": 20,
        "other_id": 30, "dimension": None, "from_name": None, "to_name": None,
        "magnitude": 16.0, "detail": {"killed": 16, "tribute": 63.5504527728},
        "causes": {"conquest": 1.0}, "principals": 6,
    }
    line, numbers, names = pass_._event_facts(event)

    assert "THEY HAVE NO NAMES" in line, "a bare count is what invented Kaelen"
    assert "role" in line
    faults = pass_.narration_faults(
        "Settlement 30 conquered settlement 20, involving Kaelen, Lyra and Sorin.",
        numbers, names,
    )
    assert len([f for f in faults if "Kaelen" in f or "Lyra" in f or "Sorin" in f]) == 3


def test_numbers_are_pre_rounded_and_ungiven_figures_are_rejected(conn):
    """"a tribute of sixty-three point five five zero four five two seven..."."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    event = {
        "id": 3, "year": 636, "type": "settlement_conquered", "settlement_id": 20,
        "other_id": 30, "dimension": None, "from_name": None, "to_name": None,
        "magnitude": 16.0, "detail": {"killed": 16, "tribute": 63.5504527728},
        "causes": {"conquest": 1.0}, "principals": 0,
    }
    line, numbers, names = pass_._event_facts(event)

    assert "63.5504" not in line, "the raw float reached the prompt"
    assert "64" in numbers, f"the tribute was not pre-rounded: {sorted(numbers)}"
    # a figure nobody supplied
    assert pass_.narration_faults("It cost 4712 lives.", numbers, names)
    # and spelling a number out is rejected even when the value is right
    assert any("spells a number out" in f for f in
               pass_.narration_faults("Sixteen died.", numbers, names))
    assert pass_.narration_faults(
        "In 636, settlement 30 conquered settlement 20, killing 16.", numbers, names
    ) == []


def test_a_later_confirmation_year_never_reaches_the_prompt(conn):
    """a chronicle entry dated 636 citing a confirmation in 661 reads as an error."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    line, numbers, _ = pass_._event_facts({
        "id": 4, "year": 636, "type": "trait_extinct", "settlement_id": None,
        "other_id": None, "dimension": "food_taboo", "from_name": "Drinu Shatha",
        "to_name": None, "magnitude": 115.0, "principals": 0, "causes": {"drift": 1.0},
        "detail": {"permanent": True, "absent_years": 25, "confirmed_in": 661,
                   "peak_practitioners": 115},
    })
    assert "661" not in line and "661" not in numbers
    assert "115" in numbers, "the real peak must survive"


def test_an_unsupportable_sentence_falls_back_to_a_true_one(conn):
    """the chronicle must never contain a false sentence; a dull one is fine."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    for event, expect in (
        ({"id": 5, "year": 601, "type": "settlement_conquered", "settlement_id": 52,
          "other_id": 58, "dimension": None, "from_name": None, "to_name": None,
          "magnitude": 16.0, "detail": {"killed": 16}, "causes": {}, "principals": 0},
         "settlement 58 conquered settlement 52"),
        ({"id": 6, "year": 615, "type": "trait_extinct", "settlement_id": None,
          "other_id": None, "dimension": "greeting_form", "from_name": "K'tari",
          "to_name": None, "magnitude": 149.0, "detail": {"peak_practitioners": 149},
          "causes": {"drift": 1.0}, "principals": 0},
         "K'tari"),
    ):
        sentence = pass_._template_sentence(event)
        assert expect in sentence, sentence
        # and the fallback must itself pass the guard it exists to satisfy
        _, numbers, names = pass_._event_facts(event)
        assert pass_.narration_faults(sentence, numbers, names) == [], sentence


def test_context_only_fields_never_reach_the_narration_prompt(conn):
    """showing a field the sentence must not use is an invitation to use it.

    a divergence event carries `conqueror` and `conquered` as context for WHY
    the cultures parted; shown them, the model wrote "settlement 12 conquered
    settlement 59" inside a sentence about divergence.
    """
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    line, numbers, _ = pass_._event_facts({
        "id": 7, "year": 600, "type": "culture_diverged", "settlement_id": 24,
        "other_id": 59, "dimension": None, "from_name": None, "to_name": None,
        "magnitude": 0.2857, "principals": 6, "causes": {"migration_wave": 0.56},
        "detail": {"of": 7, "kin": False, "was": 0.429, "conquered": 59,
                   "conqueror": 12, "shared_customs": 2},
    })
    assert "12" not in numbers, "the conqueror leaked into the allowlist"
    assert "conquer" not in line, f"a context-only field reached the prompt: {line}"
    assert "2 customs shared" in line and "out of 7" in line


def test_participants_are_mentioned_only_where_they_acted(conn):
    """"prominent elders and the leading families participated" on half the
    chronicle is a tic, not a fact worth stating."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())

    def line_for(kind):
        return pass_._event_facts({
            "id": 8, "year": 620, "type": kind, "settlement_id": 3, "other_id": 4,
            "dimension": "food_taboo", "from_name": "Grashu", "to_name": None,
            "magnitude": 1.0, "principals": 6, "causes": {"drift": 1.0},
            "detail": {"holders": 60, "population": 120, "killed": 16,
                       "years_held": 60, "peak_practitioners": 90},
        })[0]

    assert "figures of high standing" in line_for("settlement_conquered")
    assert "figures of high standing" in line_for("trait_majority_gained")
    assert "figures of high standing" not in line_for("culture_diverged")
    assert "figures of high standing" not in line_for("trait_extinct")


def test_the_allowlist_is_stated_in_the_prompt_not_only_enforced(conn):
    """the model learned the rule only by being corrected — a 47% retry burn."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    line, numbers, _ = pass_._event_facts({
        "id": 9, "year": 604, "type": "trait_majority_gained", "settlement_id": 8,
        "other_id": None, "dimension": "greeting_form", "from_name": "palm_raised",
        "to_name": "S'tami", "magnitude": 0.91, "principals": 3,
        "causes": {"conquest": 1.0}, "detail": {"holders": 115, "population": 126},
    })
    assert "the ONLY proper nouns this sentence may contain" in line
    assert '"S\'tami"' in line and '"palm_raised"' in line
    assert "the ONLY numbers it may contain" in line
    for figure in ("115", "126", "604", "8"):
        assert figure in numbers

    # an event with no names says so rather than leaving the slot blank
    bare, _, _ = pass_._event_facts({
        "id": 10, "year": 601, "type": "settlement_conquered", "settlement_id": 52,
        "other_id": 58, "dimension": None, "from_name": None, "to_name": None,
        "magnitude": 16.0, "principals": 0, "causes": {}, "detail": {"killed": 16},
    })
    assert "none at all" in bare


def test_every_event_type_has_its_own_template(conn):
    """the fallback floor should read plain, not broken."""
    cfg, run_id = logged_run(conn, years=200)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    for kind in ("settlement_conquered", "settlement_freed", "trait_extinct",
                 "mutation_survived", "trait_majority_gained", "trait_majority_lost",
                 "culture_converged", "culture_diverged"):
        event = {
            "id": 11, "year": 640, "type": kind, "settlement_id": 5, "other_id": 6,
            "dimension": "food_taboo", "from_name": "Grashu", "to_name": "Vnithra",
            "magnitude": 12.0, "principals": 0, "causes": {"drift": 1.0},
            "detail": {"holders": 60, "population": 120, "killed": 16,
                       "years_held": 60, "peak_practitioners": 90,
                       "shared_customs": 2, "of": 7},
        }
        sentence = pass_._template_sentence(event)
        assert "something happened" not in sentence, kind
        assert f"an event of kind {kind}" not in sentence, f"{kind} has no template"
        assert sentence.startswith(f"In 640,") and sentence.endswith("."), sentence
        # the floor must satisfy the guard it exists to satisfy
        _, numbers, names = pass_._event_facts(event)
        assert pass_.narration_faults(sentence, numbers, names) == [], (kind, sentence)


def test_a_dropped_name_records_which_guard_rejected_it(conn):
    """two guards drop names, and the report has to say which one fired.

    reporting a collision as a leak sends you looking at the dictionary for a
    name that was perfectly invented and merely already taken — and the reporting
    code crashed outright on the missing key.
    """
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, CollidingProvider(stubborn=True))
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    assert pass_.rejected, "nothing was dropped — this test would prove nothing"
    for r in pass_.rejected:
        assert r.get("leaked") or r.get("collided"), f"unattributed rejection: {r}"
        assert "label" in r
    assert any(r.get("collided") for r in pass_.rejected)


def _label_prompts(provider):
    return [c for c in provider.calls if "- variant " in c["prompt"]]


class SilentProvider(FakeProvider):
    """answers with an empty name for some variants and omits others entirely."""

    def complete(self, system, prompt, schema, max_tokens):
        if "labels" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        labels = []
        vids = [int(line.split()[2].rstrip(":")) for line in prompt.splitlines()
                if line.startswith("- variant ")]
        for i, vid in enumerate(vids):
            if i % 3 == 0:
                labels.append({"variant_id": vid, "label": "", "note": ""})
            elif i % 3 == 1:
                continue  # never mentioned at all
            else:
                labels.append({"variant_id": vid,
                               "label": f"tirenu-{self.dimension_code(prompt)}-{vid}",
                               "note": "changed"})
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        return Completion(data={"labels": labels})


def test_an_empty_name_is_not_reported_as_a_collision(conn):
    """the two have different causes and different fixes.

    counting a blank as a collision reports a crowded phonology when the model
    simply returned nothing, and the run's numbers stop adding up.
    """
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    pass_ = FlavorPass(cfg, FlavorStore(conn), SilentProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    assert pass_.stats["blank"] > 0, "the silent provider must have returned blanks"
    assert pass_.stats["unanswered"] > 0, "it must also have omitted variants"
    assert pass_.stats["collided"] == 0, "blanks were miscounted as collisions"
    assert all(r.get("blank") for r in pass_.rejected if not r.get("leaked")
               and not r.get("collided"))
    # a blank gets the same one-retry courtesy as a leak or a collision: it was
    # dropping them outright that took a run from 9 names to 0
    assert any("EMPTY name" in c["prompt"] for c in _label_prompts(pass_.provider)), (
        "a blank name was never re-asked for"
    )


def test_a_name_already_in_the_cache_cannot_be_issued_again(conn):
    """uniqueness is scoped to the run, so an earlier session's names are spent."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    first = FlavorPass(cfg, store, FakeProvider())
    voices = first.generate_voices(run_id)
    first.generate_labels(run_id, voices)
    already = set(store.existing_texts(run_id, "variant_label").values())
    assert already

    second = FlavorPass(cfg, store, FakeProvider())
    second.generate_labels(run_id, voices)
    assert already & {r["label"] for r in second.rejected} == set()
    # the second pass starts with every cached name already spent
    assert {second._name_key(a) for a in already} <= second._used


def test_a_daughter_ignoring_its_own_drift_is_counted_disobedient(conn):
    """the check must read the born-in settlement's voice, not the root's.

    this is the failure that reported zero on the first qwen3-14b run while the
    true figure was 8 of 8: batching by lineage is a cost decision, and it must
    not become the unit of judgement.
    """
    cfg, run_id = logged_run(conn, years=300, mutation_rate=0.01)
    pass_ = FlavorPass(cfg, FlavorStore(conn), FakeProvider())
    voices = pass_.generate_voices(run_id)
    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert daughters, "no daughter settlement — this test would prove nothing"

    daughter = daughters[0]
    root = voices[daughter["lineage"]]
    # the daughter gave up a sound its parent uses freely
    daughter["phonology"] = _drifted_phonology(
        root["phonology"], {"sounds_taken_up": [], "sounds_given_up": ["q"]}
    )
    pass_._voices = voices
    batch = {"items": [{"id": 1, "born_settlement": daughter["settlement"]}]}
    label = [{"variant_id": 1, "label": "qanaq"}]

    assert profile_fit("qanaq", root["phonology"]).obedient, (
        "the root permits q — checking against it would report nothing"
    )
    pass_.f = replace(cfg.flavor, max_disobedient_share=1.0)  # count, don't abort
    pass_._check_obedience(batch, root, label)
    assert pass_.disobedient, "a daughter ignoring its own drift went uncounted"
    assert pass_.disobedient[0]["settlement"] == daughter["settlement"]


def test_a_daughters_drift_reaches_the_naming_prompt_as_a_rule_not_prose(conn):
    """the batch's system prompt carries the ROOT's phonology, so a daughter's
    line has to correct it concretely.

    stating the drift only as prose left the model reading an authoritative sound
    list that permitted the very sound the settlement had dropped — both qwen
    models then used it, and the failure looked like disobedience when the prompt
    was misinforming them.
    """
    cfg, run_id = logged_run(conn, years=300, mutation_rate=0.01)
    provider = FakeProvider()
    pass_ = FlavorPass(cfg, FlavorStore(conn), provider)
    voices = pass_.generate_voices(run_id)
    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert daughters, "no daughter settlement — this test would prove nothing"

    # give one daughter a concrete drift, then name variants born there
    daughter = daughters[0]
    root = voices[daughter["lineage"]]
    daughter["phonology"] = _drifted_phonology(
        root["phonology"], {"sounds_taken_up": [], "sounds_given_up": ["k"]}
    )
    provider.calls.clear()
    pass_.generate_labels(run_id, voices)

    born_here = [
        c for c in provider.calls
        if f"settlement {daughter['settlement']} speech has drifted" in c["prompt"]
    ]
    assert born_here, "no variant was named for the drifted settlement"
    for call in born_here:
        # as a rule with the letter in it, not a paragraph to infer letters from
        assert "FORBIDDEN letters: k" in call["prompt"], (
            "the daughter's dropped sound never reached the prompt as a rule"
        )


def test_a_profile_too_thin_to_vary_in_is_regenerated():
    """collisions are what over-obedience to a narrow phonology looks like."""
    thin = {
        "phonology": {"syllable_shapes": ["CVC"], "consonants": ["k", "m", "z"],
                      "vowels": ["a", "e"],
                      "favoured_sounds": ["k", "m", "z", "a", "e"],
                      "avoided_sounds": ["b"], "minimalist": False, "feel": "spare"},
        "naming": {"practice_names": "one root", "personal_names": "one root",
                   "conventions": [], "name_shape": {
                       "words_min": 1, "words_max": 1,
                       "syllables_min": 1, "syllables_max": 1}},
    }
    problems = profile_deficiencies(thin, min_consonants=8)
    assert any("usable consonants" in p for p in problems)
    assert any("syllable shape" in p for p in problems)
    assert any("one exact length" in p for p in problems)

    # a culture that says it is deliberately spare is allowed to be
    minimal = {**thin, "phonology": {**thin["phonology"], "minimalist": True}}
    assert not any("usable consonants" in p for p in profile_deficiencies(minimal, 8))


def test_a_profile_whose_favoured_sounds_are_all_vowels_is_regenerated():
    """stage 2 names from favoured_sounds, not from the consonant inventory.

    qwen3-32b passed the consonant count with a full inventory and then listed
    only a, e, i as favoured — so the naming prompt offered three vowels and the
    model produced `?eai`. the count was measured on a field nobody reads.
    """
    voice = {
        "phonology": {"syllable_shapes": ["CV", "CVC"],
                      "consonants": ["l", "m", "n", "p", "r", "s", "t", "v"],
                      "vowels": ["a", "e", "i"],
                      "favoured_sounds": ["a", "e", "i"],
                      "avoided_sounds": [], "minimalist": False, "feel": "open"},
        "naming": {"practice_names": "a root and a suffix",
                   "personal_names": "a root and a suffix", "conventions": [],
                   "name_shape": {"words_min": 1, "words_max": 3,
                                  "syllables_min": 1, "syllables_max": 3}},
    }
    problems = profile_deficiencies(voice, min_consonants=8)
    assert any("only 0 consonants" in p for p in problems), problems
    # and the inventory alone does not rescue it
    assert not any("usable consonants" in p for p in problems)


def test_a_profile_with_no_favoured_vowels_is_regenerated():
    """the mirror of the consonant check, and the one that cost a whole run.

    told to favour consonants, qwen3-32b returned l, m, p, r and no vowels —
    leaving syllable shapes like CV unbuildable. it then returned an empty string
    for all 16 names rather than saying it could not comply.
    """
    voice = {
        "phonology": {"syllable_shapes": ["CV", "CVC"],
                      "consonants": ["l", "m", "n", "p", "r", "s", "t", "v"],
                      "vowels": [],
                      "favoured_sounds": ["l", "m", "p", "r"],
                      "avoided_sounds": [], "minimalist": False, "feel": "percussive"},
        "naming": {"practice_names": "a root and a suffix",
                   "personal_names": "a root and a suffix",
                   "conventions": ["hyphenated"],
                   "name_shape": {"words_min": 1, "words_max": 3,
                                  "syllables_min": 1, "syllables_max": 3}},
    }
    assert any("only 0 vowels" in p for p in profile_deficiencies(voice, 8))


def test_the_naming_prompt_does_not_contradict_the_profiles_name_shape():
    """the template hardcoded 'two to four words' while the profile said 1 to 2.

    a prompt that states two different lengths for the same name is one the model
    cannot satisfy, and qwen3-32b answered it with empty strings.
    """
    from mores.flavor import LABEL_SYSTEM_TEMPLATE

    assert "two to four words" not in LABEL_SYSTEM_TEMPLATE
    assert "{name_shape}" in LABEL_SYSTEM_TEMPLATE


def test_a_profile_missing_its_naming_prose_is_regenerated():
    """an empty required field renders as a blank line in the prompt, not an error."""
    voice = {
        "phonology": {"syllable_shapes": ["CV", "CVC"],
                      "consonants": ["l", "m", "n", "p", "r", "s", "t", "v"],
                      "vowels": ["a", "e"],
                      "favoured_sounds": ["l", "m", "n", "p", "a", "e"],
                      "avoided_sounds": [], "minimalist": False, "feel": "open"},
        "naming": {"practice_names": "", "personal_names": "  ", "conventions": [],
                   "name_shape": {"words_min": 1, "words_max": 3,
                                  "syllables_min": 1, "syllables_max": 3}},
    }
    problems = profile_deficiencies(voice, min_consonants=8)
    assert any("practice_names is empty" in p for p in problems)
    assert any("personal_names is empty" in p for p in problems)


def test_forget_clears_the_cache_so_a_new_model_can_regenerate(conn):
    """the cache is what makes the pass deterministic, which also makes a bad
    name permanent until something deliberately removes it."""
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)
    assert store.existing_texts(run_id, "variant_label")

    counts = store.forget(run_id, None)
    assert counts["voices"] > 0 and counts["labels"] > 0
    assert store.existing_texts(run_id, "variant_label") == {}
    assert store.existing_voices(run_id) == {}
    # variants went back to opaque ids, so a re-run names them again
    opaque = scalar(
        conn,
        "select count(*) from trait_variant where run_id = %s and not is_seed "
        "and label like '%%#%%'", (run_id,),
    )
    assert opaque > 0
    assert pass_.plan(run_id).calls > 0


def test_forget_can_be_scoped_to_one_founding_line(conn):
    cfg, run_id = logged_run(conn, years=300, mutation_rate=0.01)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)
    total = len(store.existing_voices(run_id))

    roots = [v["settlement"] for v in voices.values() if v["parent"] is None]
    scope = set(pass_.scoped(run_id, roots[0]))
    counts = store.forget(run_id, scope)

    assert counts["voices"] == len(scope)
    remaining = store.existing_voices(run_id)
    assert len(remaining) == total - len(scope)
    assert not (set(remaining) & scope)


def test_latency_and_guard_stats_are_measured_not_guessed(conn):
    cfg, run_id = logged_run(conn, years=250, mutation_rate=0.01)
    store = FlavorStore(conn)
    provider = LeakyProvider()
    pass_ = FlavorPass(cfg, store, provider)
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices)

    st = pass_.stats
    assert st["calls"] == len(provider.calls)
    assert len(st["latencies"]) == st["calls"]
    assert st["seconds"] >= 0
    assert st["leaked"] > 0, "the leaky provider must have leaked"
    assert st["retried_batches"] > 0


# ------------------------------------------------- the naming stages' reads


def bare_run(conn, last_year=500):
    """a run row with no sim behind it, so tests can state events exactly."""
    with conn.cursor() as cur:
        cur.execute(
            "insert into run (label, seed, trait_fingerprint, trait_schema, config, last_year) "
            "values ('synthetic', 1, 'f', '[]'::jsonb, '{}'::jsonb, %s) returning id",
            (last_year,),
        )
        run_id = cur.fetchone()[0]
    conn.commit()
    return run_id


def put_settlement(conn, run_id, sid, parent=None, founded=0, x=0.0, y=0.0, extinct=None):
    with conn.cursor() as cur:
        cur.execute(
            "insert into settlement (run_id, id, founded, parent_id, x, y, extinct) "
            "values (%s, %s, %s, %s, %s, %s, %s)",
            (run_id, sid, founded, parent, x, y, extinct),
        )
    conn.commit()


def put_event(conn, run_id, year, type_, settlement, other, detail=None):
    with conn.cursor() as cur:
        cur.execute(
            "insert into narrative_event (run_id, year, type, settlement_id, other_id, "
            "trigger, detail) values (%s, %s, %s, %s, %s, 'conquest', %s) returning id",
            (run_id, year, type_, settlement, other, json.dumps(detail or {})),
        )
        event_id = cur.fetchone()[0]
    conn.commit()
    return event_id


def put_snapshot(conn, run_id, year, sid, traits):
    with conn.cursor() as cur:
        cur.execute(
            "insert into culture_snapshot (run_id, year, settlement_id, population, "
            "cohesion, traits) values (%s, %s, %s, 10, 1.0, %s)",
            (run_id, year, sid, json.dumps(traits)),
        )
    conn.commit()


def test_subjugation_intervals_close_on_freeing_and_stay_open_otherwise(conn):
    """a freed event self-describes its whole interval; a conquest never freed
    runs to the settlement's death or the end of the record."""
    run_id = bare_run(conn, last_year=500)
    put_settlement(conn, run_id, 1)
    put_settlement(conn, run_id, 2)
    put_settlement(conn, run_id, 3)
    put_settlement(conn, run_id, 4, extinct=250)
    # settlement 1: held by 2 for years 100-160, then taken by 3 and never freed
    put_event(conn, run_id, 100, "settlement_conquered", 1, 2, {"killed": 5})
    put_event(conn, run_id, 160, "settlement_freed", 1, 2,
              {"years_held": 60, "held_by": 2})
    put_event(conn, run_id, 300, "settlement_conquered", 1, 3, {"killed": 4})
    # settlement 4: taken by 2 and extinct before the run ends
    put_event(conn, run_id, 200, "settlement_conquered", 4, 2, {"killed": 3})

    store = FlavorStore(conn)
    intervals = store.subjugation_intervals(run_id)

    assert {
        "settlement": 1, "conqueror": 2, "from_year": 100, "to_year": 160,
        "open": False,
    } in intervals
    assert {
        "settlement": 1, "conqueror": 3, "from_year": 300, "to_year": 500,
        "open": True,
    } in intervals
    assert {
        "settlement": 4, "conqueror": 2, "from_year": 200, "to_year": 250,
        "open": True,
    } in intervals
    assert len(intervals) == 3


def test_a_reconquest_while_held_collapses_to_the_latest_conqueror(conn):
    """two conquests with no freeing between them are one occupation, held at
    the end by whoever took it last."""
    run_id = bare_run(conn, last_year=500)
    for sid in (1, 2, 5):
        put_settlement(conn, run_id, sid)
    put_event(conn, run_id, 300, "settlement_conquered", 1, 2, {})
    put_event(conn, run_id, 350, "settlement_conquered", 1, 5, {})

    intervals = FlavorStore(conn).subjugation_intervals(run_id)
    assert intervals == [{
        "settlement": 1, "conqueror": 5, "from_year": 300, "to_year": 500,
        "open": True,
    }]


def test_a_conquest_inside_a_closed_interval_opens_nothing(conn):
    """the freed event already accounts for it — it is the same occupation."""
    run_id = bare_run(conn, last_year=500)
    for sid in (1, 2):
        put_settlement(conn, run_id, sid)
    put_event(conn, run_id, 120, "settlement_conquered", 1, 2, {})
    put_event(conn, run_id, 160, "settlement_freed", 1, 2,
              {"years_held": 60, "held_by": 2})

    intervals = FlavorStore(conn).subjugation_intervals(run_id)
    assert intervals == [{
        "settlement": 1, "conqueror": 2, "from_year": 100, "to_year": 160,
        "open": False,
    }]


def test_snapshot_series_returns_census_years_ascending(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 1)
    put_snapshot(conn, run_id, 200, 1, {"dim0": "v0_1"})
    put_snapshot(conn, run_id, 100, 1, {"dim0": "v0_0"})
    put_snapshot(conn, run_id, 100, 2, {"dim0": "v0_9"})

    series = FlavorStore(conn).snapshot_series(run_id, 1)
    assert series == [(100, {"dim0": "v0_0"}), (200, {"dim0": "v0_1"})]


def test_trait_similarity_counts_equal_keys_over_the_union():
    from mores.flavor import trait_similarity

    assert trait_similarity({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}) == pytest.approx(1 / 3)
    assert trait_similarity({"a": 1}, {"a": 1}) == 1.0
    assert trait_similarity({"a": 1}, {"b": 1}) == 0.0
    # two empty cultures differ in nothing
    assert trait_similarity({}, {}) == 1.0


def test_neighbor_map_reaches_by_radius_and_war_minus_own_members(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0, x=0.0, y=0.0)
    put_settlement(conn, run_id, 1, parent=0, x=1.0, y=0.0)
    put_settlement(conn, run_id, 2, x=5.0, y=0.0)
    put_settlement(conn, run_id, 3, x=50.0, y=50.0)
    # far outside the radius, but war-linked to a member of line 0
    put_event(conn, run_id, 120, "settlement_conquered", 3, 1, {})

    store = FlavorStore(conn)
    reach = store.neighbor_map(run_id, store.settlements(run_id), radius=10.0)

    assert reach[0] == {2, 3}, "line 0 reaches 2 by distance and 3 by war"
    assert 1 not in reach, "a daughter is not an observer — its line is"
    assert reach[2] == {0, 1}
    assert reach[3] == {1}, "the war link reaches back to the settlement it names"


# ------------------------------------------- one spent-name pool, all stages


def put_text(conn, run_id, kind, subject, text, detail=None, settlement=None):
    with conn.cursor() as cur:
        cur.execute(
            "insert into flavor_text (run_id, kind, subject, text, detail, "
            "settlement_id, model, prompt_sha) values (%s, %s, %s, %s, %s, %s, 'fake', '')",
            (run_id, kind, subject, text, json.dumps(detail or {}), settlement),
        )
    conn.commit()


def fake_voice(settlement, lineage, parent=None):
    """a voice shaped like existing_voices returns, without a provider call."""
    return {
        "settlement": settlement, "lineage": lineage, "parent": parent,
        "phonology": {
            "syllable_shapes": ["CV", "CVC"],
            "consonants": ["k", "t", "p", "v", "n", "r", "l", "th"],
            "vowels": ["a", "e", "i"],
            "favoured_sounds": ["k", "t", "p", "v", "n", "r", "l", "a", "e", "i"],
            "avoided_sounds": ["b"],
            "minimalist": False, "feel": "plain",
        },
        "naming": {
            "practice_names": "compound of act and place",
            "personal_names": "given plus parent's given",
            "conventions": ["epithet after a deed"],
            "name_shape": {"words_min": 1, "words_max": 3,
                           "syllables_min": 1, "syllables_max": 3},
        },
        "register": "plain and concrete", "deviations": None,
    }


def test_seed_used_folds_every_naming_kind_into_the_collision_guard(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_settlement(conn, run_id, 1, parent=0)
    kinds = {
        "figure_name": ("figure:7", "Tharek"),
        "dynasty_name": ("dynasty:7", "Onuvar"),
        "line_name": ("line:0", "Velkani"),
        "settlement_name": ("settlement:1", "Velkara"),
        "exonym": ("exonym:0:9", "Velkra"),
        "imposed_name": ("imposed:9:100", "Velkhold"),
    }
    for kind, (subject, text) in kinds.items():
        put_text(conn, run_id, kind, subject, text, settlement=1)

    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), FakeProvider())
    pass_._seed_used(run_id)

    for _, text in kinds.values():
        assert pass_._name_key(text) in pass_._used, text
    # the settlement_id 1 rows all resolve to founding line 0's spent list
    assert set(pass_._taken) == {0}
    assert sorted(pass_._taken[0]) == sorted(t for _, t in kinds.values())


class NamedFigureProvider(FakeProvider):
    """answers every figure in a batch with one fixed name."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name

    def complete(self, system, prompt, schema, max_tokens):
        import re

        if "figures" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        agents = [int(m.group(1)) for m in re.finditer(r"agent_id (\d+)", prompt)]
        return Completion(data={"figures": [
            {"agent_id": a, "name": self.name} for a in agents
        ]})


def test_a_figure_cannot_take_a_name_a_place_already_spent(conn):
    """the collision guard is only as good as what it was told is taken."""
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Velkara", settlement=0)
    event_id = put_event(conn, run_id, 100, "settlement_conquered", 0, None, {})
    with conn.cursor() as cur:
        cur.execute(
            "insert into narrative_principal (run_id, event_id, settlement_id, "
            "agent_id, rank, standing, age) values (%s, %s, 0, 7, 1, 1.0, 40)",
            (run_id, event_id),
        )
    conn.commit()

    cfg = replace(
        tiny_config(5, 6, 7),
        flavor=replace(FlavorCfg(), kin_figure_events=1),
    )
    pass_ = FlavorPass(cfg, FlavorStore(conn), NamedFigureProvider("Velkara"))
    written = pass_.generate_figure_names(run_id, {0: fake_voice(0, 0)}, min_events=1)

    assert written == 0
    assert pass_.stats["collided"] == 1
    assert any(r.get("collided") for r in pass_.rejected)
    assert FlavorStore(conn).existing_texts(run_id, "figure_name") == {}


# --------------------------------------------- endonyms: lines and places


def _alpha(number: int) -> str:
    """positive integers as b-free letters, obeying the fake phonology."""
    alphabet = "acdefghijklmnopqrstuvwxyz"
    letters = ""
    while number:
        number, remainder = divmod(number - 1, len(alphabet))
        letters = alphabet[remainder] + letters
    return letters


class PlaceNamingProvider(FakeProvider):
    """answers single-name requests with unique invented names, in order."""

    def __init__(self, fixed=None) -> None:
        super().__init__()
        self.fixed = list(fixed or [])
        self.n = 0

    def complete(self, system, prompt, schema, max_tokens):
        keys = schema.get("properties", {})
        if list(keys) == ["name"]:
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            if self.fixed:
                return Completion(data={"name": self.fixed.pop(0)})
            self.n += 1
            return Completion(data={"name": f"zar{_alpha(self.n)}un"})
        return super().complete(system, prompt, schema, max_tokens)


def test_a_disobedient_place_name_is_retried_with_the_forbidden_sound():
    provider = PlaceNamingProvider(
        fixed=["Strakh Klunu Drathu", "Strakh Khunu Drathu"]
    )
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    phonology = fake_voice(44, 0, parent=0)["phonology"]
    phonology["favoured_sounds"] = [
        sound for sound in phonology["favoured_sounds"] if sound != "l"
    ]
    phonology["avoided_sounds"] = ["l"]

    name = pass_._guarded_name(
        "system", "name the daughter settlement", phonology, lineage=0
    )

    assert name == "Strakh Khunu Drathu"
    assert len(provider.calls) == 2
    assert "forbidden sound(s) l" in provider.calls[1]["prompt"].lower()
    assert pass_.disobedient == []


def test_two_disobedient_place_names_fall_back_to_a_voice_safe_form():
    provider = PlaceNamingProvider(fixed=["Khluthu", "Gruthu"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    phonology = fake_voice(3, 3)["phonology"]
    phonology["avoided_sounds"] = ["u"]

    name = pass_._guarded_name(
        "system", "name the subject settlement", phonology, lineage=3
    )

    assert name is not None
    assert profile_fit(name, phonology).obedient
    assert pass_.stats["fallback_shifts"] == 1
    assert pass_.disobedient == []


def test_an_oversized_name_is_retried_before_it_reaches_the_cache():
    provider = PlaceNamingProvider(fixed=["Khlatha" * 14, "Khlatha Vekari"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)

    name = pass_._guarded_name(
        "system", "name the subject settlement", fake_voice(3, 3)["phonology"], 3
    )

    assert name == "Khlatha Vekari"
    assert pass_.stats["oversized"] == 1
    assert "too long" in provider.calls[1]["prompt"].lower()


def test_a_second_distinct_guard_failure_gets_one_final_correction():
    oversized = "Khlatha" * 14
    provider = PlaceNamingProvider(fixed=[oversized, "Vekatha", "Khlatha Vekari"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    pass_._used.add(pass_._name_key("Vekatha"))

    name = pass_._guarded_name(
        "system", "name the subject settlement", fake_voice(3, 3)["phonology"], 3
    )

    assert name == "Khlatha Vekari"
    assert len(provider.calls) == 3
    assert pass_.stats["oversized"] == 1
    assert pass_.stats["collided"] == 1
    assert pass_.stats["dropped"] == 0


def test_a_name_retries_a_local_output_limit_with_a_small_budget():
    class LimitThenNameProvider(PlaceNamingProvider):
        def __init__(self):
            super().__init__(fixed=["Khlatha"])
            self.budgets = []

        def complete(self, system, prompt, schema, max_tokens):
            self.budgets.append(max_tokens)
            if len(self.budgets) == 1:
                raise OutputLimitError("local model hit its output limit")
            return super().complete(system, prompt, schema, max_tokens)

    provider = LimitThenNameProvider()
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)

    name = pass_._guarded_name(
        "system", "name the subject settlement", fake_voice(3, 3)["phonology"], 3
    )

    assert name == "Khlatha"
    assert len(provider.budgets) == 2
    assert max(provider.budgets) <= 256
    assert pass_.stats["unanswered"] == 1


def test_a_rename_retries_an_unchanged_copy_but_accepts_a_near_form():
    prior = "Strivu Klunu Thrashtu"
    provider = PlaceNamingProvider(fixed=[prior, "Strivu Klunu Thrashti"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    pass_._used.add(pass_._name_key(prior))
    phonology = fake_voice(0, 0)["phonology"]

    name = pass_._guarded_name(
        "system",
        "shift the same place name",
        phonology,
        lineage=0,
        exempt={pass_._name_key(prior)},
        must_differ_from=prior,
    )

    assert name == "Strivu Klunu Thrashti"
    assert len(provider.calls) == 2
    assert "returned the prior spelling unchanged" in provider.calls[1][
        "prompt"
    ].lower()
    assert pass_.stats["unchanged"] == 1


def test_a_rename_falls_back_to_a_guarded_sound_shift_after_two_copies():
    prior = "Strivu Klunu Thrashtu"
    provider = PlaceNamingProvider(fixed=[prior, prior])
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    pass_._used.add(pass_._name_key(prior))

    name = pass_._guarded_name(
        "system",
        "shift the same place name",
        fake_voice(0, 0)["phonology"],
        lineage=0,
        exempt={pass_._name_key(prior)},
        must_differ_from=prior,
    )

    assert name == "Strivu Klunu Thrashta"
    assert len(provider.calls) == 2
    assert pass_.stats["unchanged"] == 2
    assert pass_.stats["fallback_shifts"] == 1


def test_a_rename_retries_a_distant_suffix_but_accepts_a_near_form():
    prior = "Strivu Klunu Thrashtu"
    provider = PlaceNamingProvider(
        fixed=["Strivu Klunu Thrashtu Vnamz", "Strivu Klunu Thrashti"]
    )
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=provider)
    pass_._used.add(pass_._name_key(prior))

    name = pass_._guarded_name(
        "system",
        "shift the same place name",
        fake_voice(0, 0)["phonology"],
        lineage=0,
        exempt={pass_._name_key(prior)},
        must_differ_from=prior,
    )

    assert name == "Strivu Klunu Thrashti"
    assert len(provider.calls) == 2
    assert "wandered too far from the prior spelling" in provider.calls[1][
        "prompt"
    ].lower()
    assert pass_.stats["distant_renames"] == 1


def test_line_names_are_generated_per_founding_line_and_cached(conn):
    cfg, run_id = logged_run(conn, years=250)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)

    namer = PlaceNamingProvider()
    pass_ = FlavorPass(cfg, store, namer)
    written = pass_.generate_line_names(run_id, voices)

    roots = {v["lineage"] for v in voices.values()}
    assert written == len(roots)
    texts = store.existing_texts(run_id, "line_name")
    assert set(texts) == {f"line:{root}" for root in roots}
    for call in namer.calls:
        assert "no latin" in call["system"], "the hard rule must reach every prompt"

    # a covered run makes zero requests
    again = PlaceNamingProvider()
    assert FlavorPass(cfg, store, again).generate_line_names(run_id, voices) == 0
    assert again.calls == []


class MaterialProvider(FakeProvider):
    def complete(self, system, prompt, schema, max_tokens):
        if "feel" in schema.get("properties", {}):
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            return Completion(data={key: f"made {key}" for key in schema["required"]})
        return super().complete(system, prompt, schema, max_tokens)


def test_region_kinds_ground_line_names_and_material_profiles(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0, x=10.0, y=10.0)
    with conn.cursor() as cur:
        cur.execute(
            "insert into region (run_id, id, kind) values (%s, 4, 'forest')",
            (run_id,),
        )
        cur.execute(
            "insert into settlement_region (run_id, settlement_id, region_id) "
            "values (%s, 0, 4)",
            (run_id,),
        )
    conn.commit()

    cfg = tiny_config(5, 6, 7)
    store = FlavorStore(conn)
    assert store.lineage_grounding(run_id, [0], 100)["_regions"] == ["forest"]

    namer = PlaceNamingProvider(fixed=["Vekatha"])
    FlavorPass(cfg, store, namer).generate_line_names(
        run_id, {0: fake_voice(0, 0)}
    )
    assert "their settlement sits in forest" in namer.calls[0]["prompt"]

    material = MaterialProvider()
    FlavorPass(cfg, store, material).generate_material_profiles(
        run_id, {0: fake_voice(0, 0)}, year=100
    )
    assert "their settlement sits in forest" in material.calls[0]["prompt"]


def test_a_region_word_returned_as_a_place_name_is_rejected(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    namer = PlaceNamingProvider(fixed=["Forest", "Vekatha"])
    store = FlavorStore(conn)

    written = FlavorPass(
        tiny_config(5, 6, 7), store, namer
    ).generate_settlement_names(run_id, {0: fake_voice(0, 0)})

    assert written == 1
    assert store.existing_texts(run_id, "settlement_name") == {
        "settlement:0": "Vekatha"
    }
    assert len(namer.calls) == 2, "the landscape leak must consume the retry"


def test_settlement_names_run_parents_first_with_the_parent_name_in_context(conn):
    cfg, run_id = logged_run(conn, years=300)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert daughters, "no daughter settlement — this test would prove nothing"

    namer = PlaceNamingProvider()
    pass_ = FlavorPass(cfg, store, namer)
    pass_.generate_line_names(run_id, voices)
    written = pass_.generate_settlement_names(run_id, voices)

    settlements = pass_.scoped(run_id, None)
    assert written == len(settlements)
    texts = store.existing_texts(run_id, "settlement_name")
    assert set(texts) == {f"settlement:{sid}" for sid in settlements}

    for d in daughters:
        sid, parent = d["settlement"], d["parent"]
        parent_name = texts[f"settlement:{parent}"]
        call = next(
            c for c in namer.calls if f"name settlement {sid}." in c["prompt"]
        )
        assert parent_name in call["prompt"], (
            "a daughter must be named with its parent's generated name in context"
        )
        assert "recognisable descendant" in call["prompt"]

    # a covered run makes zero requests
    again = PlaceNamingProvider()
    p2 = FlavorPass(cfg, store, again)
    assert p2.generate_line_names(run_id, voices) == 0
    assert p2.generate_settlement_names(run_id, voices) == 0
    assert again.calls == []


def test_a_daughters_drift_reaches_the_place_name_prompt_as_letters(conn):
    """same rule as variant labels: prose drift instructions do nothing."""
    cfg, run_id = logged_run(conn, years=300)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, FakeProvider())
    voices = pass_.generate_voices(run_id)
    daughters = [v for v in voices.values() if v["parent"] is not None]
    assert daughters, "no daughter settlement — this test would prove nothing"

    daughter = daughters[0]
    parent = voices[daughter["parent"]]
    daughter["phonology"] = _drifted_phonology(
        parent["phonology"], {"sounds_taken_up": [], "sounds_given_up": ["k"]}
    )
    namer = PlaceNamingProvider()
    pass_ = FlavorPass(cfg, store, namer)
    pass_.generate_settlement_names(run_id, voices)

    call = next(
        c for c in namer.calls
        if f"name settlement {daughter['settlement']}." in c["prompt"]
    )
    assert "FORBIDDEN letters: k" in call["prompt"], (
        "the daughter's dropped sound never reached the prompt as a rule"
    )


def test_a_daughter_is_told_not_to_copy_forbidden_sounds_from_its_parent(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_settlement(conn, run_id, 44, parent=0)
    put_text(
        conn,
        run_id,
        "settlement_name",
        "settlement:0",
        "Strivu Klunu Thrashtu",
        settlement=0,
    )
    parent = fake_voice(0, 0)
    daughter = fake_voice(44, 0, parent=0)
    daughter["phonology"] = _drifted_phonology(
        parent["phonology"],
        {"sounds_taken_up": [], "sounds_given_up": ["l"]},
    )
    namer = PlaceNamingProvider(fixed=["Strakh Khunu Drathu"])

    FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), namer).generate_settlement_names(
        run_id, {0: parent, 44: daughter}
    )

    assert "the parent name contains now-forbidden sound(s): l" in (
        namer.calls[0]["prompt"].lower()
    )
    assert "never preserve those sounds" in namer.calls[0]["prompt"].lower()


def test_a_place_cannot_take_a_name_a_figure_already_spent(conn):
    """the other half of the shared pool: place naming respects figure names."""
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "figure_name", "figure:7", "Vekatha",
             detail={"settlement": 0}, settlement=0)

    cfg = tiny_config(5, 6, 7)
    namer = PlaceNamingProvider(fixed=["Vekatha", "Vekatha"])
    pass_ = FlavorPass(cfg, FlavorStore(conn), namer)
    written = pass_.generate_settlement_names(run_id, {0: fake_voice(0, 0)})

    assert written == 0
    assert pass_.stats["collided"] == 2, "both attempts must be caught"
    assert pass_.stats["dropped"] == 1
    assert FlavorStore(conn).existing_texts(run_id, "settlement_name") == {}
    # and the retry told the model why
    assert any("ALREADY TAKEN" in c["prompt"] for c in namer.calls)


# --------------------------------------------------- name drift over time


def test_rename_points_cross_threshold_reset_and_cap():
    from mores.flavor import rename_points

    series = [
        (100, {"a": 1, "b": 1, "c": 1, "d": 1}),
        (200, {"a": 1, "b": 1, "c": 2, "d": 1}),  # 0.75 similar — no rename
        (300, {"a": 2, "b": 2, "c": 2, "d": 1}),  # 0.25 vs base — rename, reset
        (400, {"a": 2, "b": 2, "c": 2, "d": 2}),  # 0.75 vs NEW base — no
        (500, {"a": 3, "b": 3, "c": 3, "d": 2}),  # 0.25 vs new base — rename
    ]
    points = rename_points(series, threshold=0.5, cap=3)
    assert [p[0] for p in points] == [300, 500]
    # each point carries the culture it was last named under and the one now
    assert points[0][1] == series[0][1] and points[0][2] == series[2][1]
    assert points[1][1] == series[2][1]

    assert [p[0] for p in rename_points(series, 0.5, cap=1)] == [300]
    assert rename_points([], 0.5, 3) == []
    assert rename_points(series[:1], 0.5, 3) == []


def test_a_rename_is_cached_under_the_census_year_and_carries_what_changed(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    with conn.cursor() as cur:
        for vid, label in ((3, "Prenu"), (4, "Klavu")):
            cur.execute(
                "insert into trait_variant (run_id, dimension, variant_id, label, "
                "parent_id, born_year, born_in, peak_holders, is_seed) "
                "values (%s, 'dim1', %s, %s, null, 50, 0, 20, false)",
                (run_id, vid, label),
            )
    conn.commit()
    put_snapshot(conn, run_id, 100, 0, {"dim0": "v0_0", "dim1": "dim1#3"})
    put_snapshot(conn, run_id, 300, 0, {"dim0": "v0_9", "dim1": "dim1#4"})

    namer = PlaceNamingProvider(fixed=["Vekathi"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), namer)
    written = pass_.generate_renames(run_id, {0: fake_voice(0, 0)})

    assert written == 1
    texts = FlavorStore(conn).existing_texts(run_id, "settlement_name")
    assert texts["settlement:0@300"] == "Vekathi"
    with conn.cursor() as cur:
        cur.execute(
            "select detail from flavor_text where run_id = %s "
            "and subject = 'settlement:0@300'", (run_id,),
        )
        detail = cur.fetchone()[0]
    assert detail["prior"] == "Vekatha" and detail["year"] == 300
    assert detail["changed"]["dim1"] == ["Prenu", "Klavu"], (
        "the changed customs must resolve through trait_variant"
    )

    prompt = namer.calls[-1]["prompt"]
    assert "Vekatha" in prompt, "the prior name must be quoted"
    assert "sound shift, not a new word" in prompt
    assert "the spelling must change by at least one letter" in prompt.lower()
    assert "Prenu" in prompt and "Klavu" in prompt

    # a covered run makes zero requests
    again = PlaceNamingProvider()
    assert FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), again).generate_renames(
        run_id, {0: fake_voice(0, 0)}
    ) == 0
    assert again.calls == []


def test_a_rename_retries_the_prior_spelling_but_not_other_collisions(conn):
    """a rename stays recognisable without preserving the exact spelling."""
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_settlement(conn, run_id, 1)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:1", "Klavuna", settlement=1)
    put_text(conn, run_id, "figure_name", "figure:7", "Onuvar",
             detail={"settlement": 0}, settlement=0)
    for sid in (0, 1):
        put_snapshot(conn, run_id, 100, sid, {"dim0": "v0_0", "dim1": "v1_0"})
        put_snapshot(conn, run_id, 300, sid, {"dim0": "v0_9", "dim1": "v1_9"})

    # settlement 0 retries its exact prior spelling and accepts a near-form.
    # settlement 1 lands on a figure's name twice: rejected, dropped.
    namer = PlaceNamingProvider(
        fixed=["Vekatha", "Vekathi", "Onuvar", "Onuvar"]
    )
    pass_ = FlavorPass(
        tiny_config(5, 6, 7), FlavorStore(conn), namer
    )
    voices = {0: fake_voice(0, 0), 1: fake_voice(1, 1)}
    written = pass_.generate_renames(run_id, voices)

    texts = FlavorStore(conn).existing_texts(run_id, "settlement_name")
    assert written == 1
    assert texts["settlement:0@300"] == "Vekathi"
    assert "settlement:1@300" not in texts
    assert pass_.stats["unchanged"] == 1
    assert pass_.stats["collided"] == 2
    assert pass_.stats["dropped"] == 1


# ---------------------------------------------------------------- exonyms


class ExonymProvider(FakeProvider):
    """answers exonym batches, with fixed names where the test needs them."""

    def __init__(self, fixed=None) -> None:
        super().__init__()
        self.fixed = dict(fixed or {})
        self.n = 0

    def complete(self, system, prompt, schema, max_tokens):
        import re

        if list(schema.get("properties", {})) == ["name"]:
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            match = re.search(r"- settlement (\d+):", prompt)
            sid = int(match.group(1))
            if sid in self.fixed:
                name = self.fixed[sid]
            else:
                self.n += 1
                name = f"tor{_alpha(self.n)}ek"
            return Completion(data={"name": name})
        if "exonyms" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        out = []
        for m in re.finditer(r"- settlement (\d+):", prompt):
            sid = int(m.group(1))
            if sid in self.fixed:
                out.append({"settlement_id": sid, "name": self.fixed[sid]})
            else:
                self.n += 1
                out.append({
                    "settlement_id": sid,
                    "name": f"tor{_alpha(self.n)}ek",
                })
        return Completion(data={"exonyms": out})


class GuardedExonymProvider(FakeProvider):
    """proves exonyms use the one-name retry guard, not the batch parser."""

    def __init__(self) -> None:
        super().__init__()
        self.names = ["Borunek", "Torunek"]

    def complete(self, system, prompt, schema, max_tokens):
        if "exonyms" in schema.get("properties", {}):
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            return Completion(data={"exonyms": []})
        if list(schema.get("properties", {})) == ["name"]:
            self.calls.append({"system": system, "prompt": prompt, "schema": schema})
            return Completion(data={"name": self.names.pop(0)})
        return super().complete(system, prompt, schema, max_tokens)


class FestivalProvider(FakeProvider):
    def __init__(self) -> None:
        super().__init__()
        self.names = 0
        self.rites = 0

    def complete(self, system, prompt, schema, max_tokens):
        keys = list(schema.get("properties", {}))
        self.calls.append({"system": system, "prompt": prompt, "schema": schema})
        if keys == ["name"]:
            self.names += 1
            return Completion(data={"name": f"Khlatha {_alpha(self.names)}"})
        if keys == ["rite"]:
            self.rites += 1
            phase = (self.rites - 1) % 3
            if phase == 0:
                return Completion(data={"rite": "Khlatha"})
            if phase == 1:
                return Completion(data={
                    "rite": "Families call *khl*. People answer with stones."
                })
            valid_rites = [
                "Families carry carved tokens in a slow circle. "
                "People exchange them beside a communal fire.",
                "People pass plain bowls from hand to hand. "
                "Families pour water between them and wipe each rim with cloth.",
                "Families press marks into wet clay with their thumbs. "
                "People break the dried pieces and wrap the fragments in cord.",
            ]
            return Completion(data={"rite": valid_rites[self.rites // 3 - 1]})
        return super().complete(system, prompt, schema, max_tokens)


def test_a_festival_rite_rejects_unsupplied_names_numbers_and_chants():
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults(
        "Families call on Shath Granu with *kl-pram*. They raise 12 stones.",
        "Vekatha Turning Vekatha",
    )

    assert any("unsupplied name" in fault for fault in faults)
    assert any("markdown or chant" in fault for fault in faults)
    assert any("number" in fault for fault in faults)


def test_a_festival_rite_rejects_invented_settings_and_social_roles():
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults(
        "People gather by the riverbed at sunset. Women and children carry stones.",
        "Vekatha Turning Vekatha",
    )

    assert any("unsupplied setting" in fault for fault in faults)
    assert any("unsupplied participant category" in fault for fault in faults)


def test_a_festival_rite_rejects_an_invented_water_source():
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults(
        "People draw water from the pool. Families wet lengths of cord.",
        "Prathiluthu-shra",
    )

    assert any("unsupplied setting" in fault for fault in faults)


def test_a_festival_rite_rejects_a_near_duplicate_in_the_same_line():
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults(
        "People carry stones across open ground and place them in piles. "
        "Families weave cord through branches held overhead.",
        "Vekatha Turning Vekatha",
        [
            "People carry stones across the open ground and place them beside piles. "
            "Families weave lengths of cord through branches held overhead."
        ],
    )

    assert any("too similar" in fault for fault in faults)


def test_a_festival_rite_rejects_coined_terms_and_unsupported_objects(monkeypatch):
    monkeypatch.setattr("mores.flavor._dictionary", {
        "people", "carry", "stone", "family", "strike", "metal", "bell", "turn", "mirror",
    })
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults(
        "People carry prathila stones. Families strike metal bells and turn mirrors.",
        "Prathiluthu-pra Klithra",
    )

    assert "invented prose word: prathila" in faults
    assert any("unsupported object" in fault for fault in faults)


def exonym_world(conn):
    """three named lines in reach of each other, one unnamed and war-linked."""
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0, x=0.0, y=0.0)
    put_settlement(conn, run_id, 1, parent=0, x=1.0, y=0.0)
    put_settlement(conn, run_id, 2, x=5.0, y=0.0)
    put_settlement(conn, run_id, 3, x=50.0, y=50.0)
    put_event(conn, run_id, 120, "settlement_conquered", 3, 1, {})
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:1", "Vekathi", settlement=1)
    put_text(conn, run_id, "settlement_name", "settlement:2", "Klavuna", settlement=2)
    voices = {0: fake_voice(0, 0), 1: fake_voice(1, 0, parent=0),
              2: fake_voice(2, 2), 3: fake_voice(3, 3)}
    return run_id, voices


def test_exonyms_cover_each_lines_reach_and_only_named_targets(conn):
    run_id, voices = exonym_world(conn)
    namer = ExonymProvider()
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), namer)
    written = pass_.generate_exonyms(run_id, voices)

    texts = FlavorStore(conn).existing_texts(run_id, "exonym")
    # line 0 reaches 2 (distance) and 3 (war, unnamed so skipped); line 2
    # reaches 0 and 1; line 3 reaches 1 by the war that introduced them
    assert set(texts) == {"exonym:0:2", "exonym:2:0", "exonym:2:1", "exonym:3:1"}
    assert written == 4

    line0 = next(c for c in namer.calls if "- settlement 2:" in c["prompt"])
    assert '"Klavuna"' in line0["prompt"], "the target's endonym must be quoted"
    assert "a neighbour within reach" in line0["prompt"]
    line3 = next(c for c in namer.calls if "- settlement 1:" in c["prompt"]
                 and "conquered your people" in c["prompt"])
    assert "year 120" in line3["prompt"], "the war relation must be dated"

    with conn.cursor() as cur:
        cur.execute(
            "select settlement_id, detail from flavor_text where run_id = %s "
            "and subject = 'exonym:2:0'", (run_id,),
        )
        home, detail = cur.fetchone()
    assert home == 2, "an exonym belongs to the observer line"
    assert detail == {"target": 0, "target_name": "Vekatha"}

    # a covered run makes zero requests
    again = ExonymProvider()
    assert FlavorPass(
        tiny_config(5, 6, 7), FlavorStore(conn), again
    ).generate_exonyms(run_id, voices) == 0
    assert again.calls == []


def test_an_exonym_retries_through_the_shared_voice_guard(conn):
    run_id, voices = exonym_world(conn)
    provider = GuardedExonymProvider()
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), provider)

    written = pass_.generate_exonyms(run_id, voices, lineage=0)

    assert written == 1
    assert FlavorStore(conn).existing_texts(run_id, "exonym") == {
        "exonym:0:2": "Torunek"
    }
    assert len(provider.calls) == 2
    assert "forbidden sound(s) b" in provider.calls[1]["prompt"].lower()


def test_an_exonym_may_land_on_the_targets_endonym_but_nothing_else(conn):
    """a garble resembling the original is correct; any other collision rejects."""
    run_id, voices = exonym_world(conn)
    # observer line 2: names target 0 with 0's own endonym (exempt), and
    # target 1 with settlement 2's OWN endonym (an ordinary collision)
    namer = ExonymProvider(fixed={0: "Vekatha", 1: "Klavuna"})
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), namer)
    written = pass_.generate_exonyms(run_id, voices, lineage=2)

    texts = FlavorStore(conn).existing_texts(run_id, "exonym")
    assert texts.get("exonym:2:0") == "Vekatha"
    assert "exonym:2:1" not in texts
    assert written == 1
    assert pass_.stats["collided"] == 2
    assert len([call for call in namer.calls if "settlement 1:" in call["prompt"]]) == 2


# ---------------------------------------------------------- imposed names


def test_imposed_names_cover_each_interval_and_may_harden_the_exonym(conn):
    run_id, voices = exonym_world(conn)
    # settlement 2: held by 3 for years 50-100, then taken by 1 (line 0) in
    # 200 and never freed; settlement 3 is under line 0 from the year-120 war
    put_event(conn, run_id, 100, "settlement_freed", 2, 3,
              {"years_held": 50, "held_by": 3})
    put_event(conn, run_id, 200, "settlement_conquered", 2, 1, {})
    put_text(conn, run_id, "exonym", "exonym:0:2", "Velkuna",
             detail={"target": 2, "target_name": "Klavuna"}, settlement=0)

    namer = PlaceNamingProvider(fixed=["Tharuk", "Velkuna"])
    pass_ = FlavorPass(tiny_config(5, 6, 7), FlavorStore(conn), namer)
    written = pass_.generate_imposed_names(run_id, voices)

    texts = FlavorStore(conn).existing_texts(run_id, "imposed_name")
    assert set(texts) == {"imposed:2:50", "imposed:2:200", "imposed:3:120"}, (
        "every interval gets a name, re-conquests kept distinct by from_year"
    )
    assert written == 3
    # line 0 already had an exonym for 2; the imposed name may BE that name
    assert texts["imposed:2:200"] == "Velkuna"
    call = next(c for c in namer.calls if "Velkuna" in c["prompt"])
    assert "official form" in call["prompt"], (
        "the exonym must be offered as the raw material of the imposed name"
    )

    with conn.cursor() as cur:
        cur.execute(
            "select settlement_id, detail from flavor_text where run_id = %s "
            "and subject = 'imposed:2:200'", (run_id,),
        )
        home, detail = cur.fetchone()
    assert home == 1, "an imposed name belongs to the conqueror settlement"
    assert detail == {"settlement": 2, "conqueror": 1, "conqueror_line": 0,
                      "from_year": 200, "to_year": 500, "open": True}

    # a covered run makes zero requests
    again = PlaceNamingProvider()
    assert FlavorPass(
        tiny_config(5, 6, 7), FlavorStore(conn), again
    ).generate_imposed_names(run_id, voices) == 0
    assert again.calls == []


def test_festivals_select_one_strong_event_per_type_and_cache_the_rite(conn):
    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_settlement(conn, run_id, 1, parent=0)
    put_settlement(conn, run_id, 9)
    founded = put_event(conn, run_id, 100, "settlement_founded", 1, 0,
                        {"party": 20})
    weak_war = put_event(conn, run_id, 140, "settlement_conquered", 9, 1,
                         {"killed": 2})
    strong_war = put_event(conn, run_id, 160, "settlement_conquered", 9, 1,
                           {"killed": 8})
    custom = put_event(conn, run_id, 180, "trait_majority_gained", 1, None,
                       {"holders": 30, "population": 40})
    with conn.cursor() as cur:
        cur.execute("update narrative_event set magnitude=.1 where id=%s", (weak_war,))
        cur.execute("update narrative_event set magnitude=.9 where id=%s", (strong_war,))
        cur.execute(
            "update narrative_event set dimension='dim0', to_value='v0_0', "
            "magnitude=.75 where id=%s", (custom,),
        )
    conn.commit()

    provider = FestivalProvider()
    store = FlavorStore(conn)
    pass_ = FlavorPass(tiny_config(5, 6, 7), store, provider)
    written = pass_.generate_festivals(
        run_id, {0: fake_voice(0, 0), 1: fake_voice(1, 0, parent=0)}
    )

    assert written == 3
    rows = dict(conn.execute(
        "select subject, detail from flavor_text where run_id=%s and kind='festival'",
        (run_id,),
    ).fetchall())
    assert set(rows) == {
        f"festival:0:{founded}", f"festival:0:{strong_war}",
        f"festival:0:{custom}",
    }
    assert all(detail["rite"].count(".") == 2 for detail in rows.values())
    assert all(detail["lineage"] == 0 for detail in rows.values())
    assert all(detail["event_id"] in {founded, strong_war, custom}
               for detail in rows.values())
    rite_calls = [
        call for call in provider.calls
        if list(call["schema"].get("properties", {})) == ["rite"]
    ]
    assert rite_calls
    assert all("festival rite" in call["system"].lower() for call in rite_calls)
    assert all("syllable" not in call["system"].lower() for call in rite_calls)
    assert conn.execute(
        "select count(*) from narrative_event where run_id=%s", (run_id,)
    ).fetchone()[0] == 4

    again = FestivalProvider()
    assert FlavorPass(tiny_config(5, 6, 7), store, again).generate_festivals(
        run_id, {0: fake_voice(0, 0), 1: fake_voice(1, 0, parent=0)}
    ) == 0
    assert again.calls == []


# ------------------------------------------------- the cli's naming surface


def test_forget_kinds_cascades_from_endonyms_to_their_quoters(conn):
    """an exonym is a garble of a specific endonym; forgetting the endonym
    leaves the garble quoting a name that no longer exists."""
    run_id = bare_run(conn)
    for sid in (0, 2, 5):
        put_settlement(conn, run_id, sid)
    put_text(conn, run_id, "line_name", "line:0", "Velkani", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:2", "Klavuna", settlement=2)
    put_text(conn, run_id, "settlement_name", "settlement:5", "Tharuna", settlement=5)
    put_text(conn, run_id, "exonym", "exonym:0:2", "Velkuna",
             detail={"target": 2, "target_name": "Klavuna"}, settlement=0)
    put_text(conn, run_id, "exonym", "exonym:0:5", "Velkatha",
             detail={"target": 5, "target_name": "Tharuna"}, settlement=0)
    put_text(conn, run_id, "imposed_name", "imposed:2:200", "Velk Tharu",
             detail={"settlement": 2, "conqueror": 0, "conqueror_line": 0,
                     "from_year": 200, "to_year": 500}, settlement=0)

    store = FlavorStore(conn)
    counts = store.forget_kinds(run_id, ["settlement_name"], {2})

    assert counts["settlement_name"] == 1
    assert counts["exonym (cascade)"] == 1
    assert counts["imposed_name (cascade)"] == 1
    texts = store.existing_texts(run_id, "settlement_name")
    assert set(texts) == {"settlement:5"}, "the out-of-scope endonym survives"
    assert set(store.existing_texts(run_id, "exonym")) == {"exonym:0:5"}
    assert store.existing_texts(run_id, "imposed_name") == {}
    assert store.existing_texts(run_id, "line_name"), "line names are untouched"


def test_cli_flavor_forget_kinds_reports_the_cascade(conn, capsys):
    from mores.cli import main

    run_id = bare_run(conn)
    put_settlement(conn, run_id, 2)
    put_text(conn, run_id, "settlement_name", "settlement:2", "Klavuna", settlement=2)
    put_text(conn, run_id, "exonym", "exonym:0:2", "Velkuna",
             detail={"target": 2, "target_name": "Klavuna"}, settlement=0)

    rc = main(["flavor", "forget", "--kinds", "settlement_name",
               "--run-id", str(run_id), "--dsn", DSN])
    out = capsys.readouterr().out
    assert rc == 0
    assert "settlement name" in out and "exonym" in out
    assert FlavorStore(conn).existing_texts(run_id, "exonym") == {}


def test_cli_flavor_forget_rejects_an_unknown_kind(conn, capsys):
    from mores.cli import main

    run_id = bare_run(conn)
    rc = main(["flavor", "forget", "--kinds", "voice",
               "--run-id", str(run_id), "--dsn", DSN])
    assert rc == 2
    assert "unknown kind" in capsys.readouterr().err


def test_cli_flavor_names_reports_pending_and_stops_without_consent(conn, capsys):
    from mores.cli import main

    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    rc = main(["flavor", "names", "--run-id", str(run_id), "--dsn", DSN])
    out = capsys.readouterr().out
    assert rc == 0
    for stage in ("line names", "settlement names", "renames",
                  "exonym pairs", "imposed names", "festivals"):
        assert stage in out, f"the plan must count {stage}"
    assert "nothing generated" in out
    assert FlavorStore(conn).existing_texts(run_id, "settlement_name") == {}


def test_cli_flavor_names_plans_no_work_when_covered(conn, capsys):
    from mores.cli import main

    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "line_name", "line:0", "Velkani", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    rc = main(["flavor", "names", "--run-id", str(run_id), "--dsn", DSN, "--yes"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "nothing to generate" in out


def test_cli_flavor_status_counts_the_name_kinds(conn, capsys):
    from mores.cli import main

    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "line_name", "line:0", "Velkani", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:0@300", "Vekathi", settlement=0)
    rc = main(["flavor", "status", "--run-id", str(run_id), "--dsn", DSN])
    out = capsys.readouterr().out
    assert rc == 0
    assert "line names" in out and "settlement names" in out
    assert "exonyms" in out and "imposed names" in out


def test_chronicle_markdown_bolds_place_and_line_names(conn):
    from mores.cli import _chronicle_markdown

    run_id = bare_run(conn)
    put_settlement(conn, run_id, 0)
    put_text(conn, run_id, "line_name", "line:0", "Velkani", settlement=0)
    put_text(conn, run_id, "settlement_name", "settlement:0", "Vekatha", settlement=0)
    put_text(conn, run_id, "exonym", "exonym:2:0", "Velkra",
             detail={"target": 0, "target_name": "Vekatha"}, settlement=2)
    put_text(conn, run_id, "imposed_name", "imposed:0:200", "Vek Tharu",
             detail={"settlement": 0}, settlement=2)

    rows = [(604, "In 604 Vekatha of the Velkani heard Velkra and Vek Tharu spoken.")]
    out = _chronicle_markdown(conn, run_id, ["year", "narration"], rows)
    for name in ("**Vekatha**", "**Velkani**", "**Velkra**", "**Vek Tharu**"):
        assert name in out, out


def test_chronicle_markdown_bolds_names_including_apostrophes(conn):
    """the world's names carry a glottal stop, written straight in one sentence
    and curly in another; both forms must bold either form.

    the first attempt chained two .replace() calls over the escaped name, and the
    second corrupted the first's output — S'tami and F'runa'kri went unbolded
    while every plain name worked, which is exactly the shape of bug that
    survives an eyeball check.
    """
    from mores.cli import _chronicle_markdown

    cfg, run_id = logged_run(conn, years=120)
    with conn.cursor() as cur:
        cur.execute(
            "insert into flavor_text (run_id, kind, subject, text, detail, model, "
            "prompt_sha) values (%s,'figure_name','figure:1',%s,'{}','fake','')",
            (run_id, "F'runa’kri"),
        )
        cur.execute(
            "update trait_variant set label = %s where run_id = %s "
            "and variant_id = (select min(variant_id) from trait_variant where run_id = %s)",
            ("S'tami", run_id, run_id),
        )
    conn.commit()

    columns = ["year", "narration"]
    rows = [
        (604, "In 604 settlement 8 took S'tami under F'runa’kri."),
        (605, "In 605 the same rite, S'tami, reached settlement 9 under F'runa'kri."),
    ]
    out = _chronicle_markdown(conn, run_id, columns, rows)

    assert "## Year 604" in out and "## Year 605" in out
    assert out.count("**S'tami**") == 2, out
    # the figure is bolded whichever apostrophe the sentence happened to use
    assert "**F'runa’kri**" in out and "**F'runa'kri**" in out, out
    assert "[t]" not in out


class OversizedProvider(FakeProvider):
    """labels every variant with an agglutinated monster."""

    def complete(self, system, prompt, schema, max_tokens):
        if "labels" not in schema.get("properties", {}):
            return super().complete(system, prompt, schema, max_tokens)
        labels = []
        for line in prompt.splitlines():
            if line.startswith("- variant "):
                vid = int(line.split()[2].rstrip(":"))
                labels.append({
                    "variant_id": vid,
                    "label": (f"Praluvi-{self.dimension_code(prompt)}"
                              + "-thra" * 25 + f"-{vid}"),
                    "note": "changed",
                })
        return Completion(data={"labels": labels})


def test_an_oversized_label_never_reaches_the_cache(conn):
    """run 6 cached 256 labels past MAX_NAME_LENGTH (worst: 143 characters)
    — every naming kind ran the length gauntlet except variant labels,
    which saved straight to the store. an oversized label is a recorded
    failure that stays pending, never a cached monster."""
    from mores.flavor import MAX_NAME_LENGTH

    cfg, run_id = logged_run(conn)
    store = FlavorStore(conn)
    pass_ = FlavorPass(cfg, store, OversizedProvider())
    voices = pass_.generate_voices(run_id)
    pass_.generate_labels(run_id, voices, None)

    stored = list(store.existing_texts(run_id, "variant_label").values())
    assert all(len(text) <= MAX_NAME_LENGTH for text in stored), (
        "an oversized label reached the cache"
    )
    assert pass_.stats["oversized"] > 0
    assert pass_.failed and any("cap" in f["why"] for f in pass_.failed), (
        "oversized labels must be recorded failures, not silent drops"
    )


def test_dictionary_loader_uses_first_existing_file_and_caches_words(monkeypatch, tmp_path):
    from mores import flavor

    missing = tmp_path / 'missing-words'
    vocabulary = tmp_path / 'words'
    vocabulary.write_text("cat\n tree \nSTONE\ncan't\nabc2\nsura\n")
    monkeypatch.setattr(flavor, '_DICTIONARY_PATHS', (str(missing), str(vocabulary)))
    monkeypatch.setattr(flavor, '_dictionary', None)
    assert flavor.english_words() == {'tree', 'stone', 'sura'}
    vocabulary.write_text('replacement\n')
    assert flavor.english_words() == {'tree', 'stone', 'sura'}


def test_missing_dictionary_preserves_curated_checks_without_lexical_validation(monkeypatch, tmp_path):
    from mores import flavor

    monkeypatch.setattr(flavor, '_DICTIONARY_PATHS', (str(tmp_path / 'missing-words'),))
    monkeypatch.setattr(flavor, '_dictionary', None)
    assert flavor.english_words() == set()
    assert flavor.leaked_words('Tevaron Rise', set()) == ['rise']
    assert flavor.leaked_words('Tevaron custom', {'custom'}) == ['custom']
    assert flavor.leaked_words('Tevaron lexeme', set()) == []
    pass_ = FlavorPass(tiny_config(5, 6, 7), store=None, provider=FakeProvider())
    faults = pass_._festival_rite_faults('People carry prathila stones and metal bells.', '')
    assert any('unsupported object' in fault for fault in faults)
    assert not any('invented prose word' in fault for fault in faults)
    faults = pass_._myth_faults('They remember prathila and call it “others”.', 'They remember the founding.')
    assert any('invented quoted label' in fault for fault in faults)
    assert not any('invented prose word' in fault for fault in faults)
