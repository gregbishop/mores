"""callback continuity (plan 024): return shots that actually return.

the storyboard declares that a shot goes back to an earlier one —
`"callback": {"of": "<shot name>", "kind": "reframe" | "later"}` — and the
keyframe stage resolves it instead of rolling fresh dice:

    reframe  same moment, different coverage: a centered crop of the
             source keyframe. no model, perfect continuity.
    later    same subject, changed state: img2img from the source frame at
             partial denoise, prompted with the new scene.

this module is the pure half — validation, crop geometry, chain
resolution. image io (ffmpeg crops, the comfyui img2img workflow) lives in
`scripts/keyframes.py`. coverage is read from the scene lead exactly the
way the cutting rhythm reads it.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

KINDS = ("reframe", "later")

# gemma sometimes writes the declaration into the scene prose instead of the
# schema field — 'Callback: {"of": 4, "kind": "reframe"} A closer view…' —
# and the image model then paints the metadata. lifted mechanically below.
_INLINE_CALLBACK = re.compile(r"^\s*Callback:\s*(\{.*?\})\s*", re.IGNORECASE)


def lift_inline_callbacks(board: dict, act_prefix: str | None = None) -> int:
    """pull inline 'Callback: {…}' prose out of scene texts.

    the scene is cleaned, the shot renamed from the clean scene (its old
    name carries the garbage), and a well-formed declaration becomes a real
    callback on the shot — act-local 1-based 'of' resolved to the target's
    name. malformed or out-of-range declarations are dropped; the cleaned
    scene is kept either way. returns how many callbacks were installed."""
    from .naming import shot_name

    lifted = 0
    for act in board["acts"]:
        shots = act["shots"]
        for i, shot in enumerate(shots):
            m = _INLINE_CALLBACK.match(shot.get("scene", ""))
            if not m:
                continue
            shot["scene"] = shot["scene"][m.end():].strip()
            shot["name"] = shot_name(act["index"], i, shot["scene"])
            try:
                data = json.loads(m.group(1))
            except json.JSONDecodeError:
                data = {}
            of, kind = data.get("of"), data.get("kind")
            if (isinstance(of, int) and 1 <= of <= len(shots)
                    and of - 1 != i and kind in KINDS):
                shot["callback"] = {"of": shots[of - 1]["name"], "kind": kind}
                lifted += 1
            else:
                shot.pop("callback", None)
    return lifted

# centered-crop width fraction by (source coverage -> target coverage).
# absent pairs would need to invent picture outside the source frame and
# are refused. equal coverage is a slight push-in — still a return, not a
# freeze-frame repeat.
_CROP_FRACTION = {
    ("wide", "close"): 0.55,
    ("wide", "medium"): 0.75,
    ("wide", "wide"): 0.85,
    ("medium", "close"): 0.65,
    ("medium", "medium"): 0.85,
    ("close", "close"): 0.85,
}


def coverage(scene: str) -> str:
    """the shot's coverage from its scene lead, cutting-rhythm style."""
    lead = scene.split(":", 1)[0].strip().lower()
    for kind in ("close", "medium"):
        if lead.startswith(kind):
            return kind
    return "wide"


def reframe_crop(source_cov: str, target_cov: str) -> tuple[float, float, float, float]:
    """(w, h, x, y) fractions for a centered crop, or KeyError if the
    target would need picture the source frame does not contain."""
    fraction = _CROP_FRACTION[(source_cov, target_cov)]
    return (fraction, fraction, (1 - fraction) / 2, (1 - fraction) / 2)


def _compose(outer, inner):
    """a crop of a crop, both as (w, h, x, y) fractions of their frame."""
    ow, oh, ox, oy = outer
    iw, ih, ix, iy = inner
    return (ow * iw, oh * ih, ox + ix * ow, oy + iy * oh)


@dataclass
class CallbackPlan:
    shot: dict
    source: dict            # the shot named by the callback
    root: dict              # the shot whose keyframe is actually on disk
    kind: str
    crop: tuple[float, float, float, float] | None  # reframe only, vs root


def _walk(board: dict) -> tuple[list[CallbackPlan], list[str]]:
    plans: list[CallbackPlan] = []
    problems: list[str] = []
    seen: dict[str, dict] = {}
    plan_by_name: dict[str, CallbackPlan] = {}
    for act in board["acts"]:
        for shot in act["shots"]:
            name = shot.get("name")
            callback = shot.get("callback")
            if name:
                seen[name] = shot
            if not callback or not name:
                continue
            of, kind = callback.get("of"), callback.get("kind")
            if kind not in KINDS:
                problems.append(
                    f"{name}: callback kind must be one of {list(KINDS)}, got {kind!r}"
                )
                continue
            source = seen.get(of) if of != name else None
            if source is None:
                problems.append(
                    f"{name}: callback names {of!r}, which is not an earlier shot"
                )
                continue
            if kind == "later":
                plan = CallbackPlan(shot=shot, source=source, root=source,
                                    kind=kind, crop=None)
                plans.append(plan)
                plan_by_name[name] = plan
                continue
            # reframe: crop geometry, composed through any reframe chain so
            # the pixels always come from a keyframe that exists on disk
            try:
                crop = reframe_crop(coverage(source["scene"]), coverage(shot["scene"]))
            except KeyError:
                problems.append(
                    f"{name}: reframe from {coverage(source['scene'])} to "
                    f"{coverage(shot['scene'])} would need picture outside "
                    f"the source frame — widen the source or drop the callback"
                )
                continue
            root = source
            source_plan = plan_by_name.get(of)
            if source_plan is not None and source_plan.kind == "reframe":
                root = source_plan.root
                crop = _compose(source_plan.crop, crop)
            plan = CallbackPlan(shot=shot, source=source, root=root,
                                kind=kind, crop=crop)
            plans.append(plan)
            plan_by_name[name] = plan
    return plans, problems


def resolve(board: dict) -> list[CallbackPlan]:
    return _walk(board)[0]


def problems(board: dict) -> list[str]:
    return _walk(board)[1]
