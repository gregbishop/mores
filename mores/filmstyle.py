"""the film's visual world, resolved by era (phase 10).

the storyboard's style block used to be a bronze-age constant, so year 200
and year 8000 looked identical. now the PLACE and the MEDIUM are the film's
fixed identity — a river valley, painted as weathered fresco — and the
CONTENT comes from the era ladder in [advancement]: an act set in the age of
steam shows smokestacks over the same valley. no era given = the ladder's
ground floor look, which keeps every pre-advancement run rendering exactly
as before.
"""

from __future__ import annotations

from .config import EraCfg

STYLE_MEDIUM = (
    "rendered as weathered fresco painting in terracotta, ochre and living green"
)

# the pre-advancement look, kept verbatim as the default so existing films
# re-render unchanged when no era is named
DEFAULT_WORLD = (
    "an ancient river-valley world of mudbrick settlements, reed-lined "
    "riverbanks, date palms and tamarisk, tended barley plots, reed boats, "
    "robed people, palisades and granaries"
)


def style_world(era: EraCfg | None = None) -> str:
    if era is None:
        return f"{DEFAULT_WORLD}, {STYLE_MEDIUM}"
    return (
        f"a river-valley world in {era.name} — {era.style} — with living "
        f"vegetation along the river, {STYLE_MEDIUM}"
    )


# the image-generation phrasing of the same identity, kept verbatim from the
# pre-advancement keyframe stage so no-era renders are unchanged
KEYFRAME_DEFAULT = (
    "Ancient world chronicle illustration, weathered fresco painting style, "
    "earth tones of terracotta, ochre and umber warmed by living green — "
    "river reeds, date palms, tamarisk, tended barley plots and rooftop "
    "vines where the scene allows, cracked plaster texture, cinematic "
    "composition, soft directional light, no text, no letters, no writing. "
)


def keyframe_style(era: EraCfg | None = None) -> str:
    """rendering guidance that FOLLOWS the scene in the prompt.

    era content must stay subordinate: leading the prompt with the era's
    concrete nouns (houses, granaries, boats) made FLUX paint the era
    instead of the shot — 66 of 168 frames showed a village vista where the
    scene asked for a close-up of hands."""
    if era is None:
        return KEYFRAME_DEFAULT
    # the built world IS the era's — hedged wording ("may appear") let the
    # founding-era mudbrick leak into starfaring acts. earlier ages appear
    # only as deliberate ruins.
    return (
        f" The built world is {era.name}: {era.style}. Structures of "
        f"earlier ages appear only where the scene names ruins or relics. "
        f"Chronicle illustration, weathered fresco painting style, earth "
        f"tones of terracotta, ochre and umber warmed by living green, "
        f"cracked plaster texture, cinematic composition, soft directional "
        f"light, no text, no letters, no writing."
    )


# THE SAGA GENRE (plan 025): cinematic war drama, not documentary. the
# fresco medium was a documentary-genre choice; sagas render as epic film.
SAGA_MEDIUM = (
    " Cinematic epic war-film still: dramatic volumetric light, weather "
    "alive in the frame, mud and smoke and firelight, weathered realistic "
    "detail, rich moody color grade, anamorphic depth. No text, no "
    "letters, no writing anywhere."
)


def saga_keyframe_style(era: EraCfg | None = None) -> str:
    if era is None:
        return SAGA_MEDIUM
    return (
        f" The built world is {era.name}: {era.style}. Structures of "
        f"earlier ages appear only where the scene names ruins or relics."
        f"{SAGA_MEDIUM}"
    )


def saga_closeup_style() -> str:
    return (
        " Cinematic epic war-film still: dramatic volumetric light, "
        "weathered realistic detail, shallow depth of field, rich moody "
        "color grade. No text, no letters, no writing anywhere."
    )


