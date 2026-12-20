"""model-free, filesystem-safe export of deliberately kept worlds."""

from __future__ import annotations

import hashlib
import errno
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest


class RunConnection:
    """the complete run-row boundary needed before an export may write."""

    def __init__(self, *, keep: bool):
        self.keep = keep
        self._row = None

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, params=None):
        if "select keep from run" in " ".join(sql.split()).lower():
            self._row = (self.keep,)
            return self
        raise AssertionError(f"unexpected sql before keep refusal: {sql}")

    def fetchone(self):
        return self._row


class EmptyWorldConnection(RunConnection):
    """a kept, fully described run with no settlements or generated prose."""

    def __init__(self):
        super().__init__(keep=True)
        self._rows = []

    def execute(self, sql, params=None):
        statement = " ".join(sql.split()).lower()
        if "select keep from run" in statement:
            self._rows = [(True,)]
        elif "select parent_run_id from public.run" in statement:
            self._rows = [(None,)]
        elif "select parent_run_id,start_year,last_year from public.run" in statement:
            self._rows = [(None, 0, 500)]
        elif "select label, seed, trait_fingerprint, config from run" in statement:
            self._rows = [("kept-world", 42, "abc123", {"run.seed": 42})]
        elif "select last_year, parent_run_id, start_year from run" in statement:
            self._rows = [(500, None, 0)]
        elif "select last_year from run" in statement:
            self._rows = [(500,)]
        elif "select seed from run" in statement:
            self._rows = [(42,)]
        else:
            self._rows = []
        self._row = self._rows[0] if self._rows else None
        return self

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class OneSettlementConnection(EmptyWorldConnection):
    """one named place and one remembered telling, all synthetic."""

    description = [SimpleNamespace(name="unused")]

    def execute(self, sql, params=None):
        statement = " ".join(sql.split()).lower()
        if "select id, parent_id, founded, extinct, x, y from settlement" in statement:
            self._rows = [(0, None, 0, None, 10.0, 10.0)]
        elif "select id,founded from settlement" in statement:
            self._rows = [(0, 0)]
        elif "select subject,text from flavor_text" in statement and "kind in ('settlement_name','figure_name')" in statement:
            self._rows = [('settlement:0', 'Aruka')]
        elif "select kind, subject, text, detail from flavor_text" in statement:
            self._rows = [
                ("settlement_name", "settlement:0", "Aruka", {"lineage": 0})
            ]
        elif "select id from settlement where run_id" in statement:
            self._rows = [(0,)]
        elif "kind='settlement_name' and settlement_id is not null" in statement:
            self._rows = [(0, "Aruka")]
        elif "where run_id=%s and kind='myth'" in statement:
            self._rows = [
                (
                    0,
                    "Aruka remembers the river turning aside.",
                    {"event_year": 80, "tier": "drifted", "true_event_id": 3},
                )
            ]
        else:
            return super().execute(sql, params)
        self._row = self._rows[0] if self._rows else None
        return self


class FailingRenderConnection(OneSettlementConnection):
    def execute(self, sql, params=None):
        statement = " ".join(sql.split()).lower()
        if "select id, parent_id, founded, extinct, x, y from settlement" in statement:
            raise RuntimeError("synthetic renderer failure")
        return super().execute(sql, params)


class CustomDimensionConnection(OneSettlementConnection):
    """A named recorded custom, including its actual majority event."""

    def __init__(self, dimension, *, majority=True):
        super().__init__()
        self.dimension = dimension
        self.majority = majority

    def execute(self, sql, params=None):
        statement = " ".join(sql.split()).lower()
        if "select dimension, variant_id, label, parent_id, born_year, born_in" in statement:
            self._rows = [(self.dimension, 0, "river", None, 0, 0, 10, True, {})]
        elif "select dimension, variant_id, label from trait_variant" in statement:
            self._rows = [(self.dimension, 0, "river")]
        elif "from narrative_event e" in statement and "e.participants @>" in statement:
            self._rows = [(1, 0, "trait_majority_gained", 0, None,
                           self.dimension, None, "river", "drift", 1., {}, {})] if self.majority else []
        else:
            return super().execute(sql, params)
        self._row = self._rows[0] if self._rows else None
        return self


class RecordingProviders:
    def __init__(self):
        self.built = []

    def build(self, cfg):
        self.built.append(cfg)
        return object()


def _provider_args(**overrides):
    values = {"provider": None, "model": None, "endpoint": None}
    values.update(overrides)
    return SimpleNamespace(**values)


def test_kept_run_refuses_anthropic_before_provider_construction():
    from dataclasses import replace

    from mores import config as config_mod
    from mores.cli import FlavorPolicyError, _guarded_flavor_provider

    cfg = config_mod.load("config/mores.toml")
    cfg = replace(cfg, flavor=replace(cfg.flavor, provider="anthropic"))
    providers = RecordingProviders()

    with pytest.raises(FlavorPolicyError, match="kept run.*local"):
        _guarded_flavor_provider(
            RunConnection(keep=True), 17, cfg, _provider_args(), providers
        )

    assert providers.built == []


