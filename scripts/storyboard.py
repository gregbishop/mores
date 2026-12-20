"""turn a documentary script's acts into a wall-to-wall shot list via gemma.

a python edge: reads the cached documentary sections and the narration wavs
(for act timing), asks the local model for one {scene, motion} pair per ~5s
of narration, and writes <film-dir>/storyboard.json — the hand-editable
artifact the keyframe and motion stages consume.

    uv run python scripts/storyboard.py --run-id 1 --from-year 590 --to-year 615 \
        --film-dir renders/run-1-event-film --audio-dir renders/run-1-event-audio
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mores import config as config_mod  # noqa: E402
from mores import db, providers  # noqa: E402

from mores import filmstyle  # noqa: E402

CLIP_SECONDS = 121 / 24  # one wan generation

# the style block is era-resolved now (phase 10): system prompts are built
# per act via mores.filmstyle, and no era = the pre-advancement look verbatim

SCHEMA = {
    "type": "object",
    "properties": {
        "shots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "scene": {"type": "string"},
                    "motion": {"type": "string"},
                    # a shot that returns to an earlier one (plan 024):
                    # 'of' is the 1-based shot number within this act
                    "callback": {
                        "type": "object",
                        "properties": {
                            "of": {"type": "integer"},
                            "kind": {"enum": ["reframe", "later"]},
                        },
                        "required": ["of", "kind"],
                        "additionalProperties": False,
                    },
                },
                "required": ["scene", "motion"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["shots"],
    "additionalProperties": False,
}


def _wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as handle:
        return handle.getnframes() / handle.getframerate()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dsn", help="postgres url (default $MORES_DATABASE_URL)")
    parser.add_argument("--run-id", type=int)
    parser.add_argument("--from-year", type=int)
    parser.add_argument("--to-year", type=int)
    parser.add_argument("--film-dir", required=True)
    parser.add_argument("--audio-dir", required=True)
    parser.add_argument("--film", help="film.json manifest: build acts from its "
                                       "section list and registers instead of a window")
    parser.add_argument("--genre", choices=["documentary", "saga"],
                        default="documentary",
                        help="saga = epic war drama (plan 025): cinematic "
                             "realism, the law of energy, named characters")
    parser.add_argument("--era", help="era ladder name from [advancement] to set "
                                      "the visual world (per-section 'era' keys in "
                                      "film.json override this); default = the "
                                      "pre-advancement mudbrick look")
    parser.add_argument("--config", default="config/mores.toml")
    parser.add_argument("--timings", help="timings.json from the voice stage "
                                          "(default <audio-dir>/timings.json); "
                                          "cuts one shot per spoken beat")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    cfg = config_mod.load(args.config)
    registers = None
    # era per act: a section's own 'era' key wins, then --era, then none —
    # resolved against the ladder so a misspelling fails before any model call
    default_era = (cfg.advancement.era_by_name(args.era) if args.era else None)
    section_eras = None
    contracts = None
    conn = db.connect(db.resolve_dsn(args.dsn))
    try:
        if args.film:
            manifest = json.loads(Path(args.film).read_text())
            from mores.voice import sections_by_subjects

            sections = sections_by_subjects(
                conn, manifest["run_id"],
                [s["subject"] for s in manifest["sections"]],
            )
            registers = [s.get("register", "documentary")
                         for s in manifest["sections"]]
            contracts = [s.get("scene_contract") for s in manifest["sections"]]
            section_eras = [
                cfg.advancement.era_by_name(s["era"]) if s.get("era") else default_era
                for s in manifest["sections"]
            ]
        else:
            if args.run_id is None or args.from_year is None or args.to_year is None:
                print("--run-id, --from-year and --to-year are required "
                      "without --film", file=sys.stderr)
                return 2
            from mores.voice import sections_for

            sections = sections_for(conn, args.run_id, args.from_year, args.to_year)
    finally:
        conn.close()
    if not sections:
        print("no documentary sections cached — run `mores flavor documentary` "
              "first", file=sys.stderr)
        return 2

    timings_path = (Path(args.timings) if args.timings
                    else Path(args.audio_dir) / "timings.json")
    timings = None
    if timings_path.is_file():
        timings = json.loads(timings_path.read_text())
        if len(timings["sections"]) != len(sections):
            print(f"{timings_path} has {len(timings['sections'])} sections, "
                  f"script has {len(sections)} — re-run the voice stage",
                  file=sys.stderr)
            return 2

    from mores.cutting import beat_spans

    acts = []
    for i, section in enumerate(sections):
        wav = Path(args.audio_dir) / f"section-{i:02d}.wav"
        if not wav.is_file():
            print(f"missing {wav} — run `mores voice` first", file=sys.stderr)
            return 2
        seconds = _wav_seconds(wav)
        spans = (beat_spans(timings["sections"][i]["beats"])
                 if timings else None)
        acts.append({
            "index": i,
            "title": section["detail"].get("title") or f"act {i + 1}",
            "narration": section["text"],
            "seconds": seconds,
            "register": registers[i] if registers else "documentary",
            "era": section_eras[i] if section_eras else default_era,
            "contract": contracts[i] if contracts and i < len(contracts) else None,
            "spans": spans,
            # without beat timings, cuts average faster than a full clip
            # (mores.cutting varies the rhythm), so budget more shots than
            # seconds/clip would suggest
            "shots_needed": (len(spans) if spans
                             else max(1, math.ceil(seconds / 4.4))),
        })

    for act in acts:
        anchored = " (beat-anchored)" if act["spans"] else ""
        print(f"act {act['index'] + 1}: {act['seconds']:.1f}s -> "
              f"{act['shots_needed']} shots{anchored} — {act['title']}")
    if args.dry_run:
        print("dry run — no model called.")
        return 0

    registers_text = {
        "mythic": (
            "THE TELLING — a culture's legend, shown as they believe it. "
            "heightened, elemental imagery: storms, fire, omens, ancestral "
            "presences, the impossible made visible. night, torchlight, "
            "dramatic skies. bold dynamic compositions; faces allowed close."
        ),
        "archival": (
            "THE RECORD — stark documentary stillness. ruins, artifacts, "
            "tally tablets, weathered walls, the empty places where it "
            "happened. cold dawn light, no drama, few or distant figures."
        ),
        "contrast": (
            "THE DISTANCE — juxtaposition of legend and record: the same "
            "place shown both ways, a monument beside a ruin, a festival "
            "beside an empty field, firelight against grey morning."
        ),
        "documentary": (
            "grounded documentary realism: daily life, weather, work, "
            "concrete and alive."
        ),
    }
    provider = providers.build(cfg)
    board = {"clip_seconds": CLIP_SECONDS, "genre": args.genre, "acts": []}
    if args.genre == "saga":
        board["clip_style_tail"] = (
            " Cinematic war-film realism, dramatic light. Structures stay "
            "rooted; nothing new enters the frame."
        )
    for act in acts:
        register = registers_text.get(act["register"],
                                      registers_text["documentary"])
        era = act["era"]
        saga = args.genre == "saga"
        style = (f"a war-torn world — {era.style}" if saga and era
                 else filmstyle.style_world(era))
        if act["spans"]:
            lines = []
            for n, span in enumerate(act["spans"], start=1):
                part = (f" (part {span['part']} of {span['parts']})"
                        if span["parts"] > 1 else "")
                lines.append(f"{n}. ({span['seconds']:.1f}s){part} "
                             f"{span['text']}")
            prompt = (
                f"act {act['index'] + 1} of {len(acts)}: \"{act['title']}\"\n\n"
                f"visual register for this act: {register}\n\n"
                f"narration lines:\n" + "\n".join(lines) + "\n\n"
                f"write exactly {act['shots_needed']} shots, one per line."
            )
            system = (filmstyle.saga_prompt_beats(style, era) if saga
                      else filmstyle.system_prompt_beats(style, era))
            # a spoken SCENE holds one place and one cast (plan 026): the
            # contract pins location, characters and their look for every shot
            if act.get("contract"):
                system += (
                    "\n\nSCENE CONTRACT — this act is ONE continuous scene; "
                    "every shot obeys it:\n" + act["contract"]
                    + "\nno other locations, no other characters beyond those "
                    "named (plus their guards), and numbers or years spoken in "
                    "the dialogue are NEVER shown as written digits anywhere."
                )
        else:
            prompt = (
                f"act {act['index'] + 1} of {len(acts)}: \"{act['title']}\"\n\n"
                f"visual register for this act: {register}\n\n"
                f"narration:\n{act['narration']}\n\n"
                f"write exactly {act['shots_needed']} shots."
            )
            system = filmstyle.system_prompt(style, era)
        result = provider.complete(system, prompt, SCHEMA, cfg.flavor.max_tokens)
        shots = result.data.get("shots", [])[: act["shots_needed"]]
        while len(shots) < act["shots_needed"]:
            shots.append(dict(shots[-1]) if shots else
                         {"scene": act["title"], "motion": "Dust drifts. Cinematic."})
        from mores.naming import shot_name

        for i, shot in enumerate(shots):
            shot["name"] = shot_name(act["index"], i, shot["scene"])
            if act["spans"]:
                span = act["spans"][i]
                shot["line"] = span["text"]
                shot["start"] = round(span["start"], 3)
                shot["seconds"] = round(span["seconds"], 3)
        # gemma sometimes writes the declaration into the scene prose
        # instead of the field — lift those out before anything reads them
        from mores.continuity import lift_inline_callbacks

        lift_inline_callbacks({"acts": [{"index": act["index"], "shots": shots}]})
        # callbacks arrive as act-local 1-based numbers; resolve them to
        # shot names so the artifact is self-contained (plan 024)
        for i, shot in enumerate(shots):
            callback = shot.get("callback")
            if not callback:
                continue
            of = callback.get("of")
            if isinstance(of, int) and 1 <= of <= len(shots) and (of - 1) != i:
                callback["of"] = shots[of - 1]["name"]
            else:
                print(f"dropped bad callback on {shot['name']}: of={of!r}")
                del shot["callback"]
        board["acts"].append({
            "index": act["index"], "title": act["title"],
            "seconds": act["seconds"],
            # the resolved era travels IN the artifact so keyframes and
            # re-rolls stay era-correct without re-plumbing the config
            "era": era.name if era else None,
            "keyframe_style": (filmstyle.saga_keyframe_style(era) if saga
                               else filmstyle.keyframe_style(era)),
            "closeup_style": (filmstyle.saga_closeup_style() if saga
                              else None),
            "shots": shots,
        })
        print(f"act {act['index'] + 1}: {len(shots)} shots written")

    # a callback the continuity rules refuse (widening reframe, bad target)
    # is dropped here with its reason — a broken promise is worse than a
    # fresh roll
    from mores import continuity

    for issue in continuity.problems(board):
        print(f"callback dropped: {issue}")
    honoured = {p.shot["name"] for p in continuity.resolve(board)}
    for act_entry in board["acts"]:
        for shot in act_entry["shots"]:
            if shot.get("callback") and shot["name"] not in honoured:
                del shot["callback"]

    film = Path(args.film_dir)
    film.mkdir(parents=True, exist_ok=True)
    out = film / "storyboard.json"
    out.write_text(json.dumps(board, indent=1))
    total = sum(len(a["shots"]) for a in board["acts"])
    print(f"wrote {total} shots to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
