"""which reference image anchors a scene shot, and how its prompt reads.

plan 026: a spoken scene renders every keyframe as a Kontext edit of one
canonical reference — a cast portrait, a prop sheet, or the set master —
so identity cannot drift between cuts. the film manifest supplies the
references; this module owns the deterministic choice and the prompt
text, so both stay testable without a model.
"""

from __future__ import annotations


def pick_reference(scene: str, line: str, cast: dict, props: dict,
                   default: dict, pair: dict | None = None) -> dict:
    """the one reference a shot conditions on.

    cast names appear verbatim (uppercase) in scene prose, and the prose
    names its framed subject first — so the earliest mention wins, cast
    and prop match words competing by position. the speaker of the shot's
    line deliberately does NOT win: a reaction shot frames the listener.
    a wide shot holding several characters anchors on the set instead —
    at that distance the room's geometry is the identity that matters.
    """
    lowered = scene.lower()
    mentions = [(scene.index(name), cast[name])
                for name in cast if name in scene]
    if len(mentions) > 1 and lowered.startswith("wide shot"):
        return default
    # two characters close enough to matter: a stitched pair sheet holds
    # both identities where a single portrait would let the other drift
    if len(mentions) > 1 and pair:
        return pair
    mentions += [(lowered.index(word), prop)
                 for word, prop in props.items() if word in lowered]
    if not mentions:
        return default
    return min(mentions, key=lambda m: m[0])[1]


def build_prompt(scene: str, subject: dict, cast: dict, tail: str,
                 minor_cast: bool = False) -> str:
    """the Kontext edit prompt: identity preamble, scene, style tail.

    the subject's own name becomes a neutral anchor (the preamble already
    carries the identity claim); other cast names become their contract
    descriptions so an unconditioned character still renders on-model.
    with minor_cast (prop-anchored shots), names shrink to their short
    epithets instead — a full description next to a prop gets painted
    onto it (sturafi's portrait, rendered into his own wax seal).
    """
    text = scene
    for name, member in cast.items():
        if member is subject:
            stand_in = "this same person"
        elif minor_cast:
            stand_in = member.get("short", member["desc"])
        else:
            stand_in = member["desc"]
        text = text.replace(name, stand_in)
    return f"{subject['same']} {' '.join(text.split())} {tail.strip()}"
