"""shot rhythm: varied cut lengths that still sum to the narration.

a film cut at a metronomic five seconds reads as a slideshow with motion.
close-ups cut faster than wides; the act's durations are scaled so their
sum matches the narration exactly, each capped by the clip length so the
cut never runs out of footage.

`beat_spans` is the beat-anchored alternative: given the narration's actual
sentence timings, it yields one shot span per spoken beat, so what's on
screen can be the thing being said. rhythm comes from the speech itself.
"""

from __future__ import annotations

CLIP_MAX = 121 / 24  # one generated clip
MIN_SHOT = 2.0

_LEAD_WEIGHTS = (
    ("close", 3.6),
    ("medium", 4.4),
)
_DEFAULT_WEIGHT = 5.0  # wides and anything unlabeled hold longest


def shot_seconds(
    scenes: list[str], act_seconds: float, clip_max: float = CLIP_MAX
) -> list[float]:
    """per-shot durations by coverage type, filling the act exactly."""
    if not scenes:
        return []
    weights = []
    for scene in scenes:
        lead = scene.split(":", 1)[0].strip().lower()
        weight = _DEFAULT_WEIGHT
        for prefix, value in _LEAD_WEIGHTS:
            if lead.startswith(prefix):
                weight = value
                break
        weights.append(weight)

    scale = act_seconds / sum(weights)
    seconds = [min(clip_max, max(MIN_SHOT, w * scale)) for w in weights]
    # clamping loses or gains time; water-fill it back into unclamped shots
    for _ in range(4):
        deficit = act_seconds - sum(seconds)
        if abs(deficit) < 1e-6:
            break
        room = [i for i, s in enumerate(seconds)
                if (MIN_SHOT < s < clip_max)]
        if not room:
            break
        share = deficit / len(room)
        for i in room:
            seconds[i] = min(clip_max, max(MIN_SHOT, seconds[i] + share))
    return seconds


def beat_spans(
    beats: list[dict], clip_max: float = CLIP_MAX, min_shot: float = MIN_SHOT
) -> list[dict]:
    """one shot span per narration beat, cut-length constraints respected.

    beats are {"text", "start", "end"} in narration order (section-relative
    seconds, gapless). beats too short to hold a cut merge into the next one
    (the act title swallowed by its first sentence); a beat longer than one
    generated clip splits into equal continuation parts, each still anchored
    to the same line. the spans partition the narration exactly, so a cut
    placed at each span's start stays on the words for the whole act.
    """
    if not beats:
        return []
    merged: list[dict] = []
    pending_text: list[str] = []
    pending_start: float | None = None
    for beat in beats:
        start = beat["start"] if pending_start is None else pending_start
        text = " ".join(pending_text + [beat["text"]]).strip()
        if beat["end"] - start < min_shot:
            pending_text = [text]
            pending_start = start
            continue
        merged.append({"text": text, "start": start, "end": beat["end"]})
        pending_text, pending_start = [], None
    if pending_start is not None:
        # a short tail: extend the last span rather than emit an uncuttable one
        if merged:
            merged[-1]["end"] = beats[-1]["end"]
            merged[-1]["text"] = " ".join(
                [merged[-1]["text"]] + pending_text
            ).strip()
        else:
            merged.append({"text": " ".join(pending_text).strip(),
                           "start": pending_start, "end": beats[-1]["end"]})

    spans: list[dict] = []
    for span in merged:
        duration = span["end"] - span["start"]
        parts = max(1, -int(-duration // clip_max))  # ceil
        share = duration / parts
        for k in range(parts):
            spans.append({
                "text": span["text"],
                "start": span["start"] + k * share,
                "seconds": share,
                "part": k + 1,
                "parts": parts,
            })
    return spans