@pytest.mark.parametrize(
    "override",
    [
        {"provider": "local"},
        {"model": "different-local-model"},
        {"endpoint": "http://localhost:1234/v1"},
    ],
)
def test_kept_run_refuses_runtime_provider_overrides_before_build(override):
    from mores import config as config_mod
    from mores.cli import FlavorPolicyError, _guarded_flavor_provider

    providers = RecordingProviders()
    with pytest.raises(FlavorPolicyError, match="scratch runs only"):
        _guarded_flavor_provider(
            RunConnection(keep=True),
            17,
            config_mod.load("config/mores.toml"),
            _provider_args(**override),
            providers,
        )

    assert providers.built == []


def test_scratch_run_refuses_cloud_provider_before_construction():
    from dataclasses import replace

    from mores import config as config_mod
    from mores.cli import FlavorPolicyError, _guarded_flavor_provider

    cfg = config_mod.load("config/mores.toml")
    cfg = replace(cfg, flavor=replace(cfg.flavor, provider="anthropic"))
    providers = RecordingProviders()

    with pytest.raises(FlavorPolicyError, match="scratch run.*local"):
        _guarded_flavor_provider(
            RunConnection(keep=False), 17, cfg,
            _provider_args(provider="anthropic"), providers,
        )
    assert providers.built == []


def test_vault_export_refuses_a_scratch_run_before_writing(tmp_path):
    """removing the retention gate would put disposable worlds in the vault."""
    from mores import render

    export = getattr(render, "export_vault", None)
    assert export is not None, "the vault exporter is missing"

    with pytest.raises(ValueError, match="kept"):
        export(RunConnection(keep=False), 17, "river-people", tmp_path)

    assert list(Path(tmp_path).iterdir()) == []


@pytest.mark.parametrize(
    "world_slug",
    ["../escape", "Uppercase", "two_words", "two words", ".hidden", "trailing-"],
)
def test_vault_export_refuses_unsafe_world_slugs(tmp_path, world_slug):
    """loosening slug validation could escape or ambiguously name a world."""
    from mores.render import export_vault

    with pytest.raises(ValueError, match="lowercase world slug"):
        export_vault(RunConnection(keep=True), 17, world_slug, tmp_path)

    assert list(Path(tmp_path).iterdir()) == []


def test_vault_export_refuses_a_symlinked_worlds_directory(tmp_path):
    """following a vault symlink could write outside the approved subtree."""
    from mores.render import export_vault

    vault = tmp_path / "vault"
    outside = tmp_path / "outside"
    vault.mkdir()
    outside.mkdir()
    (vault / "worlds").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        export_vault(RunConnection(keep=True), 17, "river-people", vault)

    assert list(outside.iterdir()) == []


def test_vault_export_refuses_worlds_replaced_after_preflight(
    monkeypatch, tmp_path
):
    """an ancestor swap after validation must not redirect staged output."""
    from mores import render

    vault = tmp_path / "vault"
    worlds = vault / "worlds"
    displaced = vault / "worlds-original"
    outside = tmp_path / "outside"
    worlds.mkdir(parents=True)
    outside.mkdir()

    def substitute_ancestor():
        worlds.rename(displaced)
        worlds.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(render, "_after_vault_preflight", substitute_ancestor)

    with pytest.raises(ValueError, match="symlink|changed"):
        render.export_vault(
            EmptyWorldConnection(), 17, "river-people", vault
        )

    assert list(outside.iterdir()) == []
    assert not (displaced / "river-people/generated/17").exists()


def test_vault_export_refuses_ancestor_substitution_after_target_is_pinned(
    monkeypatch, tmp_path
):
    """fd-relative publication must fail closed if a pinned ancestor is replaced."""
    from mores import render

    vault = tmp_path / "vault"
    worlds = vault / "worlds"
    displaced = vault / "worlds-original"
    outside = tmp_path / "outside"
    worlds.mkdir(parents=True)
    outside.mkdir()

    def substitute_ancestor():
        worlds.rename(displaced)
        worlds.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(render, "_before_publish_rename", substitute_ancestor)

    with pytest.raises(ValueError, match="changed"):
        render.export_vault(
            EmptyWorldConnection(), 17, "river-people", vault
        )

    assert list(outside.iterdir()) == []
    assert not (displaced / "river-people/generated/17").exists()


def test_first_publish_rolls_back_and_preserves_after_post_rename_substitution(
    monkeypatch, tmp_path
):
    """a first publish exposed under a detached ancestor is preserved, not deleted."""
    from mores import render

    vault = tmp_path / "vault"
    worlds = vault / "worlds"
    displaced = vault / "worlds-original"
    outside = tmp_path / "outside"
    stage_parent = tmp_path / "private-stage"
    worlds.mkdir(parents=True)
    outside.mkdir()
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)

    def substitute_after_rename():
        worlds.rename(displaced)
        worlds.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(
        render, "_after_first_publish_rename", substitute_after_rename
    )
    target = vault / "worlds/river-people/generated/17"
    try:
        with pytest.raises(ValueError, match="preserved") as failure:
            render.export_vault(
                EmptyWorldConnection(), 17, "river-people", vault
            )

        assert list(outside.iterdir()) == []
        assert not (displaced / "river-people/generated/17").exists()
        recovery_parent = displaced / "river-people/generated"
        recovery = list(recovery_parent.glob(".mores-recovery-*"))
        assert len(recovery) == 1
        assert (recovery[0] / "index.md").is_file()
        assert str(recovery[0]) in str(failure.value)
    finally:
        recovery_parent = displaced / "river-people/generated"
        for path in recovery_parent.glob(".mores-recovery-*"):
            shutil.rmtree(path)


