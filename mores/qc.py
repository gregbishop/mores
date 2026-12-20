"""the keyframe quality gate (film pipeline).

keyframes are cheap and clips are 4.6 minutes each, so every keyframe is
judged BEFORE any clip is spent on it. gemma vision sees the actual frame
plus the intended scene and the era's visual world, and answers with a
verdict. the failure kinds are fixed — this gate exists because a bronze-age
street grew parked cars and a stele spelled "BARAEOP KLAMIM" in latin
letters, and nothing looked before the render did.

the pure logic lives here so it tests offline; `scripts/qc_keyframes.py`
owns the lm studio call and the file io. a failed shot's re-roll is the
house idiom — delete the keyframe, bump its attempt count, and the keyframe
stage re-renders it on a shifted seed.
"""

from __future__ import annotations

import json
import re

FAILURE_KINDS = ("anachronism", "text", "style", "mismatch")

# which failures spend a render. style is ADVISORY — measured on the
# ninety-seven, gemma's medium judgments flip-flopped on the film's actual
# painted-hybrid look ("digital painting, not a photograph" … verdict:
# fail), while text/anachronism/mismatch verdicts were precise. a style
# problem is recorded for human eyes and never deletes a keyframe.
REROLL_KINDS = frozenset({"anachronism", "text", "mismatch"})

# a shot that failed this many renders needs a human (or a reworded scene),
# not a fourth roll of the same dice
DEFAULT_MAX_ATTEMPTS = 3


class QCError(ValueError):
    """a verdict the gate could not read. never treated as a pass or fail —
    an unreadable answer must not delete a keyframe."""


def check_prompt(
    scene: str, style_world: str, line: str | None = None
) -> tuple[str, str]:
    """(system, user text) for the vision verdict on one keyframe.

    when the shot plays under a specific narration line, the line is the
    first thing mismatch judges against — the Ancient shipped frames that
    matched their scenes but not the words spoken over them."""
    system = (
        "you are the quality gate for painted keyframes of a history film "
        f"set in {style_world}. you are shown the intended scene and the "
        "actual frame. judge ONLY these failure kinds:\n"
        '- "anachronism": objects that do not belong in this visual world — '
        "anything beyond what its description names (a description naming "
        "engines or starships makes those belong; a mudbrick world with a "
        "parked car does not)\n"
        '- "text": legible letters or words from a real alphabet anywhere in '
        "the frame. decorative unreadable marks and invented glyphs are "
        "fine; anything a viewer could READ is not\n"
        '- "style": the frame abandons the film\'s stated visual world and '
        "medium described above — judge against THAT stated style, never "
        "against your own taste, and never the level of detail\n"
        '- "mismatch": the intended scene\'s MAIN SUBJECT is absent or '
        "replaced by something else. the world description is setting, not a "
        "checklist — approximate counts, crowd sizes, and differing "
        "backgrounds all PASS\n"
        "answer with JSON only, no prose around it:\n"
        '{"verdict": "pass"} or\n'
        '{"verdict": "fail", "problems": [{"kind": "<one of anachronism|'
        'text|style|mismatch>", "detail": "<what and where, one line>"}]}'
    )
    if line:
        user = (
            f"narration spoken over this shot: {line}\n\n"
            f"intended scene: {scene}\n\n"
            "the frame must depict what the narration says first, the scene "
            "second. the actual frame is attached. judge it."
        )
    else:
        user = f"intended scene: {scene}\n\nthe actual frame is attached. judge it."
    return system, user


def parse_verdict(text: str) -> dict:
    """the model's answer as {"verdict", "problems"} — or QCError.

    tolerant of prose or fences around the JSON, intolerant of ambiguity:
    a verdict that is not clearly pass or fail raises rather than guesses.
    """
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise QCError(f"no JSON object in verdict: {text[:120]!r}")
    try:
        data = json.loads(match.group())
    except json.JSONDecodeError as exc:
        raise QCError(f"unparseable verdict: {exc}") from None
    verdict = data.get("verdict")
    if verdict not in ("pass", "fail"):
        raise QCError(f"verdict must be pass or fail, got {verdict!r}")
    problems = []
    if verdict == "fail":
        raw = data.get("problems") or []
        for item in raw:
            if not isinstance(item, dict):
                continue
            kind = item.get("kind")
            if kind in FAILURE_KINDS:
                problems.append(
                    {"kind": kind, "detail": str(item.get("detail", ""))}
                )
        if not problems:
            raise QCError("a fail verdict must name at least one known problem")
    return {"verdict": verdict, "problems": problems}


def record_verdict(shot: dict, verdict: dict) -> None:
    """stamp the verdict into the shot (storyboard.json is the artifact)."""
    shot["qc"] = {
        "verdict": verdict["verdict"],
        "problems": verdict["problems"],
        "attempts": int(shot.get("qc_attempts", 0)) + 1,
    }


def may_reroll(shot: dict, max_attempts: int = DEFAULT_MAX_ATTEMPTS) -> bool:
    """a failed shot re-rolls until its render budget is spent; after that
    it stays flagged for a human or a reworded scene. advisory-only
    failures (style) never re-roll."""
    qc = shot.get("qc") or {}
    if qc.get("verdict") != "fail" or qc.get("attempts", 0) >= max_attempts:
        return False
    return any(p["kind"] in REROLL_KINDS for p in qc.get("problems", []))


def corrective_note(problems: list[dict], world: str | None = None) -> str:
    """what the re-render prompt must additionally insist on.

    a re-roll with the identical prompt re-draws the identical sin — a scene
    demanding carved inscriptions grows readable glyphs on every seed. the
    verdict knows what went wrong, so the next render is steered away.

    the steering is POSITIVE SPACE only: image models draw the nouns they
    are given and barely register negation, so a note must describe the
    wanted frame and never name the sin — "nothing modern (an airplane was
    drawn by mistake)" put a fresh airplane in three consecutive renders."""
    notes = []
    kinds = {p["kind"] for p in problems}
    if "text" in kinds:
        notes.append(
            "Every carved or drawn mark is a small abstract shape worn "
            "beyond reading, like weathered geometric ornament."
        )
    if "anachronism" in kinds:
        if world:
            notes.append(
                f"Everything visible belongs to this world: {world} "
                "Clothing is this world's — layered robes, wraps, worn "
                "armor — never modern streetwear, bags, or footwear."
            )
        else:
            notes.append(
                "Everything visible is handmade from clay, stone, wood, "
                "reed and cloth, exactly as this world's description names."
            )
    if "mismatch" in kinds:
        notes.append("The frame shows the described scene and only it.")
    return " ".join(notes)


def bump_attempts(shot: dict) -> int:
    """count the spent render; the keyframe stage shifts its seed by this."""
    shot["qc_attempts"] = int(shot.get("qc_attempts", 0)) + 1
    return shot["qc_attempts"]


def shot_seed(base: int, attempts: int) -> int:
    """the render seed for a shot on its nth attempt. a re-rendered shot
    must not reproduce the failed image, so each attempt shifts the seed;
    1009 is prime so attempt ladders never collide across small bases."""
    return base + attempts * 1009