def saga_prompt_beats(style: str, era: EraCfg | None = None) -> str:
    """the saga storyboard voice — the anti-boring law is the whole point:
    the documentary registers demanded static paintable compositions and
    forbade named people, and the films were boring for exactly that."""
    return f"""you are the storyboard artist for an epic war drama set
in {style}.

you are given one act's voice-over narration as numbered lines, each with
the seconds it takes to speak. write exactly one shot per numbered line,
in order. the shot is what the viewer sees WHILE that line is heard — it
DEPICTS the line's moment as drama.

THE LAW OF ENERGY — every shot earns its place:
- something is HAPPENING: motion into frame, a charge, a blade drawn, a
  door forced, rain driving, banners whipping, an embrace breaking.
- conflict is staged in depth: foreground action against background
  consequence — a face in front of a burning gate, a hand on a hilt
  before a waiting army.
- brutal close-ups against vast wides; low angles for power, high for
  ruin. faces at emotional pitch: fury, dread, grief, resolve.
- named characters from the narration appear ON SCREEN and RECUR — declare
  "callback": {{"of": <shot number, 1-based>, "kind": "reframe"}} for the
  same moment recomposed, "kind": "later" for the same person or place
  changed by events. a callback's camera moves closer, never wider. the
  declaration lives ONLY in the callback field, never in scene text.
- FORBIDDEN as a shot's subject: walls, tablets, tally boards, empty
  vistas, monuments — unless the line itself is about remembering.
- battles are FOUGHT: shield lines meeting, gates breached, quarters
  burning, the field after. no text or writing anywhere. {_era_objects_rule(era)}

each shot: "scene" (one dramatic composition, concrete subjects and
light) and "motion" (what MOVES in its seconds — violent verbs welcome,
structures stay rooted; end with "Cinematic.")."""


# for CLOSE-UPS the era tail is dropped entirely: even trailing the scene,
# era nouns (valleys, gantries, rivers) pulled six of seven human-scale
# shots back into vistas. a close-up needs only the medium.
CLOSEUP_STYLE = (
    " Chronicle illustration, weathered fresco painting style, earth tones "
    "of terracotta and ochre warmed by living green, cracked plaster "
    "texture, soft directional light, shallow depth, no text, no letters, "
    "no writing."
)


def _era_objects_rule(era: EraCfg | None) -> str:
    # "no modern objects" was right for the mudbrick constant, but it would
    # fight the era description the moment an act is set in a machine age
    if era is None:
        return "no modern objects."
    return (
        "no objects beyond what this era's description names. ARCHITECTURE "
        f"LAW: the built environment in every shot is this era's — "
        f"{era.style} — and structures of earlier ages appear only when the "
        "scene deliberately shows ruins or relics; never default to the "
        "founding age's huts."
    )


def system_prompt(style: str, era: EraCfg | None = None) -> str:
    return f"""you are the storyboard artist for a history documentary set in
{style}.

you are given one act's voice-over narration and a required number of shots.
write exactly that many shots, in narration order, telling the act's story
visually. each shot has:
- "scene": one static composition a painter could paint — concrete subjects,
  place, light. no text or writing anywhere. {_era_objects_rule(era)}
- "motion": what MOVES during five seconds of that scene — concrete verbs,
  matched to the act's stated visual register. end with "Cinematic."

vary the coverage like a real documentary: wide establishing shots, medium
shots of people doing things, close details (hands, tools, offerings, embers).
stay inside the world described by the narration; never invent named people.
every shot must be paintable on its own.

when a shot RETURNS to an earlier shot's subject — the same place, object or
person seen again — declare it with "callback": {{"of": <that shot's number,
1-based>, "kind": "reframe"}} for the same moment at different coverage, or
"kind": "later" for the same subject changed by time. a callback's camera
can move closer, never wider. the declaration lives ONLY in the shot's
"callback" field — the scene text stays a pure painterly description and
never mentions callbacks."""


def system_prompt_beats(style: str, era: EraCfg | None = None) -> str:
    return f"""you are the storyboard artist for a history documentary set
in {style}.

you are given one act's voice-over narration as numbered lines, each with the
seconds it takes to speak. write exactly one shot per numbered line, in order.
the shot is what the viewer sees WHILE that line is heard, so it must DEPICT
the line: its subjects, actions, numbers and places come from that line, made
concrete in this world. a line about sixteen dead shows the sixteen; a line
about a tally shows the tallying. no generic mood filler.

a line marked "(part K of N)" continues the previous line's moment — keep the
same subject and place, change the coverage (wide to medium to close).

each shot has:
- "scene": one static composition a painter could paint — concrete subjects,
  place, light. no text or writing anywhere. {_era_objects_rule(era)}
- "motion": what MOVES during the shot's seconds — concrete verbs, matched to
  the act's stated visual register. end with "Cinematic."

vary the coverage like a real documentary across the act. stay inside the
world described by the narration; never invent named people. every shot must
be paintable on its own.

when a shot RETURNS to an earlier shot's subject — the same place, object or
person seen again — declare it with "callback": {{"of": <that shot's number,
1-based>, "kind": "reframe"}} for the same moment at different coverage, or
"kind": "later" for the same subject changed by time. a callback's camera
can move closer, never wider. the declaration lives ONLY in the shot's
"callback" field — the scene text stays a pure painterly description and
never mentions callbacks."""