def test_vault_export_refuses_run_root_substitution_after_target_is_pinned(
    monkeypatch, tmp_path
):
    """the final rename must not swap a planted symlink into generated output."""
    from mores import render

    vault = tmp_path / "vault"
    vault.mkdir()
    target = render.export_vault(
        EmptyWorldConnection(), 17, "river-people", vault
    )
    displaced = target.with_name("17-original")
    outside = tmp_path / "outside"
    outside.mkdir()

    def substitute_root():
        target.rename(displaced)
        target.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(render, "_before_publish_rename", substitute_root)

    with pytest.raises(ValueError, match="changed"):
        render.export_vault(
            EmptyWorldConnection(), 17, "river-people", vault
        )

    assert list(outside.iterdir()) == []
    assert (displaced / "index.md").is_file()


def test_rerender_reverses_a_root_substitution_inside_the_swap(
    monkeypatch, tmp_path
):
    """a last-moment impostor root must not leave new output visible on failure."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )
    displaced = tmp_path / "published-original"
    native_rename = render._renameatx
    substituted = False

    def substitute_inside_swap(
        source_fd, source_name, destination_fd, destination_name, flags
    ):
        nonlocal substituted
        if flags & render._RENAME_SWAP and not substituted:
            substituted = True
            target.root.rename(displaced)
            target.root.mkdir()
            (target.root / "impostor.txt").write_text("attacker tree\n")
        native_rename(
            source_fd, source_name, destination_fd, destination_name, flags
        )

    monkeypatch.setattr(render, "_renameatx", substitute_inside_swap)
    try:
        with pytest.raises(ValueError, match="target changed") as failure:
            render._publish_render(
                EmptyWorldConnection(),
                target,
                lambda stage: (stage / "version.txt").write_text("new\n"),
            )

        assert (target.root / "impostor.txt").read_text() == "attacker tree\n"
        assert not (target.root / "version.txt").exists()
        assert (displaced / "version.txt").read_text() == "old\n"
        recovery = render._recovery_residue(target.root)
        assert len(recovery) == 1
        assert (recovery[0] / "version.txt").read_text() == "new\n"
        assert str(recovery[0]) in str(failure.value)
        assert str(displaced) in str(failure.value)
    finally:
        for path in render._recovery_residue(target.root):
            shutil.rmtree(path)


def test_rerender_reverses_a_source_substitution_inside_previous_move(
    monkeypatch, tmp_path
):
    """the embedded prior must be the pinned old tree, never a planted directory."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )
    native_rename = render._renameatx
    displaced_prior = None

    def substitute_previous_source(
        source_fd, source_name, destination_fd, destination_name, flags
    ):
        nonlocal displaced_prior
        if destination_name == ".previous" and displaced_prior is None:
            source_parent = render._descriptor_path(source_fd, stage_parent)
            source = source_parent / source_name
            displaced_prior = source.with_name(f"{source.name}-prior")
            source.rename(displaced_prior)
            source.mkdir()
            (source / "impostor.txt").write_text("attacker tree\n")
        native_rename(
            source_fd, source_name, destination_fd, destination_name, flags
        )

    monkeypatch.setattr(render, "_renameatx", substitute_previous_source)
    try:
        with pytest.raises(ValueError, match="prior changed") as failure:
            render._publish_render(
                EmptyWorldConnection(),
                target,
                lambda stage: (stage / "version.txt").write_text("new\n"),
            )

        assert (target.root / "impostor.txt").read_text() == "attacker tree\n"
        assert not (target.root / "version.txt").exists()
        assert displaced_prior is not None
        assert (displaced_prior / "version.txt").read_text() == "old\n"
        recovery = render._recovery_residue(target.root)
        new_recovery = [
            path for path in recovery
            if (path / "version.txt").is_file()
            if (path / "version.txt").read_text() == "new\n"
        ]
        assert len(new_recovery) == 1
        assert str(new_recovery[0]) in str(failure.value)
        assert str(displaced_prior) in str(failure.value)
    finally:
        for path in render._recovery_residue(target.root):
            shutil.rmtree(path)


def test_vault_export_refuses_a_non_directory_in_the_owned_path(tmp_path):
    """a malformed world path must become a controlled refusal, not an escaped write."""
    from mores.render import export_vault

    (tmp_path / "worlds").write_text("not a directory\n")

    with pytest.raises(ValueError, match="not a directory"):
        export_vault(RunConnection(keep=True), 17, "river-people", tmp_path)

    assert (tmp_path / "worlds").read_text() == "not a directory\n"


def test_vault_export_writes_provenance_frontmatter_and_hashed_manifest(tmp_path):
    """dropping metadata or hashes would make generated notes ownerless or unverifiable."""
    from mores.render import export_vault

    target = export_vault(EmptyWorldConnection(), 17, "river-people", tmp_path)

    assert target == tmp_path / "worlds/river-people/generated/17"
    index = (target / "index.md").read_text()
    assert index.startswith(
        "---\n"
        "domain: worldbuilding\n"
        "kind: world-index\n"
        "owner: generator\n"
        "access: private\n"
        "world: river-people\n"
        "run: 17\n"
        "generated: true\n"
        "---\n"
    )

    manifest = json.loads((target / "manifest.json").read_text())
    assert manifest["generator"] == "mores"
    assert manifest["run"] == {
        "id": 17,
        "label": "kept-world",
        "seed": 42,
        "trait_fingerprint": "abc123",
        "config_sha256": hashlib.sha256(b'{"run.seed":42}').hexdigest(),
    }
    assert manifest["world"] == "river-people"
    assert manifest["rendered_at"].endswith("Z")
    assert manifest["previous"] is None
    assert manifest["index_exclude"] == [".previous/**"]
    assert manifest["files"]["index.md"] == hashlib.sha256(index.encode()).hexdigest()
    assert manifest["files"][".mores-generated"]


def test_vault_export_owns_every_note_and_qualifies_cross_run_links(tmp_path):
    """unqualified links collide when two kept runs reuse settlement filenames."""
    from mores.render import export_vault

    target = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    settlement = (target / "settlement-0.md").read_text()
    remembered = (target / "remembered/settlement-0.md").read_text()
    index = (target / "index.md").read_text()

    expected_owner = (
        "domain: worldbuilding\n"
        "kind: settlement\n"
        "owner: generator\n"
        "access: private\n"
        "world: river-people\n"
        "run: 17\n"
        "generated: true"
    )
    assert expected_owner in settlement
    assert "kind: remembered-history" in remembered
    qualified = "worlds/river-people/generated/17/settlement-0"
    assert f"[[{qualified}|Aruka]]" in index
    assert f"[[{qualified}|Aruka]]" in remembered


def test_standalone_remembered_render_keeps_its_relative_canonical_link(tmp_path):
    """without a vault prefix, remembered notes still point one directory up."""
    from mores.render import render_remembered

    out = tmp_path / "remembered"
    render_remembered(OneSettlementConnection(), 17, out)

    page = (out / "settlement-0.md").read_text()
    assert "[[../settlement-0|Aruka]]" in page


def test_vault_export_rerenders_a_verified_run_without_touching_canon(tmp_path):
    """requiring a matching manifest permits regeneration but protects authored lore."""
    from mores.render import export_vault

    canon = tmp_path / "worlds/river-people/canon/lore.md"
    canon.parent.mkdir(parents=True)
    canon.write_text("Author-owned canon.\n")

    first = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    first_hash = hashlib.sha256((first / "settlement-0.md").read_bytes()).hexdigest()
    second = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)

    assert second == first
    assert hashlib.sha256((second / "settlement-0.md").read_bytes()).hexdigest() == first_hash
    assert canon.read_text() == "Author-owned canon.\n"


def test_vault_export_refuses_hand_edits_and_leaves_them_in_place(tmp_path):
    """a rerender must never erase edits made inside generator-owned output."""
    from mores.render import export_vault

    target = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    page = target / "settlement-0.md"
    page.write_text(page.read_text() + "hand-authored addition\n")

    with pytest.raises(ValueError, match="drift.*canon"):
        export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)

    assert page.read_text().endswith("hand-authored addition\n")


def test_vault_export_checks_drift_before_querying_the_renderer(tmp_path):
    """drift is the first rerender gate, not an error discovered after doing work."""
    from mores.render import export_vault

    target = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    page = target / "settlement-0.md"
    page.write_text(page.read_text() + "hand-authored addition\n")

    with pytest.raises(ValueError, match="drift"):
        export_vault(FailingRenderConnection(), 17, "river-people", tmp_path)


def test_vault_export_refuses_a_symlinked_manifest_before_reading_it(tmp_path):
    """manifest verification must not follow a hand-planted link outside output."""
    from mores.render import export_vault

    target = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("not a manifest\n")
    manifest = target / "manifest.json"
    manifest.unlink()
    manifest.symlink_to(outside)

    with pytest.raises(ValueError, match="symlink"):
        export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)


def test_vault_export_failure_keeps_the_last_verified_publish_byte_identical(tmp_path):
    """a mid-render failure must not partially replace the visible run."""
    from mores.render import export_vault

    target = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    before = {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }

    with pytest.raises(RuntimeError, match="synthetic renderer failure"):
        export_vault(FailingRenderConnection(), 17, "river-people", tmp_path)

    after = {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }
    assert after == before


def test_native_atomic_exchange_swaps_complete_directories(tmp_path):
    """rerender publication must have one visibility-changing filesystem boundary."""
    from mores.render import _atomic_exchange

    visible = tmp_path / "visible"
    staged = tmp_path / "staged"
    visible.mkdir()
    staged.mkdir()
    (visible / "version.txt").write_text("old\n")
    (staged / "version.txt").write_text("new\n")

    _atomic_exchange(visible, staged)

    assert (visible / "version.txt").read_text() == "new\n"
    assert (staged / "version.txt").read_text() == "old\n"


def test_publisher_directory_open_refuses_intermediate_symlinks(tmp_path):
    from mores import render

    real = tmp_path / "real"
    (real / "child").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink|non-directory"):
        descriptor = render._open_directory_path(alias / "child", purpose="test")
        os.close(descriptor)


def test_recovery_path_follows_a_renamed_pinned_directory(tmp_path):
    from mores import render

    before, after = tmp_path / "before", tmp_path / "after"
    before.mkdir()
    descriptor = render._open_directory_path(before, purpose="test")
    try:
        before.rename(after)
        assert render._descriptor_path(descriptor, before) == after
    finally:
        os.close(descriptor)


def test_native_exclusive_rename_never_overwrites_an_existing_tree(tmp_path):
    from mores import render

    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "note.md").write_text("new")
    (target / "note.md").write_text("owner content")
    descriptor = render._open_directory_path(tmp_path, purpose="test")
    try:
        with pytest.raises(OSError) as error:
            render._renameatx(descriptor, "source", descriptor, "target",
                              render._RENAME_EXCL | render._RENAME_NOFOLLOW_ANY)
        assert error.value.errno == errno.EEXIST
        assert (source / "note.md").read_text() == "new"
        assert (target / "note.md").read_text() == "owner content"
    finally:
        os.close(descriptor)


@pytest.mark.parametrize("name", ["../outside", "nested/tree", "/absolute", ".", "..", "", "source\0other"])
def test_atomic_publication_accepts_only_pinned_child_names(tmp_path, name):
    from mores import render

    descriptor = render._open_directory_path(tmp_path, purpose="test")
    try:
        with pytest.raises(ValueError, match="component"):
            render._renameatx(descriptor, name, descriptor, "new",
                              render._RENAME_EXCL | render._RENAME_NOFOLLOW_ANY)
    finally:
        os.close(descriptor)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux container mount boundary")
def test_linux_publish_uses_destination_filesystem_when_temp_is_another_mount(monkeypatch, tmp_path):
    from mores import render

    with tempfile.TemporaryDirectory(dir="/dev/shm") as other_mount:
        staging_parent = Path(other_mount)
        assert staging_parent.stat().st_dev != tmp_path.stat().st_dev
        monkeypatch.setattr(render, "_stage_parent", lambda: staging_parent)
        target = render.RenderTarget(tmp_path / "published", run_id=17)
        for value in ("old", "new"):
            render._publish_render(EmptyWorldConnection(), target,
                                   lambda stage: (stage / "note.md").write_text(value))
        assert (target.root / "note.md").read_text() == "new"
        assert (target.root / ".previous/note.md").read_text() == "old"
        assert list(staging_parent.iterdir()) == []
        assert render._recovery_residue(target.root) == []


def test_atomic_exchange_failure_preserves_root_and_cleans_stage(monkeypatch, tmp_path):
    """unsupported or failed exchange must fail closed before changing output."""
    from mores import render

    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("old\n")
    )
    before = {
        path.relative_to(target.root).as_posix(): path.read_bytes()
        for path in target.root.rglob("*")
        if path.is_file()
    }

    def unavailable(*_):
        raise OSError("atomic directory exchange is unavailable")

    monkeypatch.setattr(render, "_renameatx", unavailable)
    with pytest.raises(OSError, match="exchange is unavailable"):
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    after = {
        path.relative_to(target.root).as_posix(): path.read_bytes()
        for path in target.root.rglob("*")
        if path.is_file()
    }
    assert after == before
    assert render._recovery_residue(target.root) == []


def test_interrupt_after_atomic_exchange_return_preserves_and_blocks_next_publish(
    monkeypatch, tmp_path
):
    """the first bytecode after a returned swap may not make stage disposable."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("old\n")
    )
    class SimulatedInterrupt(BaseException):
        pass

    def interrupt_after_return():
        raise SimulatedInterrupt

    monkeypatch.setattr(render, "_after_atomic_exchange", interrupt_after_return)
    with pytest.raises(SimulatedInterrupt):
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    assert (target.root / "version.txt").read_text() == "new\n"
    manifest = json.loads((target.root / "manifest.json").read_text())
    assert manifest["previous"] == ".previous"
    preserved = render._recovery_residue(target.root)
    assert len(preserved) == 1
    assert preserved[0].parent == target.root.parent
    assert preserved[0].parent != stage_parent
    assert preserved[0].stat().st_mode & 0o077 == 0
    assert (preserved[0] / "version.txt").read_text() == "old\n"

    writer_called = False

    def must_not_write(stage):
        nonlocal writer_called
        writer_called = True

    with pytest.raises(ValueError) as refused:
        render._publish_render(EmptyWorldConnection(), target, must_not_write)
    assert str(preserved[0]) in str(refused.value)
    assert writer_called is False
    shutil.rmtree(preserved[0])


def test_case_alias_cannot_bypass_an_uncertain_recovery_gate(
    monkeypatch, tmp_path
):
    """case-insensitive aliases of one target must share one recovery identity."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    canonical_parent = tmp_path / "vault"
    canonical_parent.mkdir()
    if not (tmp_path / "VAULT").exists():
        pytest.skip("Case-sensitive filesystem: these names are distinct directories")
    target = render.RenderTarget(canonical_parent / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )

    class SimulatedInterrupt(BaseException):
        pass

    monkeypatch.setattr(
        render,
        "_after_atomic_exchange",
        lambda: (_ for _ in ()).throw(SimulatedInterrupt),
    )
    with pytest.raises(SimulatedInterrupt):
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    alias = render.RenderTarget(tmp_path / "VAULT/published", run_id=17)
    assert alias.root.parent.samefile(canonical_parent)
    monkeypatch.setattr(render, "_after_atomic_exchange", lambda: None)
    writer_called = False

    def must_not_write(stage):
        nonlocal writer_called
        writer_called = True

    try:
        with pytest.raises(ValueError) as refused:
            render._publish_render(EmptyWorldConnection(), alias, must_not_write)

        recovery = render._recovery_residue(target.root)
        assert len(recovery) == 1
        assert str(recovery[0]) in str(refused.value)
        assert writer_called is False
    finally:
        for path in render._recovery_residue(target.root):
            shutil.rmtree(path)


def test_concurrent_hand_edit_is_swapped_back_and_never_deleted(monkeypatch, tmp_path):
    """an edit after preverification must remain at the visible published path."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("old\n")
    )
    native_rename = render._renameatx
    exchanges = 0

    def edit_then_exchange(source_fd, source_name, destination_fd, destination_name, flags):
        nonlocal exchanges
        if flags & render._RENAME_SWAP:
            exchanges += 1
            if exchanges == 1:
                (target.root / "version.txt").write_text("old\nhand edit\n")
        native_rename(source_fd, source_name, destination_fd, destination_name, flags)

    monkeypatch.setattr(render, "_renameatx", edit_then_exchange)
    try:
        with pytest.raises(ValueError, match="drift"):
            render._publish_render(
                EmptyWorldConnection(),
                target,
                lambda stage: (stage / "version.txt").write_text("new\n"),
            )

        assert exchanges == 2
        assert (target.root / "version.txt").read_text() == "old\nhand edit\n"
        assert not any(
            (path / "version.txt").read_text() == "old\nhand edit\n"
            for path in render._recovery_residue(target.root)
            if (path / "version.txt").is_file()
        )
    finally:
        for path in render._recovery_residue(target.root):
            shutil.rmtree(path)


def test_failed_drift_rollback_preserves_the_modified_prior_tree(monkeypatch, tmp_path):
    """if restoration itself fails, the user's tree must remain recoverable."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("old\n")
    )
    native_rename = render._renameatx
    exchanges = 0

    def edit_exchange_then_fail_rollback(
        source_fd, source_name, destination_fd, destination_name, flags
    ):
        nonlocal exchanges
        if flags & render._RENAME_SWAP:
            exchanges += 1
            if exchanges == 1:
                (target.root / "version.txt").write_text("old\nhand edit\n")
            elif exchanges == 2:
                raise OSError("synthetic rollback failure")
        native_rename(source_fd, source_name, destination_fd, destination_name, flags)

    monkeypatch.setattr(render, "_renameatx", edit_exchange_then_fail_rollback)
    with pytest.raises(ValueError, match="rollback failed.*preserved"):
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    assert (target.root / "version.txt").read_text() == "new\n"
    recovery = render._recovery_residue(target.root)
    assert len(recovery) == 1
    assert (recovery[0] / "version.txt").read_text() == "old\nhand edit\n"

    monkeypatch.setattr(render, "_renameatx", native_rename)
    with pytest.raises(ValueError) as refused:
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("later\n"),
        )
    assert str(recovery[0]) in str(refused.value)
    shutil.rmtree(recovery[0])


def test_cleanup_refuses_a_replaced_stage_name_without_deleting_it(
    monkeypatch, tmp_path
):
    """cleanup must act on the pinned stage inode, never an ambient replacement."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    displaced_stage = None

    def replace_stage(stage):
        nonlocal displaced_stage
        (stage / "generated.txt").write_text("generated\n")
        displaced_stage = stage.with_name(f"{stage.name}-displaced")
        stage.rename(displaced_stage)
        stage.mkdir()
        (stage / "unrelated.txt").write_text("must survive\n")
        raise RuntimeError("synthetic writer failure")

    try:
        with pytest.raises(ValueError, match="cleanup refused") as failure:
            render._publish_render(EmptyWorldConnection(), target, replace_stage)

        residues = list(stage_parent.glob("mores-unpublished-*"))
        assert len(residues) == 2
        assert displaced_stage is not None
        assert str(displaced_stage) in str(failure.value)
        assert any(
            (path / "unrelated.txt").read_text() == "must survive\n"
            for path in residues
            if (path / "unrelated.txt").is_file()
        )
        assert any(
            (path / "generated.txt").read_text() == "generated\n"
            for path in residues
            if (path / "generated.txt").is_file()
        )
    finally:
        for path in stage_parent.glob("mores-unpublished-*"):
            shutil.rmtree(path)


def test_successful_rerender_preserves_exactly_one_prior_inside_the_new_root(tmp_path):
    """a completed rerender keeps one bounded recovery copy at its declared path."""
    from mores import render

    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("old\n")
    )
    render._publish_render(
        EmptyWorldConnection(), target, lambda stage: (stage / "version.txt").write_text("new\n")
    )

    assert (target.root / "version.txt").read_text() == "new\n"
    assert (target.root / ".previous/version.txt").read_text() == "old\n"
    manifest = json.loads((target.root / "manifest.json").read_text())
    assert manifest["previous"] == ".previous"
    assert manifest["index_exclude"] == [".previous/**"]
    assert not any(name.startswith(".previous/") for name in manifest["files"])
    render._verify_existing(target.root, target)
    assert list(tmp_path.glob(".published.staging-*")) == []
    assert list(tmp_path.glob(".published.previous-*")) == []


def test_late_fd_flush_after_displaced_verification_survives_in_previous(
    monkeypatch, tmp_path
):
    """a writer already holding an old fd must not lose a post-verify flush."""
    from mores import render

    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )
    with (target.root / "version.txt").open("a") as old_file:
        def flush_after_verification():
            old_file.write("late fd write\n")
            old_file.flush()
            os.fsync(old_file.fileno())

        monkeypatch.setattr(
            render, "_after_displaced_verification", flush_after_verification
        )
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    assert (target.root / "version.txt").read_text() == "new\n"
    assert (target.root / ".previous/version.txt").read_text() == (
        "old\nlate fd write\n"
    )


def test_write_to_newly_visible_tree_is_preserved_if_final_verify_rolls_back(
    monkeypatch, tmp_path
):
    """a tree exposed by the swap is never disposable after a later failure."""
    from mores import render

    stage_parent = tmp_path / "private-stage"
    stage_parent.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: stage_parent)
    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )

    def edit_newly_visible_tree():
        page = target.root / "version.txt"
        page.write_text(page.read_text() + "user edit\n")

    monkeypatch.setattr(
        render, "_after_displaced_verification", edit_newly_visible_tree
    )
    with pytest.raises(ValueError, match="drift") as failure:
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage: (stage / "version.txt").write_text("new\n"),
        )

    assert (target.root / "version.txt").read_text() == "old\n"
    recovery = render._recovery_residue(target.root)
    assert len(recovery) == 1
    assert str(recovery[0]) in str(failure.value)
    assert (recovery[0] / "version.txt").read_text() == "new\nuser edit\n"
    shutil.rmtree(recovery[0])


def test_next_rerender_refuses_previous_before_calling_writer(tmp_path):
    """the bounded prior must be resolved explicitly before another generation."""
    from mores import render

    target = render.RenderTarget(tmp_path / "published", run_id=17)
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("old\n"),
    )
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("new\n"),
    )
    writer_called = False

    def must_not_write(stage):
        nonlocal writer_called
        writer_called = True

    with pytest.raises(ValueError) as refused:
        render._publish_render(EmptyWorldConnection(), target, must_not_write)

    assert str(target.root / ".previous") in str(refused.value)
    assert writer_called is False


def test_explicitly_removed_previous_allows_one_more_bounded_rerender(tmp_path):
    """resolving the declared prior path must reopen the publication gate."""
    from mores import render

    target = render.RenderTarget(tmp_path / "published", run_id=17)
    for version in ("old\n", "new\n"):
        render._publish_render(
            EmptyWorldConnection(),
            target,
            lambda stage, content=version: (
                stage / "version.txt"
            ).write_text(content),
        )

    shutil.rmtree(target.root / ".previous")
    render._publish_render(
        EmptyWorldConnection(),
        target,
        lambda stage: (stage / "version.txt").write_text("latest\n"),
    )

    assert (target.root / "version.txt").read_text() == "latest\n"
    assert (target.root / ".previous/version.txt").read_text() == "new\n"
    assert not (target.root / ".previous/.previous").exists()


def test_two_runs_with_the_same_note_names_stay_isolated(tmp_path):
    """the run id is part of both the directory and every graph link."""
    from mores.render import export_vault

    first = export_vault(OneSettlementConnection(), 17, "river-people", tmp_path)
    second = export_vault(OneSettlementConnection(), 18, "river-people", tmp_path)

    assert first != second
    assert (first / "settlement-0.md").is_file()
    assert (second / "settlement-0.md").is_file()
    assert "generated/17/settlement-0" in (first / "index.md").read_text()
    assert "generated/18/settlement-0" in (second / "index.md").read_text()


def test_export_vault_cli_routes_all_required_identity_fields(monkeypatch, tmp_path, capsys):
    """dropping a CLI field could export the wrong run, world, or vault."""
    from mores import db, render
    from mores.cli import main

    connection = RunConnection(keep=True)
    connection.close = lambda: None
    called = {}
    monkeypatch.setattr(db, "resolve_dsn", lambda explicit: "test-dsn")
    monkeypatch.setattr(db, "connect", lambda dsn: connection)

    def fake_export(conn, run_id, world, vault):
        called.update(conn=conn, run_id=run_id, world=world, vault=Path(vault))
        return Path(vault) / "worlds" / world / "generated" / str(run_id)

    monkeypatch.setattr(render, "export_vault", fake_export)

    rc = main(
        [
            "export-vault",
            "--dsn",
            "ignored-by-fake",
            "--run-id",
            "17",
            "--world",
            "river-people",
            "--vault",
            str(tmp_path),
        ]
    )

    assert rc == 0
    assert called == {
        "conn": connection,
        "run_id": 17,
        "world": "river-people",
        "vault": tmp_path,
    }
    assert "worlds/river-people/generated/17" in capsys.readouterr().out


def test_export_vault_cli_reports_the_exact_preserved_prior_path(
    monkeypatch, tmp_path, capsys
):
    """operators must be told where the one prior generation remains."""
    from mores import db, render
    from mores.cli import main

    connection = RunConnection(keep=True)
    connection.close = lambda: None
    target = tmp_path / "worlds/river-people/generated/17"
    (target / ".previous").mkdir(parents=True)
    monkeypatch.setattr(db, "resolve_dsn", lambda explicit: "test-dsn")
    monkeypatch.setattr(db, "connect", lambda dsn: connection)
    monkeypatch.setattr(render, "export_vault", lambda *args: target)

    rc = main(
        [
            "export-vault",
            "--run-id",
            "17",
            "--world",
            "river-people",
            "--vault",
            str(tmp_path),
        ]
    )

    assert rc == 0
    assert str(target / ".previous") in capsys.readouterr().out


def test_export_vault_cli_reports_a_filesystem_refusal_without_a_traceback(
    monkeypatch, tmp_path, capsys
):
    """a permission or disk failure must become a controlled CLI result."""
    from mores import db, render
    from mores.cli import main

    connection = RunConnection(keep=True)
    connection.close = lambda: None
    monkeypatch.setattr(db, "resolve_dsn", lambda explicit: "test-dsn")
    monkeypatch.setattr(db, "connect", lambda dsn: connection)
    monkeypatch.setattr(
        render,
        "export_vault",
        lambda *args: (_ for _ in ()).throw(OSError("synthetic disk failure")),
    )

    rc = main(
        [
            "export-vault",
            "--run-id",
            "17",
            "--world",
            "river-people",
            "--vault",
            str(tmp_path),
        ]
    )

    assert rc == 2
    assert "synthetic disk failure" in capsys.readouterr().err


def test_render_without_out_uses_a_run_specific_scratch_directory(
    monkeypatch, tmp_path, capsys
):
    """restoring the legacy shared default would let one scratch run overwrite another."""
    from mores import db, render
    from mores.cli import main

    connection = RunConnection(keep=True)
    connection.close = lambda: None
    called = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(db, "resolve_dsn", lambda explicit: "test-dsn")
    monkeypatch.setattr(db, "connect", lambda dsn: connection)

    def fake_render(conn, run_id, target, *, remembered):
        called.update(
            conn=conn,
            run_id=run_id,
            target=Path(target),
            remembered=remembered,
        )
        return 0, 0

    monkeypatch.setattr(render, "render_world", fake_render, raising=False)

    rc = main(["render", "--dsn", "ignored-by-fake", "--run-id", "17"])

    assert rc == 0
    assert called["target"] == Path("renders/run-17")
    assert called["remembered"] is False
    assert "renders/run-17" in capsys.readouterr().out


def test_render_on_an_empty_database_is_a_controlled_cli_error(
    monkeypatch, tmp_path, capsys
):
    """a missing latest run must never reach RenderTarget as None."""
    from mores import db, queries, render
    from mores.cli import main

    connection = RunConnection(keep=False)
    connection.close = lambda: None
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(db, "resolve_dsn", lambda explicit: "test-dsn")
    monkeypatch.setattr(db, "connect", lambda dsn: connection)
    monkeypatch.setattr(queries, "latest_run", lambda conn: None)
    monkeypatch.setattr(
        render,
        "render_world",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("renderer must not receive a missing run")
        ),
    )

    rc = main(["render", "--dsn", "ignored-by-fake"])

    assert rc == 2
    assert "no runs logged" in capsys.readouterr().err
    assert not (tmp_path / "renders").exists()


def test_history_section_publishes_beside_another_sessions_character_files(tmp_path):
    from mores.render import export_vault
    characters=tmp_path/'worlds/mores/generated/17/characters'
    characters.mkdir(parents=True)
    cast=characters/'character.md';cast.write_text('Film session owns this.\n')
    target=export_vault(EmptyWorldConnection(),17,'mores',tmp_path,section='history')
    assert target==characters.parent/'history'
    assert cast.read_text()=='Film session owns this.\n'
    assert (target/'index.md').is_file()
    assert 'worlds/mores/generated/17/history/languages' in (target/'index.md').read_text()
    with pytest.raises(ValueError,match='section'):
        export_vault(EmptyWorldConnection(),17,'mores',tmp_path,section='../characters')


@pytest.mark.parametrize("entrypoint", ["export_vault", "render_world", "render_settlements"])
@pytest.mark.parametrize("shape", ["absolute", "traversal"])
def test_custom_dimensions_cannot_escape_staging_or_publish_unsafe_links(tmp_path, monkeypatch, entrypoint, shape):
    from mores import render

    staging = tmp_path / "staging"
    staging.mkdir()
    monkeypatch.setattr(render, "_stage_parent", lambda: staging)
    sentinel = staging / "outside-0.md"
    sentinel.write_text("Owner's existing note.\n")
    dimension = str(staging / "outside") if shape == "absolute" else "../../outside"
    # Full exports reach the file write without a prior majority-link check;
    # settlement-only output exercises the separate link boundary.
    connection = CustomDimensionConnection(dimension, majority=entrypoint == "render_settlements")
    target = tmp_path / "published"

    with pytest.raises(ValueError, match="custom.*dimension"):
        if entrypoint == "export_vault":
            render.export_vault(connection, 17, "river-people", tmp_path)
        else:
            getattr(render, entrypoint)(connection, 17, target)

    assert sentinel.read_text() == "Owner's existing note.\n"
    assert set(staging.iterdir()) == {sentinel}
    assert not target.exists()
    assert not (tmp_path / "worlds/river-people/generated/17").exists()


@pytest.mark.parametrize("dimension", ["food#taboo", "food|taboo", "food[taboo]", "food\\taboo", "food\ntaboo"])
def test_custom_dimensions_cannot_change_wikilink_syntax(tmp_path, dimension):
    from mores.render import render_world

    target = tmp_path / "published"
    with pytest.raises(ValueError, match="custom.*dimension"):
        render_world(CustomDimensionConnection(dimension), 17, target)
    assert not target.exists()


def test_safe_recorded_custom_uses_the_same_filename_in_every_link(tmp_path):
    from mores.render import render_world

    target = tmp_path / "published"
    render_world(CustomDimensionConnection("food_taboo"), 17, target)

    assert (target / "customs/food_taboo-0.md").is_file()
    assert "[[customs/food_taboo-0|river]]" in (target / "settlement-0.md").read_text()
    assert "[[../customs/food_taboo-0|river]]" in (target / "customs/index.md").read_text()
