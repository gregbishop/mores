"""the flavour pass — names and prose over a finished run.

POST HOC ONLY. nothing here is imported by the engine or reachable from a tick;
tests/test_no_llm_in_tick.py enforces that. the pass reads a completed run out
of postgres, generates text, and writes it back.

TWO STAGES, and the order is the whole design:

  stage 1  for each founding lineage, generate a VOICE PROFILE — an invented
           phonology, naming conventions, and a register for describing
           practices. daughter settlements inherit their parent's profile and
           state small deviations, mirroring the sim's own descent structure.
  stage 2  every name and description for that culture is generated WITH its
           profile in context.

without stage 1 the labels are inconsistent slop: each call invents its own
sound-world and nothing sounds like it belongs to anyone.

CACHED AND DETERMINISTIC. every text is keyed to its subject and stored. a
second run fills gaps only — a subject that already has text keeps it forever,
so a chronicle reads the same way twice.

LINEAGE-AWARE. a child variant is generated with its parent's label in context
and an instruction that it should read as a recognisable descendant.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field

from .providers import OutputLimitError, Provider, ProviderError
from .story_selection import _saga_event_weight, _story_event_weight, select_story_events
from .terrain import regions_for

# ---------------------------------------------------------------- schemas

VOICE_SCHEMA = {
    "type": "object",
    "properties": {
        "phonology": {
            "type": "object",
            "properties": {
                "syllable_shapes": {"type": "array", "items": {"type": "string"}},
                # the consonant inventory is asked for separately from the
                # favoured/avoided lists: a thin inventory is what makes every
                # name in a culture a near-anagram of every other one, and that
                # cannot be measured from prose about which sounds are liked.
                "consonants": {"type": "array", "items": {"type": "string"}},
                # vowels are asked for as their own field rather than folded into
                # a single "favoured sounds" list. asked for favoured sounds
                # alongside a consonant inventory, qwen3-32b read the field as
                # "favoured CONSONANTS" — a fair reading — and returned l, m, p, r
                # with no vowels at all, twice, leaving CV shapes unbuildable.
                # favoured_sounds is derived from these two, not chosen.
                "vowels": {"type": "array", "items": {"type": "string"}},
                "avoided_sounds": {"type": "array", "items": {"type": "string"}},
                "minimalist": {"type": "boolean"},
                "feel": {"type": "string"},
            },
            "required": [
                "syllable_shapes", "consonants", "vowels",
                "avoided_sounds", "minimalist", "feel",
            ],
            "additionalProperties": False,
        },
        "naming": {
            "type": "object",
            "properties": {
                "practice_names": {"type": "string"},
                "personal_names": {"type": "string"},
                "conventions": {"type": "array", "items": {"type": "string"}},
                # a stated range of shapes, so a batch has room to vary in
                # length and structure rather than only in spelling
                "name_shape": {
                    "type": "object",
                    "properties": {
                        "words_min": {"type": "integer"},
                        "words_max": {"type": "integer"},
                        "syllables_min": {"type": "integer"},
                        "syllables_max": {"type": "integer"},
                    },
                    "required": ["words_min", "words_max", "syllables_min", "syllables_max"],
                    "additionalProperties": False,
                },
            },
            "required": ["practice_names", "personal_names", "conventions", "name_shape"],
            "additionalProperties": False,
        },
        "register": {"type": "string"},
    },
    "required": ["phonology", "naming", "register"],
    "additionalProperties": False,
}

DEVIATION_SCHEMA = {
    "type": "object",
    "properties": {
        "deviations": {"type": "string"},
        # the drift has to be machine-readable, not only prose. a daughter that
        # takes up a sound its parent refused is drifting exactly as intended,
        # and the obedience check has no way to know that from a paragraph.
        "sounds_taken_up": {"type": "array", "items": {"type": "string"}},
        "sounds_given_up": {"type": "array", "items": {"type": "string"}},
        # a structural consonant does not vanish from a language in a few
        # generations; it softens or shifts. offering a shift gives the model
        # somewhere to put drift that would otherwise be proposed as a deletion
        # the culture cannot survive — and a shift reads better besides.
        "sound_shifts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "string"},
                    "to": {"type": "string"},
                },
                "required": ["from", "to"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "deviations", "sounds_taken_up", "sounds_given_up", "sound_shifts",
    ],
    "additionalProperties": False,
}

MATERIAL_SCHEMA = {
    "type": "object",
    "properties": {
        "dress": {"type": "string"},
        "textiles": {"type": "string"},
        "adornment": {"type": "string"},
        "hair": {"type": "string"},
        "tools": {"type": "string"},
        "vessels": {"type": "string"},
        "dwelling_interior": {"type": "string"},
        "feel": {"type": "string"},
    },
    "required": [
        "dress", "textiles", "adornment", "hair", "tools", "vessels",
        "dwelling_interior", "feel",
    ],
    "additionalProperties": False,
}

MATERIAL_DEVIATION_SCHEMA = {
    "type": "object",
    "properties": {"deviations": {"type": "string"}},
    "required": ["deviations"],
    "additionalProperties": False,
}

DESCRIPTIONS_SCHEMA = {
    "type": "object",
    "properties": {
        "descriptions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "variant_id": {"type": "integer"},
                    "description": {"type": "string"},
                },
                "required": ["variant_id", "description"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["descriptions"],
    "additionalProperties": False,
}

PERSON_CONVENTION_SCHEMA = {
    "type": "object",
    "properties": {
        "person_names": {"type": "string"},
        "person_shape": {
            "type": "object",
            "properties": {
                "words_min": {"type": "integer"},
                "words_max": {"type": "integer"},
                "syllables_min": {"type": "integer"},
                "syllables_max": {"type": "integer"},
            },
            "required": ["words_min", "words_max", "syllables_min", "syllables_max"],
            "additionalProperties": False,
        },
    },
    "required": ["person_names", "person_shape"],
    "additionalProperties": False,
}

FIGURES_SCHEMA = {
    "type": "object",
    "properties": {
        "figures": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "integer"},
                    "name": {"type": "string"},
                },
                "required": ["agent_id", "name"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["figures"],
    "additionalProperties": False,
}

DYNASTIES_SCHEMA = {
    "type": "object",
    "properties": {
        "dynasties": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "line_id": {"type": "integer"},
                    "name": {"type": "string"},
                },
                "required": ["line_id", "name"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["dynasties"],
    "additionalProperties": False,
}

NARRATION_SCHEMA = {
    "type": "object",
    "properties": {
        "narrations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "integer"},
                    "sentence": {"type": "string"},
                },
                "required": ["event_id", "sentence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["narrations"],
    "additionalProperties": False,
}

DOCUMENTARY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "narration": {"type": "string"},
    },
    "required": ["title", "narration"],
    "additionalProperties": False,
}

DOCUMENTARY_STORY_SYSTEM = """you are the writer-narrator of a history
documentary about an invented world, telling one settlement's story from
that world's own records.

you are given an era's recorded events with their proper names resolved.
everything you state must come from them: every name, every number, every
event. within that record you are a storyteller, not a clerk — find the
arc, build tension, let the decisive number land, mark the turning point,
and let the last line breathe.

HARD RULES
- every name and every number you use appears in the facts given, digits
  exactly as written. no invented scenes, speeches, weather, or feelings
  attributed to a named person.
- interpretation is allowed ("the signs had been there for a generation");
  invention is not.
- never compute a percentage, ratio, or total the record does not state,
  and never spell a number out in words — repeat digits exactly as given.
- when a name is given, use it — never "settlement 24" when the record
  calls it by name.
- when the record marks an event PIVOTAL, the section is built around it;
  it may never be glossed over or omitted.
- one flowing voice-over paragraph, 110 to 170 words, readable aloud.
- also give the section a title of at most six words, drawn from the same
  material."""

SAGA_SYSTEM = """you are the writer of an epic war saga set in an invented
world, dramatizing one house's story from that world's own records. this
is a drama, not a documentary: no historian's remove, no ledger recitals.

you are given the era's recorded events with their proper names resolved.
the record is your spine — but you write SCENES: present tense, close to
the ground, short hard sentences. open cold inside a moment. let dread
build. when violence comes, it is fought, not counted — a number lands
only at the instant it hurts, like a blow. betrayal is staged: the oath
sworn, the years of false peace, the knife. you may quote remembered
speech if you mark it as the world's retelling ("the songs say her words
were—", "it is remembered that he swore—"), never as verbatim record.

HARD RULES
- every name and every number you use appears in the facts given, digits
  exactly as written. remembered speech invents WORDS but never events,
  names, or numbers.
- never compute a percentage, ratio, or total the record does not state,
  and never spell a number out in words — repeat digits exactly as given.
- when a name is given, use it — never a bare settlement number.
- the event the record marks PIVOTAL happens ON SCREEN in this section —
  by the midpoint the blow has landed, in concrete action, with its
  number striking exactly then; the back half is consequence. never end
  before it arrives: dread that never lands is a wasted act.
- one voice-over passage, 110 to 170 words, readable aloud with weight.
  PLAIN SPOKEN PROSE: no asterisks, underscores, or any markup — emphasis
  lives in the words themselves, because a narrator reads every character.
- also give the section a title of at most six words, naming this act's
  pivotal matter — a battle, an oath, a betrayal, a name. never
  abstractions like stone, dust, drift, or shifting."""

MYTH_DOC_SYSTEM = """you are writing one section of a documentary about how a
culture in an invented world REMEMBERS one event — the myth, the record, and
the distance between them.

you will be told which movement you are writing:
- movement 1, THE TELLING: retell the culture's remembered version as it is
  given, in a reverent register befitting how they tell it. their memory may
  be wrong; tell it as they believe it, without correction.
- movement 2, THE RECORD: what the world's chronicle actually preserves —
  measured, factual, using only the given names and numbers.
- movement 3, THE DISTANCE: set the two side by side. name what memory kept,
  what it changed, and what it lost. interpretation is allowed; mockery and
  moralising are not. generations of retelling are not lies.

HARD RULES
- every name and number comes from the material given, digits as written.
- never compute figures the material does not state.
- settlements are called by their names as given — never "settlement 23".
- one flowing voice-over paragraph per movement, 90 to 150 words.
- also give the movement a title of at most six words."""

DOCUMENTARY_SYSTEM = """you are writing the voice-over for one section of a
documentary about an invented world, from that world's own chronicle.

you are given the chronicle sentences for a span of years. your narration is a
synthesis of THOSE SENTENCES AND NOTHING ELSE: find the era's throughline —
what changed, what spread, who rose and fell — and tell it as one flowing
voice-over paragraph a narrator could read aloud.

HARD RULES
- one paragraph, 120 to 180 words, plain past tense, readable aloud.
- every name and every number you use must appear in the sentences given.
  never invent a fact, a motive, a speech, or weather; never recompute or
  round a number.
- settlements are numbered, not named — say "settlement 34" plainly.
- practices keep their given names exactly.
- no moralising; nothing is inevitable, tragic, or great.
- also give the section a title of at most six words, drawn from the same
  material.

write like the measured narrator of a good history documentary: engaged with
the pattern, loyal to the record."""

LABELS_SCHEMA = {
    "type": "object",
    "properties": {
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "variant_id": {"type": "integer"},
                    "label": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["variant_id", "label", "note"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["labels"],
    "additionalProperties": False,
}

MAX_NAME_LENGTH = 80


NAME_SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
    "additionalProperties": False,
}

MYTH_BATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "myths": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "required": ["event_id", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["myths"],
    "additionalProperties": False,
}


FESTIVAL_RITE_SCHEMA = {
    "type": "object",
    "properties": {"rite": {"type": "string"}},
    "required": ["rite"],
    "additionalProperties": False,
}

EXONYMS_SCHEMA = {
    "type": "object",
    "properties": {
        "exonyms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "settlement_id": {"type": "integer"},
                    "name": {"type": "string"},
                },
                "required": ["settlement_id", "name"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["exonyms"],
    "additionalProperties": False,
}

# ---------------------------------------------------------------- prompts

NO_REAL_WORLD = (
    "HARD RULE: invent the sounds. no word may be a recognisable word, name, or "
    "morpheme from any real human language — no latin, greek, norse, sanskrit, "
    "hebrew, arabic, chinese, or any modern language, and nothing that merely "
    "respells one. if a reader would recognise it, it is wrong. build every name "
    "from this culture's own phonology and nothing else."
)

VOICE_SYSTEM = f"""you are building the style bible for one invented culture in a
simulated world. it will be held in context for every name that culture ever
produces, so it has to be specific enough to generate from and narrow enough to
stay consistent.

{NO_REAL_WORLD}

the phonology is the load-bearing part. give syllable shapes the culture
actually uses, the consonants and vowels it favours, and the ones it does not
use at all. two cultures with different profiles must produce names nobody
would confuse.

the phonology must be one you can actually write names in. leave at least two
vowels favoured, and never list a sound as avoided and then use it in an example
name — every example you give must be spellable from the favoured sounds alone.
a profile whose own examples break its own rules is useless, because every name
generated from it afterwards will break them too.

it must also be one you can write MANY DIFFERENT names in. give at least eight
usable consonants, more than one syllable shape, and a name_shape range wide
enough that names can differ in length and structure rather than only in
spelling — words_min/words_max within 1 to 3, syllables per word within 1 to 3.
a culture built on five consonants and a single shape produces names that are
all anagrams of each other, which reads as one word repeated rather than as a
language. only set minimalist true if this culture's whole character is a
deliberately spare sound-world, and expect its names to be short and similar.

write the register as guidance for describing this culture's own practices from
the inside — plain and concrete, the way its people would speak of what they
do, not encyclopedic."""

NARRATION_SYSTEM = """you are writing a chronicle of an invented world, one
sentence per recorded event.

each event is a fact the world's own record already holds: a year, what
happened, who was involved, and WHY — a change usually has several causes, and
they are given to you ranked: what is "mainly" so is the reason, what is
"partly" so is worth a clause, what is "slightly" so is worth a word or
nothing.

every number you are given already means something specific and is written
that way. repeat it as given. never turn a count into a percentage, never
attach a unit nobody gave you, and never state a magnitude — say what happened
to how many people.

HARD RULES
- one sentence per event. plain past tense. no preamble, no "in this event".
- use the names given. a practice called `Pritha Klunu Drinu` is called that,
  never "the marriage custom" or a translation of it.
- settlements are numbered, not named — say "settlement 34" plainly.
- never invent a fact. no motives, no speeches, no weather. if the record says
  a custom spread by neighbour contact and migration, say so; do not decide who
  carried it or what they felt.
- do not moralise and do not call anything inevitable, tragic, or great.

write like a record-keeper who has seen a thousand of these, not like a bard."""

MATERIAL_SYSTEM = """describe an artistic interpretation of one invented
culture's material world: what its people wear, hold, cook in, and sit among.
This is a visual design grounded in the supplied record, not new historical facts.

Use the recorded craft tiers and their age context. A craft's seed ancestor is
its origin, not proof that advanced descendants still use only primitive tools.
Apply each age context only to its own craft dimension: advanced buildings do
not raise the recorded toolcraft tier. A tier-zero seed keeps its stated material.
Opaque IDs and invented labels do not describe a substance or technique; never
guess their meaning from their sounds. Use the provided ancestry and age context
to choose compatible physical details. Do not turn a building-material name into
an invented plant, animal or textile.

Food taboos restrict what is eaten. They do not ban pottery, weaving, boats or raw
materials unless the record explicitly says so. Do not invent causal claims,
gender roles, ceremonies, taboos, status rules or named objects. Use ordinary
descriptive English for materials and techniques; no real-world peoples, places
or named cultural styles. Clothing and decoration can vary through colour,
weave, fastening, shape, wear and repair without adding new customs.

Keep each field to one or two short concrete sentences, at most 60 words. Describe
one coherent person and room. No lore, poetic sound effects or explanations of
what a culture must believe. The result must be useful as an image reference."""

LABEL_SYSTEM_TEMPLATE = """you are naming cultural practices in the voice of one
invented culture.

{no_real_world}

THIS CULTURE'S VOICE — every name you produce must sound like it came from here:

phonology
  syllable shapes: {syllable_shapes}
  consonants this culture uses: {consonants}
  favoured sounds: {favoured}
  sounds this culture does not use: {avoided}
  feel: {feel}

how practices are named: {practice_names}
conventions: {conventions}
name shape: {name_shape}
register: {register}
{deviations}

every name must be DISTINCT from every other name in this culture. names that
differ by one letter are the same name. use the full range of the shape above —
vary the number of words and syllables, not only the spelling — so that two
practices are never confusable in a chronicle.

a label is the name of a practice, within the name shape above, as its own
people would say it. it is a name, not a description.

DESCENT MATTERS. each practice below descended from a named parent practice. a
child must read as a recognisable descendant of its parent — the same
sound-world, and usually a visible relationship to the parent's name — while
being clearly its own thing. do not simply repeat the parent's name.

the `note` is one short clause on what visibly changed from the parent. keep it
under twelve words."""


# words that must never appear inside an invented name. the dimension names and
# their seed values are the ones a model actually reaches for — it is told to
# invent, sees "descended from mudbrick", and hands back "Mud-drag brick-layer".
# a few common english building blocks catch the rest.
_LEAKS = {
    "stone", "fire", "earth", "wood", "water", "sky", "blood", "bone", "salt",
    "build", "builder", "layer", "weave", "stack", "bond", "craft", "rite",
    "way", "path", "song", "dance", "feast", "grave", "house", "home",
    "mud", "brick", "clay", "reed", "turf", "beam", "wall", "roof", "hearth",
    "burial", "marriage", "kin", "greeting", "food", "deity", "god",
    # short common verbs and nouns that read as english the instant you see them
    # in a name. these were caught only by the system dictionary until the
    # dictionary branch was raised to 5 letters; at 4 they would now escape, and
    # every one of them is a leak this pass has actually produced.
    "rise", "flow", "bend", "turn", "fall", "rest", "bind", "hold", "keep",
    "walk", "wake", "burn", "grow", "seed", "root", "leaf", "star", "moon",
    "sun", "rain", "wind", "snow", "gift", "oath", "vow", "name", "word",
    "hand", "head", "heart", "eye", "born", "dead", "life", "soul",
}


# the built-in list only ever catches words someone thought of. a real
# dictionary catches the ones nobody predicted — "Tevaron Rise", "Tevoron Flow",
# "Kavorin Turn" all passed the hand-written list and are plainly english.
#
# this over-rejects sometimes: web2 carries 233k entries including obscure ones,
# so an invented name occasionally collides ("Krag-grom" trips on "krag"). that
# is the right side to err on — a false positive costs one retry, while a missed
# leak is cached and stays in the chronicle forever.
_DICTIONARY_PATHS = ("/usr/share/dict/words", "/usr/dict/words")
_dictionary: set[str] | None = None


def english_words() -> set[str]:
    """the system dictionary, if this machine has one. cached."""
    global _dictionary
    if _dictionary is not None:
        return _dictionary
    words: set[str] = set()
    for path in _DICTIONARY_PATHS:
        try:
            with open(path) as handle:
                words = {
                    line.strip().lower() for line in handle
                    # short words are where invented syllables collide with real
                    # ones ("ka", "tev", "sen"); only flag substantial words
                    if len(line.strip()) >= 4 and line.strip().isalpha()
                }
            break
        except OSError:
            continue
    _dictionary = words
    return words


def leaked_words(label: str, forbidden: set[str]) -> list[str]:
    """real-world words a supposedly invented name is leaking.

    the prompt says invent the sounds; a weaker model says it will and then
    hands back the source word with a hyphen on it. prompts are not enforcement.
    """
    import re

    dictionary = english_words()

    found = []
    for token in re.split(r"[^a-z]+", label.lower()):
        if len(token) < 3:
            continue
        if token in forbidden or token in _LEAKS:
            found.append(token)
            continue
        # a compound like "mudbrick" is split by the model into parts that are
        # not themselves seed values; catch the pieces too
        if len(token) >= 4 and any(
            token in word or word in token for word in forbidden if len(word) >= 4
        ):
            found.append(token)
            continue
        # the system dictionary applies only from 5 letters up. web2 carries 233k
        # entries including proper nouns and rare loanwords, and at 4 letters an
        # invented syllable hits one about as often as not: gemma-3-27b lost ten
        # of sixteen names to `lura`, `tula`, `sura`, `tara`, `sima` and `Rita`,
        # none of which any reader would recognise as english. the curated list
        # and the world's own vocabulary above stay strict at any length, so the
        # short words that DO read as english are still caught.
        if len(token) >= 5 and token in dictionary:
            found.append(token)
    return sorted(set(found))


def sounds_in(entries: list[str]) -> set[str]:
    """the letters a phonology entry is actually talking about.

    profiles state sounds in whatever shape the model felt like: bare letters
    ("b", "th"), slashed ipa ("/p/, /t/"), or a sentence ("No L or R sounds are
    used"). all three have to yield the same letters or the check silently
    passes everything.
    """
    import re

    found: set[str] = set()
    for entry in entries:
        text = entry.lower()
        found.update(m.group(1) for m in re.finditer(r"/([a-z]{1,3})/", text))
        found.update(m.group(1) for m in re.finditer(r"['\"]([a-z]{1,3})['\"]", text))
        for token in re.split(r"[^a-z]+", text):
            if 1 <= len(token) <= 2 and token not in _SOUND_STOPWORDS:
                found.add(token)
    return {f for f in found if f}


# words that look like sounds but are prose
_SOUND_STOPWORDS = {
    "no", "or", "in", "is", "as", "at", "of", "to", "it", "we", "do", "be",
    "an", "on", "so", "if", "by", "up", "us", "me", "my", "he", "ye",
}


@dataclass
class ProfileFit:
    """how well a name obeys the voice profile it was generated under."""

    label: str
    used_avoided: list[str] = field(default_factory=list)

    @property
    def obedient(self) -> bool:
        return not self.used_avoided


def profile_fit(label: str, phonology: dict) -> ProfileFit:
    """a name can pass the dictionary and still ignore the voice entirely.

    the dictionary guard only catches real words. a model that invents freely
    but ignores the profile produces names that are individually fine and
    collectively meaningless — no culture sounds like anything. the profile
    names sounds it does NOT use, so a name using them is measurably wrong.
    """
    import re

    avoided = sounds_in(phonology.get("avoided_sounds", []) or [])
    favoured = sounds_in(phonology.get("favoured_sounds", []) or [])
    # a sound claimed as both is a contradictory profile, not a violation
    avoided -= favoured
    body = re.sub(r"[^a-z]", "", label.lower())
    used = sorted({sound for sound in avoided if sound and sound in body})
    return ProfileFit(label=label, used_avoided=used)


def _drifted_phonology(parent: dict, drift: dict) -> dict:
    """the parent's phonology with the daughter's stated sound-drift applied.

    a daughter inherits its parent's voice and then moves. if that movement lives
    only in a prose paragraph, every check downstream still measures the daughter
    against its parent and reads legitimate drift as disobedience — which would
    punish the exact behaviour the two-stage design exists to produce.
    """
    taken = sounds_in(drift.get("sounds_taken_up", []) or [])
    given = sounds_in(drift.get("sounds_given_up", []) or [])
    # a sound cannot be both picked up and dropped; the prose is ambiguous, so
    # trust neither and leave it as the parent had it
    both = taken & given
    taken -= both
    given -= both

    def without(entries, dropped):
        # entries keep their original wording where the drift does not touch them —
        # a profile may state its sounds as bare letters, as /ipa/, or as a
        # sentence, and flattening every entry to letters would coarsen what the
        # naming prompt shows its reader.
        #
        # an entry the drift DOES touch has to be rewritten rather than merely
        # kept-or-dropped. models routinely put a whole inventory in one string
        # ("k, t, p, m, n, l, r, i, e, o"), and an all-or-nothing rule can never
        # remove one sound from that — the drift then cancels itself silently,
        # because profile_fit lets favoured override avoided.
        kept = []
        for entry in entries or []:
            parsed = sounds_in([entry])
            if not parsed or not (parsed & dropped):
                kept.append(entry)
                continue
            kept.extend(sorted(parsed - dropped))
        return kept

    favoured = without(parent.get("favoured_sounds"), given) + sorted(taken)
    # profile_fit subtracts favoured from avoided, so a taken-up sound landing in
    # favoured lifts the parent's prohibition even when it was stated as prose
    avoided = without(parent.get("avoided_sounds"), taken) + sorted(given)
    return {**parent, "avoided_sounds": avoided, "favoured_sounds": favoured}


def profile_contradictions(voice: dict) -> list[str]:
    """the example names a profile gives for itself, that its own rules forbid.

    stage 2 is asked to satisfy the phonology stage 1 wrote. when stage 1 declares
    it never uses `o` and then illustrates itself with `thok-th`, that request is
    incoherent before a single name is generated — and the resulting failure
    surfaces as stage 2 disobedience, which points at the wrong stage entirely.
    """
    phonology = voice.get("phonology") or {}
    offences = []
    for example in specimen_names(voice.get("naming") or {}):
        fit = profile_fit(example, phonology)
        if not fit.obedient:
            offences.append(f'{example} uses {", ".join(fit.used_avoided)}')
    return offences


# english contractions look exactly like these cultures' names — an apostrophe
# with letters either side — and would otherwise be read as specimens
_CONTRACTIONS = {
    "don't", "doesn't", "didn't", "isn't", "wasn't", "aren't", "weren't",
    "can't", "won't", "shouldn't", "wouldn't", "couldn't", "hasn't", "haven't",
    "hadn't", "it's", "that's", "there's", "here's", "what's", "let's", "we're",
    "they're", "you're", "i'm", "he's", "she's", "we've", "they've", "i've",
    "you've", "we'll", "they'll", "i'll", "you'll", "o'clock",
}


def specimen_names(naming: dict) -> list[str]:
    """the culture's own example names, however the model chose to present them.

    models write specimens three ways and the extractor has to catch all three:
    hyphenated compounds, a list after "for example:", and — the one that was
    missed — names in quotes inside ordinary prose. gemma-3-27b wrote "We name
    the weaving 'K'tapa'", and reading only the first two forms found `s` as
    structural while missing `k`, which is what let three settlements propose
    dropping the consonant every one of their names is built on.
    """
    found: list[str] = []
    for value in (naming or {}).values():
        if isinstance(value, dict):
            continue
        # each field is read on its own. joining them first lets a "for example:"
        # in practice_names swallow the whole of conventions, and prose from an
        # unrelated field gets audited as though it were a name.
        text = (
            " ".join(value) if isinstance(value, list) else str(value or "")
        ).lower().replace("’", "'")

        found += re.findall(r"[a-z]+(?:-[a-z]+)+", text)
        for marker in re.finditer(r"\b(?:for example|e\.g\.|such as)[:,]?\s*", text):
            found += re.findall(r"[a-z']+", text[marker.end():])
        # a word with an apostrophe inside it — the glottal stop these cultures use
        found += re.findall(r"\b[a-z]+'[a-z]+\b", text)

    vocabulary = set(english_words())
    specimens = []
    for raw in dict.fromkeys(found):
        name = raw.strip("'")
        bare = name.replace("-", "").replace("'", "")
        if len(bare) < 4 or raw in _CONTRACTIONS or bare in vocabulary:
            continue
        specimens.append(name)
    return specimens


def structural_sounds(voice: dict, threshold: float = 0.25) -> set[str]:
    """consonants this culture's own example names are built on.

    settlements 11, 21 and 33 each proposed giving up `k` — in cultures whose
    every example name was `T'luka`, `K'tapa`, `R'tika`. that is not a drift the
    naming model failed to honour, it is a drift no language performs: a
    structural consonant softens or shifts over generations, it does not
    disappear. measuring which sounds are structural lets the deletion be
    refused where it is impossible and allowed where the culture can route
    around it — `pr` gave way to `kl` cleanly because `pr` was one cluster among
    ten, not the spine of the syllable.

    the threshold is measured, not guessed. across the 60 profiles of run 1:

        0.50 -> 0.1 structural, 10.0 droppable   misses the k that broke the run
        0.35 -> 0.5 structural,  9.6 droppable   still misses it
        0.25 -> 1.4 structural,  8.8 droppable   catches it, drift stays possible
        0.20 -> 1.9 structural,  8.2 droppable   flags 9 of 10 for the worst case

    0.25 is the loosest value that catches the real failure, and it leaves nearly
    nine consonants a daughter may still give up.
    """
    specimens = specimen_names(voice.get("naming") or {})
    if not specimens:
        return set()

    inventory = sounds_in(voice.get("phonology", {}).get("consonants") or [])
    structural = set()
    for sound in inventory:
        if not sound:
            continue
        hits = sum(1 for name in specimens if sound in name)
        if hits >= max(2, len(specimens) * threshold):
            structural.add(sound)
    return structural


def _titlecase(label: str) -> str:
    """capitalise each word, leaving the rest of the spelling alone.

    str.title() would lowercase the tail of every word and split on apostrophes,
    turning `tupa'lita` into `Tupa'Lita`; these names use apostrophes as glottal
    stops inside a word, not as word breaks.
    """
    return " ".join(w[:1].upper() + w[1:] for w in (label or "").split())


def derive_favoured(phonology: dict) -> dict:
    """favoured_sounds is the inventory, not a separate judgement call.

    everything downstream — the naming prompt, profile_fit's favoured-beats-
    avoided subtraction, the daughter drift — reads favoured_sounds. letting the
    model populate it too invited a profile whose favoured list disagreed with
    its own inventory; deriving it removes the disagreement entirely.
    """
    favoured = list(phonology.get("consonants") or []) + list(phonology.get("vowels") or [])
    return {**phonology, "favoured_sounds": favoured}


def profile_deficiencies(voice: dict, min_consonants: int) -> list[str]:
    """the ways a profile is too thin to generate a language's worth of names.

    a contradiction makes names impossible; thinness makes them all the SAME.
    qwen3-14b's line-0 profile had eight sounds total and one syllable shape,
    and produced `Zemt`, `Zemt`, `Zemt`, `Kemz`, `Kemz` for five distinct
    practices — collisions are what over-obedience to a narrow phonology looks
    like, so the narrowness is the thing worth catching.
    """
    phonology = voice.get("phonology") or {}
    naming = voice.get("naming") or {}
    problems = []

    if not phonology.get("minimalist"):
        consonants = sounds_in(phonology.get("consonants", []) or [])
        # vowels are not consonants; a list padded with them is still thin
        consonants -= set("aeiou")
        if len(consonants) < min_consonants:
            problems.append(
                f"only {len(consonants)} usable consonants "
                f"({', '.join(sorted(consonants)) or 'none listed'}); "
                f"at least {min_consonants} are needed unless the culture is "
                f"explicitly minimalist"
            )
        if len(phonology.get("syllable_shapes") or []) < 2:
            problems.append("only one syllable shape, so every name has one rhythm")

    # the naming prompt renders favoured_sounds, not the consonant inventory, so
    # a profile can pass a consonant count and still hand stage 2 nothing but
    # vowels. that is what produced `?eai` — the model was told its sounds were
    # a, e, i and named a practice with exactly those.
    favoured = sounds_in(phonology.get("favoured_sounds", []) or [])
    favoured_consonants = favoured - set("aeiou")
    favoured_vowels = sounds_in(phonology.get("vowels", []) or []) or (favoured & set("aeiou"))
    if len(favoured_consonants) < 4:
        problems.append(
            f"favoured_sounds contains only {len(favoured_consonants)} consonants "
            f"({', '.join(sorted(favoured_consonants)) or 'none'}) — stage 2 names "
            f"from this list, so a vowel-only one produces vowel-only names"
        )
    # and the mirror of that: asked for consonants, qwen3-32b returned l, m, p, r
    # and no vowels at all, leaving syllable shapes like CV unbuildable. it then
    # returned an empty string for every name in the run.
    if len(favoured_vowels) < 2:
        problems.append(
            f"favoured_sounds contains only {len(favoured_vowels)} vowels "
            f"({', '.join(sorted(favoured_vowels)) or 'none'}) — names need vowels "
            f"to be pronounceable at all"
        )

    # a required field the model left empty is a hole in the naming prompt, and
    # it renders as a blank line rather than as an error
    for field_name in ("practice_names", "personal_names"):
        if not str(naming.get(field_name) or "").strip():
            problems.append(f"{field_name} is empty, so stage 2 is told nothing about it")
    if not [c for c in (naming.get("conventions") or []) if str(c).strip()]:
        problems.append("conventions is empty, so that line of the prompt is blank")

    shape = naming.get("name_shape") or {}
    if not shape:
        problems.append("no name_shape given, so names have no stated range to vary in")
    else:
        span = (
            shape.get("words_max", 0) - shape.get("words_min", 0)
            + shape.get("syllables_max", 0) - shape.get("syllables_min", 0)
        )
        if span < 1:
            problems.append(
                "name_shape pins every name to one exact length, leaving nothing "
                "to differentiate two names but their spelling"
            )
    return problems


def trait_similarity(a: dict, b: dict) -> float:
    """how alike two culture snapshots are: equal values over the key union.

    the jsonb_each idiom from queries/trait-cooccurrence.sql, in python — the
    same measure, so what the renaming stage calls drift and what the queries
    call drift can never disagree.
    """
    keys = set(a) | set(b)
    if not keys:
        return 1.0
    same = sum(1 for k in keys if k in a and k in b and a[k] == b[k])
    return same / len(keys)


def rename_points(
    series: list[tuple[int, dict]], threshold: float, cap: int
) -> list[tuple[int, dict, dict]]:
    """the census years at which a settlement has drifted far enough from the
    culture it was last named under to rename itself.

    the base resets at every rename — drift is measured against the snapshot
    at the LAST naming, never the founding — and the cap keeps a volatile
    settlement from renaming every census (decision 2026-08-18). returns
    (year, the culture it was named under, the culture now) per rename.
    """
    if not series:
        return []
    points: list[tuple[int, dict, dict]] = []
    base = series[0][1]
    for year, traits in series[1:]:
        if len(points) >= cap:
            break
        if trait_similarity(traits, base) < threshold:
            points.append((year, base, traits))
            base = traits
    return points


def _fingerprint(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ store


def myth_tier(
    event_year: int,
    portrait_year: int,
    horizon_years: int,
    deep_years: int,
) -> str:
    age = max(0, portrait_year - event_year)
    if age <= horizon_years:
        return "accurate"
    if age <= deep_years:
        return "drifted"
    return "mythologized"


class FlavorStore:
    """everything the pass reads and writes. plain sql, no orm."""

    def __init__(self, conn) -> None:
        self.conn = conn

    # -- reads ---------------------------------------------------------

    def run_exists(self, run_id: int) -> bool:
        with self.conn.cursor() as cur:
            cur.execute("select 1 from run where id = %s", (run_id,))
            return cur.fetchone() is not None

    def latest_run(self) -> int | None:
        with self.conn.cursor() as cur:
            cur.execute("select id from run order by started_at desc limit 1")
            row = cur.fetchone()
        return row[0] if row else None

    def settlements(self, run_id: int) -> list[dict]:
        """every settlement, with its parent, ordered so parents come first."""
        with self.conn.cursor() as cur:
            cur.execute(
                "select id, parent_id, founded, x, y from settlement "
                "where run_id = %s order by founded, id",
                (run_id,),
            )
            return [
                {"id": r[0], "parent": r[1], "founded": r[2], "x": r[3], "y": r[4]}
                for r in cur.fetchall()
            ]

    def variants(self, run_id: int, min_peak: int) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                select dimension, variant_id, label, parent_id, born_year, born_in,
                       peak_holders, is_seed
                  from trait_variant
                 where run_id = %s and (is_seed or peak_holders >= %s)
                 order by dimension, variant_id
                """,
                (run_id, min_peak),
            )
            return [
                {
                    "dimension": r[0], "id": r[1], "label": r[2], "parent": r[3],
                    "born": r[4], "born_in": r[5], "peak": r[6], "is_seed": r[7],
                }
                for r in cur.fetchall()
            ]

    def existing_voices(self, run_id: int) -> dict[int, dict]:
        with self.conn.cursor() as cur:
            cur.execute(
                "select settlement_id, lineage_id, parent_id, phonology, naming, "
                "register, deviations from voice_profile where run_id = %s",
                (run_id,),
            )
            return {
                r[0]: {
                    "settlement": r[0], "lineage": r[1], "parent": r[2],
                    "phonology": r[3], "naming": r[4], "register": r[5],
                    "deviations": r[6],
                }
                for r in cur.fetchall()
            }

    def existing_texts(self, run_id: int, kind: str) -> dict[str, str]:
        with self.conn.cursor() as cur:
            cur.execute(
                "select subject, text from flavor_text where run_id = %s and kind = %s",
                (run_id, kind),
            )
            return dict(cur.fetchall())

    def narrated_events_for(
        self, run_id: int, settlements: set[int] | None = None
    ) -> list[dict]:
        rows = self.conn.execute(
            "select ne.id, ne.year, ne.type, ne.settlement_id, ne.other_id, "
            "ne.participants, ft.subject, ft.text "
            "from flavor_text ft join narrative_event ne "
            "on ne.run_id=ft.run_id and ft.subject='event:' || ne.id::text "
            "where ft.run_id=%s and ft.kind='event_narration' "
            "order by ne.year, ne.id",
            (run_id,),
        ).fetchall()
        candidates = []
        for row in rows:
            event_id, year, type_, settlement_id, other_id, participants, subject, text = row
            involved = set(participants or ())
            if not involved:
                involved = {
                    sid for sid in (settlement_id, other_id) if sid is not None
                }
            for remembering in sorted(involved):
                if settlements is not None and remembering not in settlements:
                    continue
                candidates.append({
                    "id": event_id,
                    "year": year,
                    "type": type_,
                    "settlement": remembering,
                    "source_subject": subject,
                    "true_text": text,
                })
        return candidates

    def chronicle_events(
        self, run_id: int, from_year: int, to_year: int, per_type: int
    ) -> list[dict]:
        """the events a chronicle of these years would actually mention.

        the same selection the chronicle query uses, so what gets narrated and
        what gets printed can never drift apart.
        """
        from . import queries

        sql = queries.load("chronicle")
        with self.conn.cursor() as cur:
            cur.execute(sql, {
                "run_id": run_id, "from_year": from_year,
                "to_year": to_year, "per_type": per_type,
            })
            columns = [d.name for d in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]

    def dominant_traits(self, run_id: int, settlement: int, year: int) -> dict:
        """what this settlement practised at its latest census by `year`.

        the material profile is grounded in this rather than invented freely: a
        people who build in turf and refuse fish cannot own the same things as
        one that builds in fieldstone and refuses grain.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "select year from culture_census where run_id = %s and settlement_id = %s "
                "and year <= %s order by year desc limit 1",
                (run_id, settlement, year),
            )
            row = cur.fetchone()
            if row is None:
                return {}
            nearest = row[0]
            cur.execute(
                """
                select c.dimension,
                       coalesce(v.label, c.value) as value,
                       c.holders
                  from culture_census c
                  left join trait_variant v
                    on v.run_id = c.run_id and v.dimension = c.dimension
                   and c.value like '%%#%%'
                   and v.variant_id = nullif(split_part(c.value, '#', 2), '')::int
                 where c.run_id = %s and c.settlement_id = %s and c.year = %s
                 order by c.holders desc, c.dimension, c.value
                """,
                (run_id, settlement, nearest),
            )
            out = {"_year": nearest}
            for dimension, value, holders in cur.fetchall():
                out.setdefault(dimension, (value, holders))
            return out

    def lineage_grounding(self, run_id: int, settlements: list[int], year: int) -> dict:
        """the material facts a whole founding line shares, by majority vote."""
        from collections import Counter

        settlements = [r[0] for r in self.conn.execute(
            "select id from settlement where run_id=%s and id=any(%s) "
            "and founded<=%s and (extinct is null or extinct>%s) order by id",
            (run_id, settlements, year, year),
        ).fetchall()]
        tally: dict[str, Counter] = {}
        for settlement in settlements:
            for dimension, pair in self.dominant_traits(run_id, settlement, year).items():
                if dimension.startswith("_"):
                    continue
                tally.setdefault(dimension, Counter())[pair[0]] += 1
        grounding = {d: c.most_common(1)[0][0] for d, c in tally.items() if c}
        grounding.update(_year=year, _settlements=settlements)
        painted = regions_for(self.conn, run_id)
        kinds = sorted({
            painted[settlement]["kind"]
            for settlement in settlements
            if settlement in painted
        })
        if kinds:
            grounding["_regions"] = kinds
        return grounding

    def material_grounding(self, run_id: int, settlements: list[int], year: int) -> dict:
        """Resolve opaque craft names to recorded ancestry and earned-age context."""
        grounding = self.lineage_grounding(run_id, settlements, year)
        record = self.conn.execute("select config from run where id=%s", (run_id,)).fetchone()[0]
        eras = record.get("advancement.eras", [])
        crafts = {}
        for dimension, label in grounding.items():
            if dimension.startswith("_"):
                continue
            variant = self.conn.execute(
                "select variant_id,tier from trait_variant where run_id=%s "
                "and dimension=%s and label=%s and born_year<=%s and tier is not null "
                "order by born_year desc,variant_id limit 1", (run_id, dimension, label, year),
            ).fetchone()
            if variant is None:
                continue
            variant_id, tier = variant
            ancestor = self.conn.execute("""with recursive ancestors as (
                select variant_id,label,parent_id,is_seed,0 as depth from trait_variant
                where run_id=%s and dimension=%s and variant_id=%s
                union all
                select v.variant_id,v.label,v.parent_id,v.is_seed,a.depth+1
                from ancestors a join trait_variant v on v.variant_id=a.parent_id
                where v.run_id=%s and v.dimension=%s and a.depth<256)
                select label from ancestors where is_seed limit 1""",
                (run_id, dimension, variant_id, run_id, dimension)).fetchone()
            craft = {"label": label, "variant_id": variant_id, "tier": tier,
                     "seed_ancestor": ancestor[0] if ancestor else None}
            if 0 <= tier < len(eras):
                craft["age_context"] = {"name": eras[tier]["name"]}
            crafts[dimension] = craft
        grounding["_craft"] = crafts
        if crafts:
            shared_tier = min(craft["tier"] for craft in crafts.values())
            if 0 <= shared_tier < len(eras):
                grounding["_shared_age"] = eras[shared_tier]
        return grounding

    def subjugation_intervals(self, run_id: int) -> list[dict]:
        """periods a settlement spent under a conqueror, rebuilt from the log.

        the record never stores an interval directly. every settlement_freed
        event self-describes one — [year - years_held, year], held by
        detail.held_by — and any conquest that falls inside no such interval
        and after the settlement's last freeing was never undone: it runs to
        the settlement's death or the end of the record (open=True). conquests
        landing while a place is already held are re-conquests, collapsed to
        one occupation held at the end by whoever took it last.
        """
        with self.conn.cursor() as cur:
            cur.execute("select last_year from run where id = %s", (run_id,))
            last_year = cur.fetchone()[0]
            cur.execute(
                "select id, extinct from settlement where run_id = %s", (run_id,)
            )
            extinct = dict(cur.fetchall())
            cur.execute(
                "select year, type, settlement_id, other_id, detail "
                "  from narrative_event "
                " where run_id = %s "
                "   and type in ('settlement_conquered', 'settlement_freed') "
                " order by settlement_id, year, id",
                (run_id,),
            )
            events = cur.fetchall()

        by_settlement: dict[int, list[tuple]] = {}
        for year, type_, settlement, other, detail in events:
            by_settlement.setdefault(settlement, []).append(
                (year, type_, other, detail or {})
            )

        intervals: list[dict] = []
        for settlement, its in sorted(by_settlement.items()):
            closed = []
            last_freed = None
            for year, type_, other, detail in its:
                if type_ != "settlement_freed":
                    continue
                held = int(detail.get("years_held") or 0)
                closed.append({
                    "settlement": settlement,
                    "conqueror": detail.get("held_by", other),
                    "from_year": year - held, "to_year": year, "open": False,
                })
                last_freed = year
            unresolved = [
                (year, other) for year, type_, other, detail in its
                if type_ == "settlement_conquered"
                and (last_freed is None or year > last_freed)
                and not any(c["from_year"] <= year <= c["to_year"] for c in closed)
            ]
            if unresolved:
                closed.append({
                    "settlement": settlement,
                    # the latest re-conquest is who holds it at the end
                    "conqueror": unresolved[-1][1],
                    "from_year": unresolved[0][0],
                    "to_year": extinct.get(settlement) or last_year,
                    "open": True,
                })
            intervals.extend(sorted(closed, key=lambda c: c["from_year"]))
        return intervals

    def snapshot_series(self, run_id: int, settlement: int) -> list[tuple[int, dict]]:
        """(census_year, traits) for one settlement, year ascending."""
        with self.conn.cursor() as cur:
            cur.execute(
                "select year, traits from culture_snapshot "
                "where run_id = %s and settlement_id = %s order by year",
                (run_id, settlement),
            )
            return [(r[0], r[1]) for r in cur.fetchall()]

    def neighbor_map(
        self, run_id: int, settlements: list[dict], radius: float
    ) -> dict[int, set[int]]:
        """lineage root -> the settlements that line has reason to speak of.

        anywhere within euclidean `radius` of any member, plus anywhere that
        shares a conquest or freeing with a member — a war is an introduction —
        minus the line's own members. line-level on purpose: a founding line
        shares one mouth, and 8 lines times their neighbours is a few hundred
        names where all settlement pairs would be thousands.
        """
        by_id = {s["id"]: s for s in settlements}
        members: dict[int, set[int]] = {}
        for sid in by_id:
            members.setdefault(FlavorPass.lineage_of(by_id, sid), set()).add(sid)

        with self.conn.cursor() as cur:
            cur.execute(
                "select settlement_id, other_id from narrative_event "
                "where run_id = %s "
                "and type in ('settlement_conquered', 'settlement_freed')",
                (run_id,),
            )
            war_pairs = [
                (a, b) for a, b in cur.fetchall() if a in by_id and b in by_id
            ]

        reach: dict[int, set[int]] = {}
        for root, own in members.items():
            found: set[int] = set()
            for member in own:
                mx, my = by_id[member]["x"], by_id[member]["y"]
                for sid, s in by_id.items():
                    if (s["x"] - mx) ** 2 + (s["y"] - my) ** 2 <= radius ** 2:
                        found.add(sid)
            for a, b in war_pairs:
                if a in own:
                    found.add(b)
                if b in own:
                    found.add(a)
            reach[root] = found - own
        return reach

    def festival_candidates(self, run_id: int, per_line: int) -> dict[int, list[dict]]:
        """Strong events per line, rotating types before repeating one type."""
        settlements = {s["id"]: s for s in self.settlements(run_id)}
        types = (
            "settlement_founded", "settlement_conquered", "trait_majority_gained"
        )
        with self.conn.cursor() as cur:
            cur.execute(
                "select id, year, type, settlement_id, other_id, dimension, "
                "to_value, magnitude, detail from narrative_event "
                "where run_id=%s and type=any(%s) order by year, id",
                (run_id, list(types)),
            )
            rows = cur.fetchall()

        grouped: dict[int, dict[str, list[dict]]] = {}
        for row in rows:
            event = {
                "id": row[0], "year": row[1], "type": row[2],
                "settlement_id": row[3], "other_id": row[4],
                "dimension": row[5], "to_value": row[6],
                "magnitude": row[7], "detail": row[8] or {},
            }
            owner = event["other_id"] if event["type"] == "settlement_conquered" \
                else event["settlement_id"]
            if owner not in settlements:
                continue
            root = FlavorPass.lineage_of(settlements, owner)
            grouped.setdefault(root, {}).setdefault(event["type"], []).append(event)

        selected: dict[int, list[dict]] = {}
        for root, by_type in grouped.items():
            for events in by_type.values():
                events.sort(key=lambda e: (
                    -(e["magnitude"] if e["magnitude"] is not None else 0),
                    e["year"], e["id"],
                ))
            chosen: list[dict] = []
            depth = 0
            while len(chosen) < per_line:
                added = False
                for type_ in types:
                    events = by_type.get(type_, [])
                    if depth < len(events):
                        chosen.append(events[depth])
                        added = True
                        if len(chosen) == per_line:
                            break
                if not added:
                    break
                depth += 1
            selected[root] = chosen
        return selected

    def figures_with_kin(self, run_id: int, min_events: int, kin_events: int) -> list[dict]:
        """the cast, on an asymmetric bar.

        a founder earns a name by leading `min_events`; a descendant of someone
        already named earns one at `kin_events`, which is how a dynasty actually
        works — visibility is inherited more cheaply than it is won. a single
        global threshold either produces a phone book or produces families two
        deep, because both parent AND child have to clear it independently.

        expansion runs to closure, so a line can reach as far as the kin data
        supports rather than stopping at one generation.
        """
        everyone = {p["agent"]: p for p in self.figures(run_id, kin_events)}
        qualified = {a for a, p in everyone.items() if p["led"] >= min_events}
        kin = self.kin_of(run_id, set(everyone))

        children: dict[int, list[int]] = {}
        for agent, (mother, father) in kin.items():
            for other in (mother, father):
                if other is not None:
                    children.setdefault(other, []).append(agent)
                    children.setdefault(agent, []).append(other)

        frontier = list(qualified)
        while frontier:
            agent = frontier.pop()
            for other in children.get(agent, ()):
                if other in everyone and other not in qualified:
                    qualified.add(other)
                    frontier.append(other)
        return [everyone[a] for a in sorted(
            qualified, key=lambda a: (-everyone[a]["led"], a)
        )]

    def figures(self, run_id: int, min_events: int) -> list[dict]:
        """agents who LED narratable events, often enough to be worth a name.

        rank 1 only, and a floor on how often: the run has 10,663 distinct
        principals, which is a phone book, not a cast. leading ten events is the
        difference between someone the record kept returning to and someone who
        stood near one.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                """
                select p.agent_id,
                       mode() within group (order by p.settlement_id) as settlement,
                       count(*) as led,
                       round(max(p.standing)::numeric, 3) as standing,
                       min(e.year) as first_year,
                       max(e.year) as last_year
                  from narrative_principal p
                  join narrative_event e
                    on e.run_id = p.run_id and e.id = p.event_id
                 where p.run_id = %s and p.rank = 1
                 group by p.agent_id
                having count(*) >= %s
                 order by count(*) desc, p.agent_id
                """,
                (run_id, min_events),
            )
            return [
                {"agent": r[0], "settlement": r[1], "led": r[2],
                 "standing": float(r[3]), "first_year": r[4], "last_year": r[5]}
                for r in cur.fetchall()
            ]

    def kin_of(self, run_id: int, agents: set[int]) -> dict[int, tuple]:
        """(mother, father) for each agent, from the birth record."""
        if not agents:
            return {}
        with self.conn.cursor() as cur:
            cur.execute(
                "select agent_id, mother_id, father_id from life_event "
                "where run_id = %s and kind = 'birth' and agent_id = any(%s)",
                (run_id, list(agents)),
            )
            return {r[0]: (r[1], r[2]) for r in cur.fetchall()}

    def settlement_events(
        self, run_id: int, settlement: int, from_year: int, to_year: int
    ) -> list[dict]:
        """everything one settlement was mixed up in inside a window, with ids.

        settlement-story.sql tells the same story for reading; the documentary
        story stage needs event ids (for principals) and a year window, so it
        carries its own scoping here.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                """
                select e.id, e.year, e.type, e.settlement_id, e.other_id,
                       e.dimension, e.from_value, e.to_value, e.detail,
                       coalesce((select jsonb_object_agg(c.cause, c.weight)
                                   from narrative_cause c
                                  where c.event_id = e.id),
                                '{}'::jsonb) as causes
                  from narrative_event e
                 where e.run_id = %s
                   and e.participants @> array[%s::integer]
                   and e.year between %s and %s
                 order by e.year, e.id
                """,
                (run_id, settlement, from_year, to_year),
            )
            columns = [d.name for d in cur.description]
            return [dict(zip(columns, row)) for row in cur.fetchall()]

    def era_timeline(self, run_id: int, settlement: int) -> list[tuple[int, str]]:
        """(year, era name) transitions for one settlement, oldest first.

        the narration script reads this so its words modernize with the
        ages — the Ancient's first cut described a starfaring society in
        founding-age language because the writer never saw the eras."""
        with self.conn.cursor() as cur:
            cur.execute(
                """select year, detail->>'era' from settlement_event
                    where run_id = %s and settlement_id = %s
                      and kind in ('era_entered', 'era_lost')
                    order by year""",
                (run_id, settlement),
            )
            return [(int(y), e) for y, e in cur.fetchall() if e]

    def settlement_names_through(self, run_id: int) -> dict[int, list[tuple[int, str]]]:
        """settlement id -> [(as_of_year, name)], sorted; the base name is year 0."""
        out: dict[int, list[tuple[int, str]]] = {}
        for subject, text in self.existing_texts(run_id, "settlement_name").items():
            body = subject.split(":", 1)[1]
            if "@" in body:
                sid, year = body.split("@")
                out.setdefault(int(sid), []).append((int(year), text))
            else:
                out.setdefault(int(body), []).append((0, text))
        for names in out.values():
            names.sort()
        return out

    def myth_candidates(self, run_id: int, limit: int = 12) -> list[dict]:
        """the juiciest remembered events: most-drifted memory of heaviest events."""
        with self.conn.cursor() as cur:
            cur.execute(
                """
                select f.subject, f.settlement_id, f.detail, e.year, e.type,
                       coalesce((e.detail ->> 'killed')::numeric, 0)
                       + coalesce((e.detail ->> 'tribute')::numeric, 0) as weight
                  from flavor_text f
                  join narrative_event e
                    on e.run_id = f.run_id
                   and e.id = (f.detail ->> 'true_event_id')::int
                 where f.run_id = %s and f.kind = 'myth'
                 order by (case f.detail ->> 'tier'
                           when 'mythologized' then 2
                           when 'drifted' then 1 else 0 end) desc,
                          weight desc
                 limit %s
                """,
                (run_id, limit),
            )
            return [
                {"subject": subject, "settlement": settlement, "detail": detail,
                 "year": year, "type": type_, "weight": float(weight)}
                for subject, settlement, detail, year, type_, weight in cur.fetchall()
            ]

    def principals_of(self, run_id: int, event_ids: list[int]) -> dict[int, list[int]]:
        """event_id -> the agents recorded on it, best-standing first."""
        if not event_ids:
            return {}
        with self.conn.cursor() as cur:
            cur.execute(
                "select event_id, agent_id from narrative_principal "
                "where run_id = %s and event_id = any(%s) order by event_id, rank",
                (run_id, event_ids),
            )
            out: dict[int, list[int]] = {}
            for event_id, agent in cur.fetchall():
                out.setdefault(event_id, []).append(agent)
            return out

    def amend_naming(self, run_id: int, settlements: list[int], patch: dict) -> None:
        """merge into a stored profile's naming without regenerating the voice.

        the 60 profiles are the world's whole sound-world and cost real time to
        produce; adding a person-name convention must not throw them away.
        """
        with self.conn.cursor() as cur:
            cur.execute(
                "update voice_profile set naming = naming || %s::jsonb "
                "where run_id = %s and settlement_id = any(%s)",
                (json.dumps(patch), run_id, settlements),
            )
        self.conn.commit()

    def coverage(self, run_id: int) -> dict:
        with self.conn.cursor() as cur:
            cur.execute("select count(*) from settlement where run_id = %s", (run_id,))
            settlements = cur.fetchone()[0]
            cur.execute("select count(*) from voice_profile where run_id = %s", (run_id,))
            voices = cur.fetchone()[0]
            cur.execute(
                "select count(*) from trait_variant where run_id = %s and not is_seed",
                (run_id,),
            )
            minted = cur.fetchone()[0]
            cur.execute(
                "select count(*) from flavor_text where run_id = %s and kind = 'variant_label'",
                (run_id,),
            )
            labelled = cur.fetchone()[0]
            cur.execute(
                "select kind, count(*) from flavor_text where run_id = %s "
                "and kind in ('line_name', 'settlement_name', 'exonym', "
                "'imposed_name', 'festival') group by kind",
                (run_id,),
            )
            names = dict(cur.fetchall())
        return {
            "settlements": settlements, "voices": voices,
            "minted_variants": minted, "labelled_variants": labelled,
            "names": {
                kind: names.get(kind, 0)
                for kind in (
                    "line_name", "settlement_name", "exonym", "imposed_name",
                    "festival",
                )
            },
        }

    # -- writes --------------------------------------------------------

    def save_voice(self, run_id: int, voice: dict, model: str, prompt_sha: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                insert into voice_profile (run_id, settlement_id, lineage_id, parent_id,
                                           phonology, naming, register, deviations,
                                           model, prompt_sha)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (run_id, settlement_id) do nothing
                """,
                (
                    run_id, voice["settlement"], voice["lineage"], voice["parent"],
                    json.dumps(voice["phonology"]), json.dumps(voice["naming"]),
                    voice["register"], voice.get("deviations"), model, prompt_sha,
                ),
            )
        self.conn.commit()

    def save_text(
        self, run_id: int, kind: str, subject: str, text: str,
        detail: dict, settlement: int | None, model: str, prompt_sha: str,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                insert into flavor_text (run_id, kind, subject, text, detail,
                                         settlement_id, model, prompt_sha)
                values (%s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (run_id, kind, subject) do nothing
                """,
                (run_id, kind, subject, text, json.dumps(detail), settlement, model, prompt_sha),
            )
        self.conn.commit()

    def review_materials(self, run_id: int, review: dict) -> int:
        """Apply an explicit field review without losing the original generation."""
        import hashlib
        if not isinstance(review.get("reason"), str) or not review["reason"].strip():
            raise ValueError("a material review requires a reason")
        profiles = review.get("profiles")
        if not isinstance(profiles, dict) or not profiles:
            raise ValueError("a material review requires profiles")
        with self.conn.transaction():
            for subject, change in profiles.items():
                updates = change.get("updates", {})
                if (not updates or set(updates) - set(MATERIAL_SCHEMA["required"])
                        or any(not isinstance(v, str) or not v.strip() for v in updates.values())):
                    raise ValueError("review only named material-description fields")
                row = self.conn.execute("select detail from flavor_text where run_id=%s "
                    "and kind='material_profile' and subject=%s for update", (run_id, subject)).fetchone()
                if row is None or hashlib.sha256(json.dumps(row[0], sort_keys=True).encode()).hexdigest() != change.get("expected_sha"):
                    raise ValueError("material profile changed since this review was prepared")
                old = row[0]
                detail = {**old, **updates, "review": {
                    "reason": review["reason"], "source_sha": change["expected_sha"],
                    "original_fields": {key: old.get(key) for key in updates},
                    "previous_review": old.get("review"),
                }}
                self.conn.execute("update flavor_text set text=%s,detail=%s where run_id=%s "
                    "and kind='material_profile' and subject=%s", (detail["feel"], json.dumps(detail), run_id, subject))
        self.conn.commit()
        return len(profiles)

    def forget(self, run_id: int, settlements: set[int] | None) -> dict:
        """drop cached text so it regenerates.

        the cache is what makes the pass deterministic, which also means a bad
        name is permanent until something deliberately removes it. changing the
        model is exactly that case.
        """
        counts = {}
        with self.conn.cursor() as cur:
            if settlements is None:
                cur.execute("delete from voice_profile where run_id = %s", (run_id,))
                counts["voices"] = cur.rowcount
                cur.execute(
                    "delete from flavor_text where run_id = %s and kind = 'variant_label'",
                    (run_id,),
                )
                counts["labels"] = cur.rowcount
                cur.execute(
                    "update public.trait_variant set label = dimension || '#' || variant_id "
                    "where run_id = %s and not is_seed",
                    (run_id,),
                )
                counts["reverted"] = cur.rowcount
            else:
                ids = list(settlements)
                cur.execute(
                    "delete from voice_profile where run_id = %s and settlement_id = any(%s)",
                    (run_id, ids),
                )
                counts["voices"] = cur.rowcount
                cur.execute(
                    "delete from flavor_text where run_id = %s and kind = 'variant_label' "
                    "and settlement_id = any(%s)",
                    (run_id, ids),
                )
                counts["labels"] = cur.rowcount
                cur.execute(
                    "update public.trait_variant set label = dimension || '#' || variant_id "
                    "where run_id = %s and not is_seed and born_in = any(%s)",
                    (run_id, ids),
                )
                counts["reverted"] = cur.rowcount
        self.conn.commit()
        return counts

    def forget_kinds(
        self, run_id: int, kinds: list[str], settlements: set[int] | None
    ) -> dict:
        """drop cached names of the given kinds so a new model can regenerate.

        forgetting a settlement's endonym CASCADES to the exonyms and imposed
        names aimed at it: their prompts quoted the forgotten name, so keeping
        them would preserve garbles of a word that no longer exists.
        """
        counts: dict[str, int] = {}
        ids = None if settlements is None else list(settlements)
        with self.conn.cursor() as cur:
            for kind in kinds:
                if ids is None:
                    cur.execute(
                        "delete from flavor_text where run_id = %s and kind = %s",
                        (run_id, kind),
                    )
                else:
                    cur.execute(
                        "delete from flavor_text where run_id = %s and kind = %s "
                        "and settlement_id = any(%s)",
                        (run_id, kind, ids),
                    )
                counts[kind] = cur.rowcount
            if "settlement_name" in kinds:
                for kind, target_key in (
                    ("exonym", "target"), ("imposed_name", "settlement")
                ):
                    if ids is None:
                        cur.execute(
                            "delete from flavor_text where run_id = %s and kind = %s",
                            (run_id, kind),
                        )
                    else:
                        cur.execute(
                            "delete from flavor_text where run_id = %s and kind = %s "
                            f"and (detail ->> '{target_key}')::int = any(%s)",
                            (run_id, kind, ids),
                        )
                    counts[f"{kind} (cascade)"] = cur.rowcount
        self.conn.commit()
        return counts

    def apply_variant_label(self, run_id: int, dimension: str, variant_id: int, label: str) -> None:
        """write the name through onto the variant, replacing the opaque id."""
        with self.conn.cursor() as cur:
            cur.execute(
                "update public.trait_variant set label = %s "
                "where run_id = %s and dimension = %s and variant_id = %s",
                (label, run_id, dimension, variant_id),
            )
        self.conn.commit()


# ------------------------------------------------------------------ plan


@dataclass
class Plan:
    """what the pass would generate, and roughly what it would cost."""

    voices_full: int = 0
    voices_derived: int = 0
    label_batches: int = 0
    labels: int = 0
    already_done: dict = field(default_factory=dict)
    est_input_tokens: int = 0
    est_output_tokens: int = 0

    @property
    def calls(self) -> int:
        return self.voices_full + self.voices_derived + self.label_batches

    @property
    def texts(self) -> int:
        return self.voices_full + self.voices_derived + self.labels

    def cost(self, input_per_mtok: float, output_per_mtok: float) -> float:
        return (
            self.est_input_tokens / 1_000_000 * input_per_mtok
            + self.est_output_tokens / 1_000_000 * output_per_mtok
        )


# ------------------------------------------------------------- the pass


class FlavorPass:
    def __init__(self, cfg, store: FlavorStore, provider: Provider) -> None:
        self.cfg = cfg
        self.store = store
        self.provider = provider
        self.f = cfg.flavor
        self._voices: dict[int, dict] = {}
        self._leak_note = ""
        self._collision_note = ""
        # every name spent in this run, normalised; seeded from the cache so a
        # second session cannot re-issue a name the first one already used
        self._used: set[str] = set()
        # per-lineage list of names already issued, fed back into the prompt so
        # the model can avoid a collision rather than be corrected after one
        self._taken: dict[int, list[str]] = {}
        # agent_id -> generated name, and event_id -> its recorded agents. the
        # narration allowlist admits exactly the figures on the event it narrates
        self._figures: dict[int, str] = {}
        self._event_principals: dict[int, list[int]] = {}
        # names that broke the invented-sounds rule twice and were dropped
        self.rejected: list[dict] = []
        self.festival_rejections: list[dict] = []
        self.myth_rejections: list[dict] = []
        # names that passed the dictionary but ignored the voice profile
        self.disobedient: list[dict] = []
        # variants that ended the run with no name at all — the model never
        # answered for them and no guard rejected them
        self.unnamed: list[dict] = []
        # variants whose whole batch was abandoned for ignoring its voice
        self.failed: list[dict] = []
        self.stats = {
            "calls": 0, "seconds": 0.0, "latencies": [],
            "leaked": 0, "retried_batches": 0, "dropped": 0,
            "contradictory_profiles": 0, "collided": 0, "unchanged": 0,
            "distant_renames": 0, "fallback_shifts": 0,
            "blank": 0, "oversized": 0, "unanswered": 0,
            "festival_faults": 0,
            "myth_faults": 0,
            "second_sweep": 0, "batches_abandoned": 0,
            "narration_faults": 0, "narrations_templated": 0,
            "drift_deletions_refused": 0,
            "input_tokens": 0, "output_tokens": 0,
        }

    # -- lineage -------------------------------------------------------

    @staticmethod
    def lineage_of(settlements: dict[int, dict], settlement: int) -> int:
        """walk the founding chain back to the root settlement."""
        cursor = settlement
        guard = 0
        while guard < 4096:
            parent = settlements.get(cursor, {}).get("parent")
            if parent is None or parent < 0 or parent not in settlements:
                return cursor
            cursor = parent
            guard += 1
        return cursor

    # -- planning ------------------------------------------------------

    def scoped(self, run_id: int, lineage: int | None) -> dict[int, dict]:
        """settlements in one founding line, or all of them.

        the review loop — look at one lineage before committing to the
        whole world — needs this to be a first-class scope, not a manual edit.
        """
        settlements = {s["id"]: s for s in self.store.settlements(run_id)}
        if lineage is None:
            return settlements
        return {
            sid: s for sid, s in settlements.items()
            if self.lineage_of(settlements, sid) == lineage
        }

    def plan(self, run_id: int, lineage: int | None = None) -> Plan:
        settlements = self.scoped(run_id, lineage)
        voices = self.store.existing_voices(run_id)
        labelled = self.store.existing_texts(run_id, "variant_label")
        variants = [
            v for v in self.store.variants(run_id, self.f.min_peak_holders)
            if not v["is_seed"]
        ]

        plan = Plan()
        for sid, s in settlements.items():
            if sid in voices:
                continue
            if s["parent"] is None or s["parent"] < 0:
                plan.voices_full += 1
            else:
                plan.voices_derived += 1

        if lineage is not None:
            variants = [v for v in variants if v["born_in"] in settlements]
        pending = [v for v in variants if f"variant:{v['dimension']}:{v['id']}" not in labelled]
        plan.labels = len(pending)
        grouped = self._group(pending, settlements)
        plan.label_batches = sum(
            (len(items) + self.f.batch_size - 1) // self.f.batch_size
            for items in grouped.values()
        )
        plan.already_done = {
            "voices": len(voices),
            "labels": len(labelled),
        }

        # rough: a voice call carries a short system prompt and returns a
        # profile; a label batch carries the profile plus one line per variant
        plan.est_input_tokens = (
            plan.voices_full * 700
            + plan.voices_derived * 900
            + plan.label_batches * (600 + self.f.batch_size * 40)
        )
        plan.est_output_tokens = (
            plan.voices_full * 500
            + plan.voices_derived * 150
            + plan.labels * 45
        )
        return plan

    def _group(self, variants: list[dict], settlements: dict[int, dict]) -> dict[tuple, list[dict]]:
        """batch by (LINEAGE, dimension) so one profile serves a whole call.

        grouping by settlement instead fragments the work almost completely —
        60 settlements x 7 dimensions is 420 possible groups for a few hundred
        variants, so nearly every batch holds one item and the pass makes one
        request per label. a founding line shares one voice, so the line is the
        right unit; a daughter's drift is carried per-variant in the prompt
        rather than by splitting the batch.
        """
        grouped: dict[tuple, list[dict]] = {}
        for v in variants:
            born = v["born_in"] if v["born_in"] is not None and v["born_in"] >= 0 else None
            settlement = born if born in settlements else self._any_root(settlements)
            lineage = (
                self.lineage_of(settlements, settlement)
                if settlement is not None else None
            )
            v = {**v, "born_settlement": settlement}
            grouped.setdefault((lineage, v["dimension"]), []).append(v)
        return grouped

    @staticmethod
    def _any_root(settlements: dict[int, dict]) -> int | None:
        for sid, s in settlements.items():
            if s["parent"] is None or s["parent"] < 0:
                return sid
        return next(iter(settlements), None)

    # -- stage 1: voices -----------------------------------------------

    def generate_voices(self, run_id: int, on_progress=None, lineage: int | None = None) -> dict[int, dict]:
        settlements = self.scoped(run_id, lineage)
        voices = self.store.existing_voices(run_id)

        # parents before children, so a daughter can inherit a real profile
        order = sorted(settlements.values(), key=lambda s: (s["founded"], s["id"]))
        for s in order:
            if s["id"] in voices:
                continue
            lineage = self.lineage_of(settlements, s["id"])
            parent = s["parent"] if s["parent"] is not None and s["parent"] >= 0 else None
            if parent is None or parent not in voices:
                voice = self._full_voice(run_id, s["id"], lineage)
            else:
                voice = self._derived_voice(run_id, s["id"], lineage, voices[parent])
            voices[s["id"]] = voice
            if on_progress:
                on_progress(voice)
        return voices

    def _full_voice(self, run_id: int, settlement: int, lineage: int) -> dict:
        # the numeric requirements go in the USER prompt, not the system prose.
        # buried in the style guidance they were followed about half the time —
        # qwen3-32b returned four consonants twice running, then ten every time
        # once the same requirement was stated here as a checked list.
        prompt = (
            f"build the style bible for the people of settlement {settlement}, one of "
            "the founding settlements of this world. they have no relation to any "
            "other culture — invent their sound-world from nothing."
            "\n\nREQUIREMENTS, all of which are checked before this is accepted:\n"
            f"- consonants: at least {self.f.min_consonants + 2} distinct usable "
            "consonants. this is a hard minimum — a culture with fewer cannot name "
            "hundreds of practices without repeating itself. set minimalist true "
            "only if a deliberately spare sound-world IS this culture's character.\n"
            "- vowels: at least two. names are spelled from consonants AND "
            "vowels, and shapes like CV cannot be built without them.\n"
            "- practice_names and personal_names: real sentences, never empty.\n"
            "- syllable_shapes: at least two different shapes.\n"
            "- name_shape: a real range, not one fixed length.\n"
            "- every example name you give must be spellable from the favoured "
            "sounds alone."
        )
        # a profile that breaks its own rules cannot be satisfied, and one too
        # thin to vary in produces the same name repeatedly. both are worth
        # another attempt — the model has committed to nothing yet.
        def faults(v):
            return (
                [f"contradiction: {o}" for o in profile_contradictions(v)]
                + [f"too thin: {o}" for o in profile_deficiencies(v, self.f.min_consonants)]
            )

        # RESAMPLE, do not argue. appending the fault list to an already-long
        # prompt made the next answer WORSE on both local models tested: qwen3-32b
        # answered a clean prompt correctly 3 times out of 3, and answered the
        # same prompt plus "your previous attempt was unusable: ..." with an
        # entirely empty profile — no consonants, no vowels, no naming prose.
        # negative feedback is not free, and a fresh sample costs the same call.
        sha = _fingerprint(VOICE_SYSTEM, prompt)
        voice, offences = None, []
        for attempt in range(self.f.voice_attempts):
            result = self._timed(VOICE_SYSTEM, prompt, VOICE_SCHEMA).data
            candidate = {
                "settlement": settlement, "lineage": lineage, "parent": None,
                "phonology": derive_favoured(result["phonology"]),
                "naming": result["naming"],
                "register": result["register"], "deviations": None,
            }
            offences = faults(candidate)
            if not offences:
                voice = candidate
                break
            self.stats["contradictory_profiles"] += 1
            voice = candidate

        if offences:
            raise ProviderError(
                f"settlement {settlement}'s voice profile was unusable on all "
                f"{self.f.voice_attempts} attempts ({'; '.join(offences[:5])}). the "
                "model is writing a phonology it cannot itself write varied names "
                "in, so the names generated under it will contradict it or repeat "
                "each other. nothing was written — this is a stage 1 failure, not a "
                "naming failure."
            )

        self.store.save_voice(run_id, voice, self.provider.model, sha)
        return voice

    def _derived_voice(self, run_id: int, settlement: int, lineage: int, parent: dict) -> dict:
        spine = structural_sounds(parent)
        spine_rule = ""
        if spine:
            spine_rule = (
                f"\n\nSTRUCTURAL SOUNDS: {', '.join(sorted(spine))}. this culture's "
                "own names are built on these. a language does not lose a sound "
                "like that in a few generations — it softens or shifts. do NOT put "
                "any of them in `sounds_given_up`; put them in `sound_shifts` "
                "instead, as from/to pairs (k -> kh, p -> f, s -> sh). only sounds "
                "the culture can do without belong in `sounds_given_up`."
            )
        prompt = (
            f"settlement {settlement} was founded by a party who walked out of "
            f"settlement {parent['settlement']}, carrying its customs with them. its "
            "voice is its parent's voice with SMALL, STATED drift — a shifted "
            "vowel, a softened consonant, one changed naming habit. state the drift "
            "in two or three sentences. it must still be obviously the same family "
            "of speech.\n\nalso state the drift as sounds: `sounds_taken_up` are "
            "sounds the parent refused that this settlement now uses, "
            "`sounds_given_up` are sounds the parent used that this settlement has "
            "dropped entirely, `sound_shifts` are sounds that changed into another "
            "sound. all three may be empty, and all must agree with your prose."
            + spine_rule
            + "\n\nthe parent's voice:\n"
            + json.dumps(
                {"phonology": parent["phonology"], "naming": parent["naming"],
                 "register": parent["register"]},
                indent=2,
            )
        )
        sha = _fingerprint(VOICE_SYSTEM, prompt)
        result = self._timed(VOICE_SYSTEM, prompt, DEVIATION_SCHEMA).data

        # the prompt asks; this enforces. a refused deletion becomes a shift so
        # the drift survives as narrative rather than being silently discarded.
        given = sounds_in(result.get("sounds_given_up") or [])
        impossible = sorted(given & spine)
        if impossible:
            self.stats["drift_deletions_refused"] += len(impossible)
            result = {
                **result,
                "sounds_given_up": [
                    s for s in (result.get("sounds_given_up") or [])
                    if not (sounds_in([s]) and sounds_in([s]) <= spine)
                ],
            }
        shifts = [
            f"{s.get('from')} -> {s.get('to')}"
            for s in (result.get("sound_shifts") or [])
            if s.get("from") and s.get("to")
        ]
        deviations = result["deviations"]
        if shifts:
            deviations = f"{deviations} sound shifts: {'; '.join(shifts)}."
        if impossible:
            deviations = (
                f"{deviations} ({', '.join(impossible)} softened rather than "
                f"disappearing — the names are built on it.)"
            )

        voice = {
            "settlement": settlement, "lineage": lineage, "parent": parent["settlement"],
            # inherits the parent's naming and register wholesale; the phonology
            # carries the stated drift, so the sounds this settlement now uses are
            # the ones both the naming prompt and the obedience check see.
            # shifts are deliberately NOT enforced: a k -> kh shift still contains
            # k, so forbidding k would reject the very spelling it asks for.
            "phonology": _drifted_phonology(parent["phonology"], result),
            "naming": parent["naming"],
            "register": parent["register"], "deviations": deviations,
        }
        self.store.save_voice(run_id, voice, self.provider.model, sha)
        return voice

    # -- stage 2: variant labels ---------------------------------------

    def generate_labels(
        self, run_id: int, voices: dict[int, dict], on_progress=None,
        lineage: int | None = None,
    ) -> int:
        settlements = self.scoped(run_id, lineage)
        every = self.store.variants(run_id, self.f.min_peak_holders)
        known = {(v["dimension"], v["id"]): v["label"] for v in every}
        done = self.store.existing_texts(run_id, "variant_label")
        for subject, text in done.items():
            _, dimension, variant = subject.split(":", 2)
            known[(dimension, int(variant))] = text

        pending = [
            v for v in every
            if not v["is_seed"] and f"variant:{v['dimension']}:{v['id']}" not in done
            and (lineage is None or v["born_in"] in settlements)
        ]
        # shallow ancestors first: a child's prompt must carry a NAMED parent,
        # so the parent has to have been generated already
        depth = self._depths(every)
        pending.sort(key=lambda v: (depth[(v["dimension"], v["id"])], v["id"]))

        self._voices = voices
        # a name spent in an earlier batch — or an earlier session, which is why
        # this reads the cache and not just this run's output — is not available
        # again. seeds count: a minted variant must not take a configured name.
        self._used = {
            self._name_key(v["label"]) for v in every
            if v["label"] and "#" not in v["label"]
        }
        self._used |= {self._name_key(text) for text in done.values()}
        self._used.discard("")

        # and the per-lineage list the prompt quotes back. seeded from the cache
        # so a resumed run avoids names an earlier session already spent, rather
        # than proposing them and being corrected.
        self._taken = {}
        by_key = {(v["dimension"], v["id"]): v for v in every}
        for subject, text in done.items():
            _, dimension, variant = subject.split(":", 2)
            v = by_key.get((dimension, int(variant)))
            if v is None or v["born_in"] not in settlements:
                continue
            root = self.lineage_of(settlements, v["born_in"])
            self._taken.setdefault(root, []).append(text)
        # and every name any OTHER stage ever spent: labels regenerated after a
        # forget must not take a word a settlement, line or figure already wears
        self._seed_used(run_id)

        written = 0
        for batch in self._batches(pending, settlements):
            voice = voices.get(batch["voice"]) or next(iter(voices.values()), None)
            if voice is None:
                raise ProviderError("no voice profile available — run stage 1 first")
            labels = self._label_batch(batch, voice, known)
            # counted off the RAW answer, before any guard drops anything: a
            # variant the model never mentioned is unnamed for a different reason
            # than one whose name was rejected, and measuring it after the guards
            # would blame them for the model's omission.
            answered = {item.get("variant_id") for item in labels}
            self.stats["unanswered"] += sum(
                1 for v in batch["items"] if v["id"] not in answered
            )

            labels = self._reject_leaks(batch, voice, known, labels)
            labels = self._reject_collisions(batch, voice, known, labels)
            # a batch that ignores its settlement's voice is dropped, not fatal.
            # one incoherent culture out of sixty should not cost the other
            # fifty-nine their names — but the variants it covered are recorded
            # as failures with the violation quoted, never silently skipped.
            try:
                labels = self._check_obedience(batch, voice, labels)
            except ProviderError as exc:
                self.stats["batches_abandoned"] += 1
                for v in batch["items"]:
                    self.failed.append({
                        "dimension": batch["dimension"], "id": v["id"],
                        "peak": v["peak"], "settlement": v.get("born_settlement"),
                        "why": str(exc).split(".")[0],
                    })
                continue
            for item in labels:
                key = (batch["dimension"], item["variant_id"])
                if key not in known:
                    continue
                # labels are names too: every other kind runs the length
                # gauntlet, but this path saved straight to the cache —
                # run 6 kept 256 agglutinated monsters up to 143 characters.
                # an oversized label is a recorded failure that stays
                # pending for the next pass, never a cached name.
                if len(item["label"]) > MAX_NAME_LENGTH:
                    self.stats["oversized"] += 1
                    source = next(
                        (v for v in batch["items"] if v["id"] == item["variant_id"]),
                        {},
                    )
                    self.failed.append({
                        "dimension": batch["dimension"],
                        "id": item["variant_id"],
                        "peak": source.get("peak", 0),
                        "settlement": source.get("born_settlement"),
                        "why": (f"label ran {len(item['label'])} characters "
                                f"(cap {MAX_NAME_LENGTH})"),
                    })
                    continue
                known[key] = item["label"]
                self.store.save_text(
                    run_id, "variant_label",
                    f"variant:{batch['dimension']}:{item['variant_id']}",
                    item["label"], {"note": item.get("note", "")},
                    batch["voice"], self.provider.model, batch["sha"],
                )
                self.store.apply_variant_label(
                    run_id, batch["dimension"], item["variant_id"], item["label"]
                )
                written += 1
                if on_progress:
                    on_progress(batch["dimension"], item)

        # NOTHING GOES SILENTLY MISSING. a variant the model omitted from its
        # answer is not caught by any guard — no leak, no collision, no blank —
        # and the run simply ends with fewer names than it planned. one more
        # sweep picks up omissions and transient failures; whatever is still
        # unnamed after it is recorded and reported as a failure, not lost.
        still = [
            v for v in pending
            if f"variant:{v['dimension']}:{v['id']}" not in self.store.existing_texts(
                run_id, "variant_label"
            )
        ]
        if still:
            self.stats["second_sweep"] = len(still)
            for batch in self._batches(still, settlements):
                voice = voices.get(batch["voice"]) or next(iter(voices.values()), None)
                if voice is None:
                    break
                try:
                    labels = self._label_batch(batch, voice, known)
                    labels = self._reject_leaks(batch, voice, known, labels)
                    labels = self._reject_collisions(batch, voice, known, labels)
                    labels = self._check_obedience(batch, voice, labels)
                except ProviderError:
                    continue
                for item in labels:
                    key = (batch["dimension"], item["variant_id"])
                    if key not in known:
                        continue
                    known[key] = item["label"]
                    self.store.save_text(
                        run_id, "variant_label",
                        f"variant:{batch['dimension']}:{item['variant_id']}",
                        item["label"], {"note": item.get("note", "")},
                        batch["voice"], self.provider.model, batch["sha"],
                    )
                    self.store.apply_variant_label(
                        run_id, batch["dimension"], item["variant_id"], item["label"]
                    )
                    written += 1
                    if on_progress:
                        on_progress(batch["dimension"], item)

        covered = self.store.existing_texts(run_id, "variant_label")
        self.unnamed = [
            {"dimension": v["dimension"], "id": v["id"], "peak": v["peak"]}
            for v in pending
            if f"variant:{v['dimension']}:{v['id']}" not in covered
        ]
        return written

    @staticmethod
    def _depths(variants: list[dict]) -> dict[tuple, int]:
        by_key = {(v["dimension"], v["id"]): v for v in variants}
        depth: dict[tuple, int] = {}

        def walk(key, guard=0):
            if key in depth:
                return depth[key]
            v = by_key.get(key)
            if v is None or v["parent"] is None or guard > 4096:
                depth[key] = 0
                return 0
            depth[key] = 1 + walk((v["dimension"], v["parent"]), guard + 1)
            return depth[key]

        for key in by_key:
            walk(key)
        return depth

    def _batches(self, pending: list[dict], settlements: dict[int, dict]):
        grouped = self._group(pending, settlements)
        size = self.f.batch_size
        for (voice, dimension), items in grouped.items():
            for i in range(0, len(items), size):
                chunk = items[i : i + size]
                yield {
                    "voice": voice, "dimension": dimension, "items": chunk,
                    "sha": _fingerprint(dimension, str(voice), str([c["id"] for c in chunk])),
                }

    def _forbidden_words(self) -> set[str]:
        """every dimension name and seed value in this world, as bare words."""
        import re

        words = {
            "river", "valley", "coast", "shore", "upland", "hill", "forest",
            "wood", "marsh", "fen", "plain",
        }
        for dim in self.cfg.traits.dimensions:
            for text in (dim.name, *dim.values):
                words.update(t for t in re.split(r"[^a-z]+", text.lower()) if len(t) >= 3)
        return words

    def _reject_leaks(self, batch, voice, known, labels: list[dict]) -> list[dict]:
        """re-ask for any name that smuggled a real word in, then drop the rest.

        one retry, not a loop: a model that leaks twice on the same batch is not
        going to stop, and silently keeping the leak would put "Mud-drag
        brick-layer" in the chronicle forever — the cache makes bad output
        permanent, so it has to be caught before it is written.
        """
        forbidden = self._forbidden_words()
        clean, dirty = [], []
        for item in labels:
            leaks = leaked_words(item.get("label", ""), forbidden)
            (dirty if leaks else clean).append((item, leaks))

        self.stats["leaked"] += len(dirty)
        if not dirty:
            return [item for item, _ in clean]

        self.stats["retried_batches"] += 1
        wanted = {item["variant_id"] for item, _ in dirty}
        retry_batch = {
            **batch,
            "items": [v for v in batch["items"] if v["id"] in wanted],
        }
        offences = "; ".join(
            f"\"{item['label']}\" leaked {', '.join(leaks)}" for item, leaks in dirty
        )
        # naming the rejected word is not enough on its own: gemma-3-27b returned
        # `samin'tula` three times running, each retry re-deriving the same name
        # from the same opening. forcing a different FIRST SYLLABLE moves it off
        # that root instead of letting it circle the same one.
        starts = sorted({
            re.sub(r"[^a-z]", "", item.get("label", "").lower())[:3]
            for item, _ in dirty
            if re.sub(r"[^a-z]", "", item.get("label", "").lower())
        })
        self._leak_note = (
            "YOUR PREVIOUS ATTEMPT BROKE THE HARD RULE. these names contained real "
            f"english words: {offences}. a name must be built only from this "
            "culture's invented sounds — no english word may appear inside it, "
            "hyphenated or otherwise.\n"
            "name them again, and START EACH ONE DIFFERENTLY: do not begin any "
            f"replacement with {', '.join(starts)}. a rejected name rebuilt from "
            "the same opening syllable tends to land on the same word again."
        )
        try:
            retried = self._label_batch(retry_batch, voice, known)
        finally:
            self._leak_note = ""

        for item in retried:
            leaks = leaked_words(item.get("label", ""), forbidden)
            if not leaks:
                clean.append((item, leaks))
            else:
                self.rejected.append({"label": item.get("label", ""), "leaked": leaks})
        named = {item["variant_id"] for item, _ in clean}
        for item, leaks in dirty:
            if item["variant_id"] not in named:
                self.rejected.append({"label": item.get("label", ""), "leaked": leaks})
                self.stats["dropped"] += 1
        return [item for item, _ in clean]

    @staticmethod
    def _name_key(label: str) -> str:
        """two names that differ only in case or punctuation are one name."""
        return re.sub(r"[^a-z0-9]", "", (label or "").lower())

    # every flavor_text kind whose text is a NAME. prose kinds are not names
    # and never enter the collision pool.
    _NAME_KINDS = (
        "figure_name", "dynasty_name", "line_name", "settlement_name",
        "exonym", "imposed_name", "festival",
    )

    def _seed_used(self, run_id: int) -> None:
        """fold every name any stage ever spent into the collision guard.

        each naming stage used to seed only its own kind, so whichever ran
        second could mint a word the first had already spent — figure naming
        and place naming must never issue the same name regardless of order.
        also rebuilds the per-lineage spent lists the prompts quote back,
        lineage resolved from each row's settlement.
        """
        settlements = {s["id"]: s for s in self.store.settlements(run_id)}

        def spend(name, home):
            key = self._name_key(name)
            if not key:
                return
            self._used.add(key)
            if home in settlements:
                spent = self._taken.setdefault(self.lineage_of(settlements, home), [])
                if name not in spent:
                    spent.append(name)

        # named variants, seeds included: a place must not take a configured name
        for variant in self.store.variants(run_id, 0):
            if variant["label"] and "#" not in variant["label"]:
                spend(variant["label"], variant["born_in"])
        with self.store.conn.cursor() as cur:
            cur.execute(
                "select text, settlement_id from flavor_text "
                "where run_id = %s and kind = any(%s)",
                (run_id, list(self._NAME_KINDS)),
            )
            for text, home in cur.fetchall():
                spend(text, home)

    def _reject_collisions(self, batch, voice, known, labels: list[dict]) -> list[dict]:
        """no two variants in a run may carry the same name.

        a chronicle in which three distinct burial rites are all called `Zemt`
        cannot be read: the name stops identifying the practice, and every query
        and map panel downstream conflates them. so this is a hard guard, scoped
        to the whole run rather than the batch — a name already spent in an
        earlier batch or an earlier session is still spent.

        same policy as a leak: one retry with the collision quoted back, then
        drop. a second collision on the same name means the model has run out of
        room in this phonology, which is a stage 1 problem and is reported there.
        """
        fresh, clashing, blank = [], [], []
        for item in labels:
            key = self._name_key(item.get("label", ""))
            if not key:
                # an empty name is not a collision — counting it as one reports a
                # crowded phonology when the model simply returned nothing. it
                # gets the same one-retry courtesy, for a different reason.
                blank.append(item)
            elif key in self._used:
                clashing.append(item)
            else:
                self._used.add(key)
                self._taken.setdefault(batch["voice"], []).append(item["label"])
                fresh.append(item)

        self.stats["collided"] += len(clashing)
        self.stats["blank"] += len(blank)
        if not clashing and not blank:
            return fresh

        self.stats["retried_batches"] += 1
        wanted = {item["variant_id"] for item in clashing + blank}
        retry_batch = {**batch, "items": [v for v in batch["items"] if v["id"] in wanted]}
        notes = []
        if clashing:
            offences = ", ".join(f'"{item.get("label", "")}"' for item in clashing[:6])
            notes.append(
                f"THESE NAMES ARE ALREADY TAKEN by other practices in this world: "
                f"{offences}. every practice needs its own name — make each clearly "
                "distinct from the others, differing in LENGTH or STRUCTURE and not "
                "only in spelling. a one-letter change is not a different name."
            )
        if blank:
            notes.append(
                f"{len(blank)} of the variants below came back with an EMPTY name. "
                "every variant listed needs a real name — never an empty string. "
                "if the phonology feels too tight to name one more practice, use a "
                "longer name or more words rather than leaving it blank."
            )
        self._collision_note = "\n\n".join(notes)
        try:
            retried = self._label_batch(retry_batch, voice, known)
        finally:
            self._collision_note = ""

        for item in retried:
            key = self._name_key(item.get("label", ""))
            if key and key not in self._used:
                self._used.add(key)
                self._taken.setdefault(batch["voice"], []).append(item["label"])
                fresh.append(item)

        named = {item["variant_id"] for item in fresh}
        for item in clashing:
            if item["variant_id"] not in named:
                self.rejected.append({"label": item.get("label", ""), "collided": True})
                self.stats["dropped"] += 1
        for item in blank:
            if item["variant_id"] not in named:
                self.rejected.append({"label": "", "blank": True})
                self.stats["dropped"] += 1
        return fresh

    def _check_obedience(self, batch: dict, voice: dict, labels: list[dict]) -> list[dict]:
        """stop if the model is ignoring the voice profile.

        this is the failure the dictionary cannot see: names that are perfectly
        invented and perfectly generic. it is not worth one retry — a model that
        ignores the profile will keep ignoring it — so the pass aborts and says
        so rather than filling a permanent cache with voiceless names.

        each name is measured against the voice of the settlement it was BORN in,
        not the lineage root's. batching by lineage is a cost decision and must
        not become the unit of judgement: a daughter that ignores its own stated
        drift is disobeying a profile it was given, and checking it against its
        root's phonology reports zero every time — which is exactly what happened
        on the first qwen3-14b run, where the true figure was 8 of 8.
        """
        if not labels:
            return labels
        born = {v["id"]: v.get("born_settlement") for v in batch["items"]}
        fits = []
        for item in labels:
            settlement = born.get(item.get("variant_id"))
            own = (self._voices or {}).get(settlement) or voice
            fit = profile_fit(item.get("label", ""), own.get("phonology") or {})
            fits.append((fit, settlement))

        broken = [(f, s) for f, s in fits if not f.obedient]
        for f, s in broken:
            self.disobedient.append(
                {"label": f.label, "used_avoided": f.used_avoided, "settlement": s}
            )
        if len(broken) > len(fits) * self.f.max_disobedient_share:
            offences = "; ".join(
                f'"{f.label}" uses {", ".join(f.used_avoided)} (settlement {s})'
                for f, s in broken[:5]
            )
            raise ProviderError(
                f"{len(broken)} of {len(fits)} names ignore the phonology of the "
                f"settlement they arose in ({offences}). those sounds are ones that "
                f"settlement's profile says it does not use, so the model is not "
                f"reading the voice it was given. nothing from this batch was "
                f"written — change the model or loosen "
                f"[flavor].max_disobedient_share."
            )
        return labels

    def _label_batch(self, batch: dict, voice: dict, known: dict) -> list[dict]:
        phon = voice["phonology"]
        naming = voice["naming"]
        deviations = (
            f"\nthis settlement's drift from its parent: {voice['deviations']}"
            if voice.get("deviations") else ""
        )
        shape = naming.get("name_shape") or {}
        name_shape = (
            f"{shape.get('words_min', 1)} to {shape.get('words_max', 3)} words, "
            f"{shape.get('syllables_min', 1)} to {shape.get('syllables_max', 3)} "
            f"syllables per word"
        )
        system = LABEL_SYSTEM_TEMPLATE.format(
            no_real_world=NO_REAL_WORLD,
            syllable_shapes=", ".join(phon.get("syllable_shapes", [])),
            consonants=", ".join(phon.get("consonants", [])),
            favoured=", ".join(phon.get("favoured_sounds", [])),
            avoided=", ".join(phon.get("avoided_sounds", [])),
            feel=phon.get("feel", ""),
            practice_names=naming.get("practice_names", ""),
            conventions="; ".join(naming.get("conventions", [])),
            name_shape=name_shape,
            register=voice.get("register", ""),
            deviations=deviations,
        )

        lines = []
        for v in batch["items"]:
            parent_label = known.get((batch["dimension"], v["parent"]), "an older practice")
            # a daughter settlement's drift rides on the variant's own line, so
            # it stays visible without splitting the batch by settlement
            born_voice = self._voices.get(v.get("born_settlement")) if self._voices else None
            drift = ""
            if born_voice and born_voice is not voice:
                # the system prompt above carries the LINEAGE ROOT's phonology,
                # because the batch is a lineage. for a variant born in a daughter
                # settlement that phonology is wrong, and prose alone does not
                # correct it — the model reads the authoritative-looking sound
                # lists and ignores a sentence. so state the daughter's actual
                # deltas here, concretely, as a rule about THIS name.
                gave_up = sorted(
                    sounds_in(born_voice["phonology"].get("avoided_sounds") or [])
                    - sounds_in(phon.get("avoided_sounds") or [])
                )
                took_up = sorted(
                    sounds_in(phon.get("avoided_sounds") or [])
                    - sounds_in(born_voice["phonology"].get("avoided_sounds") or [])
                )
                # as RULES, not as description. a paragraph about how a
                # settlement's speech softened is something the model has to
                # infer letters from, and both qwen models inferred nothing —
                # they used the dropped sounds anyway. state the letters.
                notes = []
                if gave_up:
                    notes.append("FORBIDDEN letters: " + ", ".join(gave_up))
                if took_up:
                    notes.append("REQUIRED — at least one of these must appear: "
                                 + ", ".join(took_up))
                if notes:
                    drift = (
                        f"\n    settlement {v['born_settlement']} speech has "
                        f"drifted. " + " ".join(notes)
                    )
            lines.append(
                f"- variant {v['id']}: descended from \"{parent_label}\", "
                f"arose in year {v['born']}, at its height practised by "
                f"{v['peak']} people{drift}"
            )
        # names this culture has already spent. a collision is cheaper to prevent
        # than to detect: the run burned 28% of its calls re-asking for names
        # that had been taken, and that share grows with scope because one
        # lineage's phonology has to cover every practice it ever invented.
        spent = self._taken.get(batch["voice"], [])
        taken_note = ""
        if spent:
            shown = spent[-self.f.taken_names_shown:]
            more = len(spent) - len(shown)
            taken_note = (
                "\n\nALREADY USED by this culture — every one of these names is "
                "taken, do not reuse or lightly respell any of them:\n  "
                + ", ".join(shown)
                + (f"\n  (and {more} earlier names)" if more else "")
            )

        dimension = batch["dimension"].replace("_", " ")
        # "name these 1 practices" reads as a template someone forgot to finish,
        # and gemma-3-27b answered every single-item batch with an empty array.
        # both singleton batches in the line-0 run came back {"labels": []}.
        if len(lines) == 1:
            opening = (
                f"name this practice. it is a form of {dimension} — the dimension "
                "of life this culture varies in."
            )
            closing = (
                "\n\nreturn exactly one label, for the variant id above, in this "
                "culture's voice, and a recognisable descendant of its named "
                "parent. the labels array must contain exactly one entry."
            )
        else:
            opening = (
                f"name these {len(lines)} practices. they are all forms of "
                f"{dimension} — the dimension of life this culture varies in."
            )
            closing = (
                f"\n\nreturn one label for EACH of the {len(lines)} variant ids "
                "above — the labels array must have exactly "
                f"{len(lines)} entries, none omitted — in this culture's voice, "
                "each a recognisable descendant of its named parent."
            )
        prompt = opening + taken_note + "\n\n" + "\n".join(lines) + closing
        if self._leak_note:
            prompt = f"{prompt}\n\n{self._leak_note}"
        if self._collision_note:
            prompt = f"{prompt}\n\n{self._collision_note}"
        result = self._timed(system, prompt, LABELS_SCHEMA)
        labels = result.data.get("labels", [])
        # case is a rendering decision, not something to spend a prompt rule on.
        # gemma returned kinship_rule labels lowercase and every other dimension
        # capitalised, in the same run, from the same instruction.
        for item in labels:
            item["label"] = _titlecase(item.get("label", ""))
        return labels

    # -- stage 2: figures and dynasties --------------------------------

    def generate_person_conventions(self, run_id: int, voices: dict, on_progress=None) -> int:
        """a person-name convention per founding line, added by amendment.

        people are not practices: a custom can carry three words, a person
        usually carries one or two. the convention is generated once per lineage
        and merged into the existing profiles — the 60 voices are the world's
        whole sound-world and must not be thrown away to add a field.
        """
        settlements = self.scoped(run_id, None)
        by_lineage: dict[int, list[int]] = {}
        for sid, voice in voices.items():
            by_lineage.setdefault(voice["lineage"], []).append(sid)

        made = 0
        for lineage, members in sorted(by_lineage.items()):
            voice = voices.get(lineage) or voices[members[0]]
            if (voice.get("naming") or {}).get("person_shape"):
                continue
            phon = voice["phonology"]
            prompt = (
                "this culture already names its practices. now state how it names "
                "its PEOPLE — the convention, and the shape a personal name takes. "
                "a person's name is usually shorter than a practice's: one or two "
                "words, one to three syllables each. it must come from the same "
                "sound-world.\n\n"
                f"consonants: {', '.join(phon.get('consonants') or [])}\n"
                f"vowels: {', '.join(phon.get('vowels') or [])}\n"
                f"sounds it does not use: {', '.join(phon.get('avoided_sounds') or []) or 'none'}\n"
                f"syllable shapes: {', '.join(phon.get('syllable_shapes') or [])}\n"
                f"how it names practices: {(voice.get('naming') or {}).get('practice_names', '')}\n"
                f"how it speaks of people: {(voice.get('naming') or {}).get('personal_names', '')}"
            )
            sha = _fingerprint(VOICE_SYSTEM, prompt)
            result = self._timed(VOICE_SYSTEM, prompt, PERSON_CONVENTION_SCHEMA).data
            patch = {
                "person_names": result["person_names"],
                "person_shape": result["person_shape"],
            }
            self.store.amend_naming(run_id, members, patch)
            for sid in members:
                voices[sid]["naming"] = {**(voices[sid].get("naming") or {}), **patch}
            made += 1
            if on_progress:
                on_progress(lineage, patch)
        return made

    def generate_figure_names(
        self, run_id: int, voices: dict, min_events: int, on_progress=None,
        only: set | None = None,
    ) -> int:
        """name the figures who led events, in their own culture's voice.

        `only` scopes to specific agent ids — a saga needs its sixteen
        principals named, not the world's six thousand."""
        settlements = self.scoped(run_id, None)
        people = self.store.figures_with_kin(run_id, min_events, self.f.kin_figure_events)
        done = self.store.existing_texts(run_id, "figure_name")
        pending = [p for p in people if f"figure:{p['agent']}" not in done]
        if only is not None:
            pending = [p for p in pending if p["agent"] in only]
        if not pending:
            return 0

        # every name already spent anywhere in this world — customs and places
        # included. a person must not share a name with a practice or a
        # settlement, and the collision guard is only as good as what it has
        # been told is taken: figure naming lost 258 of 931 names to collisions
        # before the spent lists were seeded from the cache.
        self._seed_used(run_id)

        by_lineage: dict[int, list[dict]] = {}
        for person in pending:
            if person["settlement"] not in settlements:
                continue
            by_lineage.setdefault(
                self.lineage_of(settlements, person["settlement"]), []
            ).append(person)

        written = 0
        size = max(1, self.f.batch_size)
        for lineage, members in sorted(by_lineage.items()):
            voice = voices.get(lineage) or next(iter(voices.values()))
            for i in range(0, len(members), size):
                chunk = members[i : i + size]
                names = self._figure_batch(chunk, voice, lineage)
                for person in chunk:
                    name = names.get(person["agent"], "")
                    if not name:
                        continue
                    # the cap applies to people too: the world-wide figures
                    # run cached 637 names past MAX_NAME_LENGTH (worst: 283
                    # characters) because this path skipped the gauntlet
                    if len(name) > MAX_NAME_LENGTH:
                        self.stats["oversized"] += 1
                        continue
                    self.store.save_text(
                        run_id, "figure_name", f"figure:{person['agent']}", name,
                        {"settlement": person["settlement"], "led": person["led"],
                         "first_year": person["first_year"],
                         "last_year": person["last_year"]},
                        person["settlement"], self.provider.model, "",
                    )
                    written += 1
                    if on_progress:
                        on_progress(person, name)
        return written

    def _figure_batch(self, chunk: list[dict], voice: dict, lineage: int) -> dict:
        """one request of names, through the same guards custom names pass."""
        naming = voice.get("naming") or {}
        shape = naming.get("person_shape") or {}
        phon = voice["phonology"]
        spent = self._taken.get(lineage, [])
        taken_note = ""
        if spent:
            shown = spent[-self.f.taken_figure_names_shown:]
            more = len(spent) - len(shown)
            taken_note = (
                "\n\nALREADY USED in this world — do not reuse or lightly respell "
                "any of these:\n  " + ", ".join(shown)
                + (f"\n  (and {more} earlier names)" if more else "")
            )
        system = LABEL_SYSTEM_TEMPLATE.format(
            no_real_world=NO_REAL_WORLD,
            syllable_shapes=", ".join(phon.get("syllable_shapes", [])),
            consonants=", ".join(phon.get("consonants", [])),
            favoured=", ".join(phon.get("favoured_sounds", [])),
            avoided=", ".join(phon.get("avoided_sounds", [])),
            feel=phon.get("feel", ""),
            practice_names=naming.get("person_names", naming.get("personal_names", "")),
            conventions="; ".join(naming.get("conventions", [])),
            name_shape=(
                f"{shape.get('words_min', 1)} to {shape.get('words_max', 2)} words, "
                f"{shape.get('syllables_min', 1)} to {shape.get('syllables_max', 3)} "
                "syllables per word"
            ),
            register=voice.get("register", ""),
            deviations="",
        )
        lines = [
            f"- agent_id {p['agent']}: of settlement {p['settlement']}, led "
            f"{p['led']} recorded events between year {p['first_year']} and "
            f"{p['last_year']}"
            for p in chunk
        ]
        prompt = (
            f"name these {len(lines)} people of this culture. they are PEOPLE, not "
            "practices — give each the kind of name a person of this culture "
            f"carries.{taken_note}\n\n" + "\n".join(lines)
            + f"\n\nreturn exactly {len(lines)} names, one per agent_id. every name "
            "must differ from every other name in this list AND from every name "
            "above — a changed ending is not a different name."
        )
        result = self._timed(system, prompt, FIGURES_SCHEMA)
        forbidden = self._forbidden_words()
        out = {}
        for item in result.data.get("figures", []):
            name = _titlecase((item.get("name") or "").strip())
            key = self._name_key(name)
            if not key:
                continue
            if leaked_words(name, forbidden):
                self.stats["leaked"] += 1
                self.rejected.append({"label": name, "leaked": leaked_words(name, forbidden)})
                continue
            if key in self._used:
                self.stats["collided"] += 1
                self.rejected.append({"label": name, "collided": True})
                continue
            fit = profile_fit(name, phon)
            if not fit.obedient:
                self.disobedient.append(
                    {"label": name, "used_avoided": fit.used_avoided, "settlement": lineage}
                )
                continue
            self._used.add(key)
            self._taken.setdefault(lineage, []).append(name)
            out[item.get("agent_id")] = name
        return out

    def dynasties(self, run_id: int, named: dict[int, str]) -> list[dict]:
        """lines of named figures joined by parentage.

        a dynasty is not a settlement and not a lineage — it is a family whose
        members kept turning up at the front of events across generations, which
        only exists once the figures themselves have names.
        """
        kin = self.store.kin_of(run_id, set(named))
        parent = {a: a for a in named}

        def root(a):
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        for agent, (mother, father) in kin.items():
            for other in (mother, father):
                if other in named:
                    ra, rb = root(agent), root(other)
                    if ra != rb:
                        parent[ra] = rb

        lines: dict[int, list[int]] = {}
        for agent in named:
            lines.setdefault(root(agent), []).append(agent)
        return [
            {"line_id": head, "members": sorted(members)}
            for head, members in lines.items() if len(members) >= 2
        ]

    def name_dynasties(self, run_id: int, voices: dict, on_progress=None) -> int:
        """a line name for each family whose members led events across generations.

        the name is asked for WITH its members' names in context, so it reads as
        their family rather than as one more invented word — a line of
        `K'tari'lupi` and `S'pula'tari` should sound like theirs.
        """
        named = {
            int(subject.split(":", 1)[1]): text
            for subject, text in self.store.existing_texts(run_id, "figure_name").items()
        }
        detail = dict(self.store.conn.execute(
            "select subject, detail from flavor_text where run_id = %s and kind = 'figure_name'",
            (run_id,),
        ).fetchall())
        lines = self.dynasties(run_id, named)
        done = self.store.existing_texts(run_id, "dynasty_name")
        pending = [l for l in lines if f"dynasty:{l['line_id']}" not in done]
        if not pending:
            return 0

        settlements = self.scoped(run_id, None)
        self._used |= {self._name_key(t) for t in done.values()}
        by_lineage: dict[int, list[dict]] = {}
        for line in pending:
            home = detail[f"figure:{line['members'][0]}"]["settlement"]
            if home not in settlements:
                continue
            by_lineage.setdefault(self.lineage_of(settlements, home), []).append(line)

        written = 0
        for lineage, group in sorted(by_lineage.items()):
            voice = voices.get(lineage) or next(iter(voices.values()))
            phon = voice["phonology"]
            naming = voice.get("naming") or {}
            system = LABEL_SYSTEM_TEMPLATE.format(
                no_real_world=NO_REAL_WORLD,
                syllable_shapes=", ".join(phon.get("syllable_shapes", [])),
                consonants=", ".join(phon.get("consonants", [])),
                favoured=", ".join(phon.get("favoured_sounds", [])),
                avoided=", ".join(phon.get("avoided_sounds", [])),
                feel=phon.get("feel", ""),
                practice_names=naming.get("person_names", ""),
                conventions="; ".join(naming.get("conventions", [])),
                name_shape="1 to 2 words",
                register=voice.get("register", ""),
                deviations="",
            )
            lines_text = []
            for line in group:
                who = ", ".join(named[a] for a in line["members"])
                years = [detail[f"figure:{a}"]["first_year"] for a in line["members"]]
                lines_text.append(
                    f"- line_id {line['line_id']}: a family whose members were "
                    f"{who}, leading from year {min(years)} onward"
                )
            prompt = (
                f"name these {len(lines_text)} FAMILY LINES. each is a family "
                "whose members led events over generations. the line's name must "
                "sound like it belongs to the people listed — their family, not a "
                f"stranger's.\n\n" + "\n".join(lines_text)
                + f"\n\nreturn exactly {len(lines_text)} names, one per line_id."
            )
            result = self._timed(system, prompt, DYNASTIES_SCHEMA)
            forbidden = self._forbidden_words()
            for item in result.data.get("dynasties", []):
                name = _titlecase((item.get("name") or "").strip())
                key = self._name_key(name)
                if not key or leaked_words(name, forbidden) or key in self._used:
                    continue
                self._used.add(key)
                line = next((l for l in group if l["line_id"] == item.get("line_id")), None)
                if line is None:
                    continue
                self.store.save_text(
                    run_id, "dynasty_name", f"dynasty:{line['line_id']}", name,
                    {"members": line["members"],
                     "settlement": detail[f"figure:{line['members'][0]}"]["settlement"]},
                    detail[f"figure:{line['members'][0]}"]["settlement"],
                    self.provider.model, "",
                )
                written += 1
                if on_progress:
                    on_progress(line, name)
        return written

    # -- stage 5: the world names itself --------------------------------

    def _name_system(self, voice: dict) -> str:
        """the label system prompt, formatted for one settlement's own voice.

        place and people names ride the same template variant labels do — the
        phonology is the load-bearing part either way, and dynasty naming
        already proved the template carries more than practices.
        """
        phon = voice["phonology"]
        naming = voice.get("naming") or {}
        shape = naming.get("name_shape") or {}
        deviations = (
            f"\nthis settlement's drift from its parent: {voice['deviations']}"
            if voice.get("deviations") else ""
        )
        return LABEL_SYSTEM_TEMPLATE.format(
            no_real_world=NO_REAL_WORLD,
            syllable_shapes=", ".join(phon.get("syllable_shapes", [])),
            consonants=", ".join(phon.get("consonants", [])),
            favoured=", ".join(phon.get("favoured_sounds", [])),
            avoided=", ".join(phon.get("avoided_sounds", [])),
            feel=phon.get("feel", ""),
            practice_names=naming.get("practice_names", ""),
            conventions="; ".join(naming.get("conventions", [])),
            name_shape=(
                f"{shape.get('words_min', 1)} to {shape.get('words_max', 3)} words, "
                f"{shape.get('syllables_min', 1)} to {shape.get('syllables_max', 3)} "
                "syllables per word"
            ),
            register=voice.get("register", ""),
            deviations=deviations,
        )

    def _taken_note(self, lineage: int | None) -> str:
        """the spent-name list quoted back, capped like the label stage's."""
        spent = self._taken.get(lineage, [])
        if not spent:
            return ""
        shown = spent[-self.f.taken_names_shown:]
        more = len(spent) - len(shown)
        return (
            "\n\nALREADY USED in this world — every one of these names is "
            "taken, do not reuse or lightly respell any of them:\n  "
            + ", ".join(shown)
            + (f"\n  (and {more} earlier names)" if more else "")
        )

    @staticmethod
    def _region_line(grounding: dict) -> str:
        kinds = grounding.get("_regions") or []
        if len(kinds) == 1:
            return f"  their settlement sits in {kinds[0]}"
        if kinds:
            return "  their settlements sit in " + ", ".join(kinds)
        return ""

    @classmethod
    def _grounding_lines(cls, grounding: dict) -> str:
        lines = [
            f"  {dimension.replace('_', ' ')}: {value}"
            for dimension, value in sorted(grounding.items())
            if not dimension.startswith("_")
        ]
        region = cls._region_line(grounding)
        if region:
            lines.append(region)
        return "\n".join(lines)

    def _fallback_new_name(self, phonology, subject, lineage):
        """Bounded deterministic gap filling using only the recorded sound inventory.

        Existing names never change. The subject seeds the search, and every
        candidate still passes dictionary, voice, length and collision guards.
        """
        import random

        avoided = sounds_in(phonology.get("avoided_sounds", []))
        def pool(field):
            return sorted(sound for sound in sounds_in(phonology.get(field, []))
                          if sound.isalpha() and sound.isascii()
                          and not any(bad in sound for bad in avoided))
        consonants, vowels = pool("consonants"), pool("vowels")
        if not consonants or not vowels:
            return None
        shapes = [shape for shape in phonology.get("syllable_shapes", [])
                  if isinstance(shape, str) and re.fullmatch(r"[CV]{1,5}", shape) and "V" in shape]
        if not shapes:
            return None
        rng = random.Random(int(hashlib.sha256(subject.encode()).hexdigest(), 16))
        forbidden = self._forbidden_words()
        for _ in range(self.f.name_fallback_attempts):
            syllables = [rng.choice(shapes) for _ in range(rng.randint(2, 4))]
            candidate = _titlecase("".join(rng.choice(consonants if ch == "C" else vowels)
                                           for shape in syllables for ch in shape))
            key = self._name_key(candidate)
            if len(candidate) > MAX_NAME_LENGTH or key in self._used or leaked_words(candidate, forbidden):
                continue
            if not profile_fit(candidate, phonology).obedient:
                continue
            self._used.add(key)
            if lineage is not None:
                self._taken.setdefault(lineage, []).append(candidate)
            return candidate
        return None

    def _fallback_sound_shift(
        self, prior: str, phonology: dict, forbidden: set[str]
    ) -> str | None:
        """one deterministic vowel shift when a model repeats a rename twice."""
        vowels = sorted(
            sound
            for sound in sounds_in(phonology.get("vowels", []) or [])
            if len(sound) == 1 and sound.isalpha()
        )
        avoided = sounds_in(phonology.get("avoided_sounds", []) or [])
        vowels = [vowel for vowel in vowels if vowel not in avoided]
        if not vowels:
            return None

        letters = list(prior)
        for index in range(len(letters) - 1, -1, -1):
            current = letters[index].lower()
            if current not in "aeiou":
                continue
            for vowel in vowels:
                if vowel == current:
                    continue
                shifted = letters.copy()
                shifted[index] = vowel.upper() if letters[index].isupper() else vowel
                candidate = _titlecase("".join(shifted))
                key = self._name_key(candidate)
                if key in self._used or leaked_words(candidate, forbidden):
                    continue
                if not profile_fit(candidate, phonology).obedient:
                    continue
                return candidate
        return None

    def _fallback_voice_repair(
        self, name: str, phonology: dict, forbidden: set[str],
        exempt: set[str] = frozenset(),
    ) -> str | None:
        """Deterministically replace forbidden sounds after two bad replies."""
        avoided = sounds_in(phonology.get("avoided_sounds", []) or [])
        avoided -= sounds_in(phonology.get("favoured_sounds", []) or [])
        used = profile_fit(name, phonology).used_avoided
        if not used:
            return None

        def permitted(field: str) -> list[str]:
            return sorted(
                sound
                for sound in sounds_in(phonology.get(field, []) or [])
                if sound not in avoided
                and not any(bad in sound for bad in avoided)
            )

        vowels = permitted("vowels")
        consonants = permitted("consonants")
        attempts = max(len(vowels), len(consonants), 1)
        ordered = sorted(used, key=lambda sound: (-len(sound), sound))
        for offset in range(attempts):
            candidate = name
            for index, sound in enumerate(ordered):
                pool = vowels if all(char in "aeiou" for char in sound) else consonants
                if not pool:
                    candidate = ""
                    break
                replacement = pool[(offset + index) % len(pool)]
                candidate = re.sub(
                    re.escape(sound), replacement, candidate, flags=re.IGNORECASE
                )
            candidate = _titlecase(candidate)
            key = self._name_key(candidate)
            if not key or not re.fullmatch(r"[A-Za-z'’\- ]+", candidate):
                continue
            if key in self._used and key not in exempt:
                continue
            if leaked_words(candidate, forbidden):
                continue
            if not profile_fit(candidate, phonology).obedient:
                continue
            return candidate
        return None

    @staticmethod
    def _edit_distance(left: str, right: str) -> int:
        """Levenshtein distance for normalized invented-name keys."""
        previous = list(range(len(right) + 1))
        for row, left_char in enumerate(left, start=1):
            current = [row]
            for column, right_char in enumerate(right, start=1):
                current.append(min(
                    current[-1] + 1,
                    previous[column] + 1,
                    previous[column - 1] + (left_char != right_char),
                ))
            previous = current
        return previous[-1]

    def _guarded_name(
        self, system: str, prompt: str, phonology: dict, lineage: int | None,
        exempt: set[str] = frozenset(),
        must_differ_from: str | None = None,
    ) -> str | None:
        """one name through every guard: leak, collision, blank, obedience.

        same policy names get everywhere: a leak, collision or blank is
        re-asked for once with the offence quoted back, then dropped and
        recorded; a disobedient name gets the same single corrective retry.
        `exempt` keys may collide deliberately — a rename is a near-form
        of the prior name, an exonym may land squarely on the endonym it
        garbles — while every other spent name still rejects.
        if an oversized correction becomes a collision, one final call may
        correct that new fault; repeated instances of one fault still stop.
        """
        forbidden = self._forbidden_words()
        unchanged_key = (
            self._name_key(must_differ_from) if must_differ_from else None
        )
        note = ""
        name = ""
        last_issue = None
        for attempt in range(3):
            try:
                result = self._timed(system, prompt + note, NAME_SCHEMA)
            except OutputLimitError:
                self.stats["unanswered"] += 1
                if attempt:
                    self.stats["dropped"] += 1
                    self.rejected.append({"label": "", "unanswered": True})
                    return None
                self.stats["retried_batches"] += 1
                note = (
                    "\n\nYOUR PREVIOUS ATTEMPT exhausted its output budget "
                    "without returning a name. answer immediately with exactly "
                    "one short name."
                )
                continue
            name = _titlecase((result.data.get("name") or "").strip())
            key = self._name_key(name)
            if not key:
                self.stats["blank"] += 1
                if attempt:
                    break
                self.stats["retried_batches"] += 1
                note = (
                    "\n\nYOUR PREVIOUS ATTEMPT came back with an EMPTY name. "
                    "return a real name, never an empty string."
                )
                continue
            # names are cached forever and interpolated into wikilinks and
            # tables: letters, apostrophes, hyphens and spaces only — a `|` or
            # `]]` in a name would silently corrupt every page that links it
            if not re.fullmatch(r"[A-Za-z'’\- ]+", name):
                self.stats["blank"] += 1
                if attempt:
                    break
                self.stats["retried_batches"] += 1
                note = (
                    "\n\nYOUR PREVIOUS ATTEMPT contained punctuation or "
                    f'symbols ("{name}"). a name is letters only, with at '
                    "most apostrophes, hyphens and spaces."
                )
                continue
            if len(name) > MAX_NAME_LENGTH:
                self.stats["oversized"] += 1
                if attempt:
                    break
                self.stats["retried_batches"] += 1
                note = (
                    f"\n\nYOUR PREVIOUS ATTEMPT was too long ({len(name)} "
                    f"characters). return one short name of at most "
                    f"{MAX_NAME_LENGTH} characters, never a phrase or list."
                )
                last_issue = "oversized"
                continue
            if unchanged_key and key == unchanged_key:
                self.stats["unchanged"] += 1
                if attempt:
                    shifted = self._fallback_sound_shift(
                        must_differ_from, phonology, forbidden
                    )
                    if shifted:
                        shifted_key = self._name_key(shifted)
                        self._used.add(shifted_key)
                        if lineage is not None:
                            self._taken.setdefault(lineage, []).append(shifted)
                        self.stats["fallback_shifts"] += 1
                        return shifted
                    break
                self.stats["retried_batches"] += 1
                note = (
                    "\n\nYOUR PREVIOUS ATTEMPT returned the prior spelling "
                    f"unchanged: \"{name}\". this is a sound shift, so keep "
                    "the name recognisable but change at least one sound."
                )
                continue
            leaks = leaked_words(name, forbidden)
            if leaks:
                self.stats["leaked"] += 1
                if attempt:
                    break
                self.stats["retried_batches"] += 1
                head = re.sub(r"[^a-z]", "", name.lower())[:3]
                note = (
                    "\n\nYOUR PREVIOUS ATTEMPT BROKE THE HARD RULE: "
                    f'"{name}" contained the real english word(s) '
                    f"{', '.join(leaks)}. build the name only from this "
                    "culture's invented sounds, and START IT DIFFERENTLY: do "
                    f"not begin the replacement with {head} — a rejected name "
                    "rebuilt from the same opening tends to land on the same "
                    "word again."
                )
                continue
            if key in self._used and key not in exempt:
                self.stats["collided"] += 1
                correcting_new_fault = attempt == 1 and last_issue == "oversized"
                if attempt and not correcting_new_fault:
                    break
                self.stats["retried_batches"] += 1
                note = (
                    f'\n\n"{name}" IS ALREADY TAKEN by something else in this '
                    "world. give a clearly different name — differing in "
                    "LENGTH or STRUCTURE, not only in spelling; a one-letter "
                    "change is not a different name."
                )
                last_issue = "collided"
                continue
            if unchanged_key:
                max_distance = max(2, len(unchanged_key) // 6)
                if self._edit_distance(key, unchanged_key) > max_distance:
                    self.stats["distant_renames"] += 1
                    if attempt:
                        shifted = self._fallback_sound_shift(
                            must_differ_from, phonology, forbidden
                        )
                        if shifted:
                            shifted_key = self._name_key(shifted)
                            self._used.add(shifted_key)
                            if lineage is not None:
                                self._taken.setdefault(lineage, []).append(shifted)
                            self.stats["fallback_shifts"] += 1
                            return shifted
                        break
                    self.stats["retried_batches"] += 1
                    note = (
                        "\n\nYOUR PREVIOUS ATTEMPT wandered too far from the "
                        f"prior spelling: \"{name}\". change at most "
                        f"{max_distance} letters; do not add a word, suffix, "
                        "title, or epithet."
                    )
                    continue
            fit = profile_fit(name, phonology)
            if not fit.obedient:
                if not attempt:
                    self.stats["retried_batches"] += 1
                    sounds = ", ".join(fit.used_avoided)
                    note = (
                        "\n\nYOUR PREVIOUS ATTEMPT IGNORED THIS CULTURE'S "
                        f"VOICE: \"{name}\" used forbidden sound(s) {sounds}. "
                        "remove every occurrence of those sounds while keeping "
                        "the name recognisably related through permitted sounds."
                    )
                    continue
                repaired = self._fallback_voice_repair(
                    name, phonology, forbidden, exempt
                )
                if repaired:
                    repaired_key = self._name_key(repaired)
                    self._used.add(repaired_key)
                    if lineage is not None:
                        self._taken.setdefault(lineage, []).append(repaired)
                    self.stats["fallback_shifts"] += 1
                    return repaired
                self.disobedient.append({
                    "label": name, "used_avoided": fit.used_avoided,
                    "settlement": lineage,
                })
                return None
            if key not in self._used:
                self._used.add(key)
                if lineage is not None:
                    self._taken.setdefault(lineage, []).append(name)
            return name
        # the retry failed the same gauntlet; record which guard fired and drop
        key = self._name_key(name)
        if not key:
            self.rejected.append({"label": "", "blank": True})
        elif len(name) > MAX_NAME_LENGTH:
            self.rejected.append({"label": name, "oversized": True})
        elif unchanged_key and key == unchanged_key:
            self.rejected.append({"label": name, "unchanged": True})
        elif leaked_words(name, forbidden):
            self.rejected.append({"label": name, "leaked": leaked_words(name, forbidden)})
        elif key in self._used and key not in exempt:
            self.rejected.append({"label": name, "collided": True})
        elif unchanged_key and self._edit_distance(key, unchanged_key) > max(
            2, len(unchanged_key) // 6
        ):
            self.rejected.append({"label": name, "distant": True})
        else:
            self.rejected.append({"label": name, "collided": True})
        self.stats["dropped"] += 1
        return None

    def generate_line_names(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None,
    ) -> int:
        """what each founding line calls its own people.

        one request per line, in the root voice, grounded in the line's
        dominant customs and its material feel. this is the first name in the
        chain on purpose: settlement names quote it, exonyms garble it.
        """
        settlements = self.scoped(run_id, lineage)
        done = self.store.existing_texts(run_id, "line_name")
        materials = self.store.existing_texts(run_id, "material_profile")
        self._seed_used(run_id)

        by_lineage: dict[int, list[int]] = {}
        for sid, voice in voices.items():
            if sid in settlements:
                by_lineage.setdefault(voice["lineage"], []).append(sid)

        written = 0
        for line, members in sorted(by_lineage.items()):
            if f"line:{line}" in done:
                continue
            voice = voices.get(line) or voices[sorted(members)[0]]
            ground = self.store.lineage_grounding(
                run_id, members, self.f.portrait_year
            )
            facts = self._grounding_lines(ground)
            feel = materials.get(f"material:{line}", "")
            prompt = (
                "name this PEOPLE — what they call themselves, in their own "
                "tongue. it is a people's name, not a practice's: the word "
                "their descendants will answer to."
                + ("\n\nwhat grounds them:\n" + facts if facts else "")
                + (f"\n  their things feel: {feel}" if feel else "")
                + self._taken_note(line)
                + "\n\nreturn exactly one name."
            )
            system = self._name_system(voice)
            name = self._guarded_name(system, prompt, voice["phonology"], line)
            if not name:
                continue
            self.store.save_text(
                run_id, "line_name", f"line:{line}", name,
                {"lineage": line}, line, self.provider.model,
                _fingerprint(system, prompt),
            )
            written += 1
            if on_progress:
                on_progress(line, name)
        return written

    def generate_settlement_names(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None,
    ) -> int:
        """every place's own name, parents before children.

        a lineage root is named in full, with its line name and grounding. a
        daughter is named under its own drifted phonology, with its parent's
        generated name in context and the drift restated as FORBIDDEN/REQUIRED
        letters exactly as variant labels do — prose drift instructions
        demonstrably do nothing.
        """
        settlements = self.scoped(run_id, lineage)
        done = self.store.existing_texts(run_id, "settlement_name")
        line_names = self.store.existing_texts(run_id, "line_name")
        materials = self.store.existing_texts(run_id, "material_profile")
        self._seed_used(run_id)

        # founding names only; renames live under settlement:{sid}@{year}
        names = {
            int(subject.split(":")[1].split("@")[0]): text
            for subject, text in done.items() if "@" not in subject
        }
        members: dict[int, list[int]] = {}
        for sid in settlements:
            members.setdefault(self.lineage_of(settlements, sid), []).append(sid)

        written = 0
        for s in sorted(settlements.values(), key=lambda s: (s["founded"], s["id"])):
            sid = s["id"]
            if sid in names:
                continue
            root = self.lineage_of(settlements, sid)
            voice = (
                voices.get(sid) or voices.get(root)
                or next(iter(voices.values()), None)
            )
            if voice is None:
                raise ProviderError("no voice profile available — run stage 1 first")
            parent = s["parent"] if s["parent"] is not None and s["parent"] >= 0 else None
            if parent is not None and names.get(parent) is None:
                # the parent exists but its name was dropped by the guards this
                # run: naming the child now would cache false root provenance
                # forever. leave it pending — the next run retries the parent.
                continue
            if parent is None:
                ground = self.store.lineage_grounding(
                    run_id, members.get(root, [sid]), self.f.portrait_year
                )
                facts = self._grounding_lines(ground)
                line_name = line_names.get(f"line:{root}")
                feel = materials.get(f"material:{root}", "")
                prompt = (
                    f"name settlement {sid}, the founding home of this culture. "
                    "it is a PLACE's name, in this people's own tongue — the "
                    "name its own records use for it."
                    + (f'\nits people call themselves "{line_name}"; the '
                       "place's name may echo that or stand on its own."
                       if line_name else "")
                    + ("\n\nwhat grounds them:\n" + facts if facts else "")
                    + (f"\n  their things feel: {feel}" if feel else "")
                    + self._taken_note(root)
                    + "\n\nreturn exactly one name."
                )
                detail = {"lineage": root, "parent": None, "parent_name": None}
            else:
                parent_voice = voices.get(parent) or voice
                # the daughter's deltas as RULES, exactly as _label_batch
                # states them — the model reads authoritative sound lists and
                # ignores a sentence
                gave_up = sorted(
                    sounds_in(voice["phonology"].get("avoided_sounds") or [])
                    - sounds_in(parent_voice["phonology"].get("avoided_sounds") or [])
                )
                took_up = sorted(
                    sounds_in(parent_voice["phonology"].get("avoided_sounds") or [])
                    - sounds_in(voice["phonology"].get("avoided_sounds") or [])
                )
                notes = []
                if gave_up:
                    notes.append("FORBIDDEN letters: " + ", ".join(gave_up))
                if took_up:
                    notes.append("REQUIRED — at least one of these must appear: "
                                 + ", ".join(took_up))
                drift = (
                    "\nthis settlement's speech has drifted from its parent's. "
                    + " ".join(notes)
                ) if notes else ""
                parent_body = re.sub(r"[^a-z]", "", names[parent].lower())
                inherited_forbidden = [
                    sound for sound in gave_up if sound and sound in parent_body
                ]
                parent_conflict = (
                    "\nthe parent name contains now-forbidden sound(s): "
                    + ", ".join(inherited_forbidden)
                    + ". never preserve those sounds merely to resemble the "
                    "parent; show the relationship through permitted sounds "
                    "and structure instead."
                ) if inherited_forbidden else ""
                region = self._region_line(self.store.lineage_grounding(
                    run_id, [sid], self.f.portrait_year
                ))
                prompt = (
                    f"name settlement {sid}. its founders walked out of "
                    f"\"{names[parent]}\" (settlement {parent}), carrying its "
                    "speech with them. the new place's name must read as a "
                    "recognisable descendant of its parent's — the same "
                    "sound-world, usually a visible relationship to the "
                    "parent's name — while being clearly its own place, never "
                    "a copy."
                    + drift
                    + parent_conflict
                    + ("\n" + region if region else "")
                    + self._taken_note(root)
                    + "\n\nreturn exactly one name."
                )
                detail = {"lineage": root, "parent": parent,
                          "parent_name": names[parent]}
            system = self._name_system(voice)
            name = self._guarded_name(system, prompt, voice["phonology"], root)
            if not name:
                continue
            self.store.save_text(
                run_id, "settlement_name", f"settlement:{sid}", name, detail,
                sid, self.provider.model, _fingerprint(system, prompt),
            )
            names[sid] = name
            written += 1
            if on_progress:
                on_progress(sid, name)
        return written

    @staticmethod
    def _value_label(labels: dict, dimension: str, value) -> str:
        """seed values arrive bare, minted variants as 'dim#id'."""
        head, sep, tail = str(value or "").partition("#")
        if sep and tail.isdigit():
            return labels.get((dimension, int(tail)), str(value))
        return str(value or "")

    def generate_renames(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None,
    ) -> int:
        """name drift over time: the same name worn by changed speech.

        walking each settlement's census snapshots, every drop below
        rename_similarity against the snapshot at the last naming is a
        renaming, capped at max_renames. the near-form prohibition is
        deliberately inverted here — a near-form of the PRIOR name is the
        point and is exempt from the collision check — while every other
        spent name still rejects.
        """
        settlements = self.scoped(run_id, lineage)
        done = self.store.existing_texts(run_id, "settlement_name")
        labels = self._label_index(run_id)
        self._seed_used(run_id)

        written = 0
        for s in sorted(settlements.values(), key=lambda s: (s["founded"], s["id"])):
            sid = s["id"]
            prior = done.get(f"settlement:{sid}")
            if not prior:
                continue  # an unnamed place cannot rename
            root = self.lineage_of(settlements, sid)
            voice = (
                voices.get(sid) or voices.get(root)
                or next(iter(voices.values()), None)
            )
            if voice is None:
                continue
            series = self.store.snapshot_series(run_id, sid)
            for year, before, after in rename_points(
                series, self.f.rename_similarity, self.f.max_renames
            ):
                subject = f"settlement:{sid}@{year}"
                if subject in done:
                    prior = done[subject]
                    continue
                changed = {}
                for dimension in sorted(set(before) | set(after)):
                    old, new = before.get(dimension), after.get(dimension)
                    if old == new:
                        continue
                    changed[dimension] = [
                        self._value_label(labels, dimension, old),
                        self._value_label(labels, dimension, new),
                    ]
                shifts = "\n".join(
                    f"  {d.replace('_', ' ')}: was \"{old}\", now \"{new}\""
                    for d, (old, new) in sorted(changed.items())
                )
                prompt = (
                    f"by year {year} the speech of \"{prior}\" (settlement "
                    f"{sid}) has changed with its people. these customs have "
                    "changed hands since the place was last named:\n" + shifts
                    + "\n\nwrite the place's name as it is said NOW. this is "
                    "the SAME NAME worn by changed speech — a sound shift, "
                    f"not a new word. a near-form of \"{prior}\" is exactly "
                    "right here; do not invent an unrelated name. the spelling "
                    "must change by at least one letter; returning the prior "
                    "spelling unchanged is invalid."
                    + self._taken_note(root)
                    + "\n\nreturn exactly one name."
                )
                system = self._name_system(voice)
                name = self._guarded_name(
                    system, prompt, voice["phonology"], root,
                    exempt={self._name_key(prior)},
                    must_differ_from=prior,
                )
                if not name:
                    continue
                self.store.save_text(
                    run_id, "settlement_name", subject, name,
                    {"prior": prior, "year": year, "changed": changed},
                    sid, self.provider.model, _fingerprint(system, prompt),
                )
                prior = name
                written += 1
                if on_progress:
                    on_progress(sid, name)
        return written

    def generate_exonyms(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None,
    ) -> int:
        """what each founding line calls the places within its reach.

        the observer is the FOUNDING LINE, not each settlement — 8 lines times
        their neighbours, not 60x60, because one line genuinely shares one
        mouth. reach is world.interaction_radius plus war links. the observer
        may garble the native name into its own phonology or name the place by
        its sense, in its own sounds — so obedience is checked against the
        OBSERVER's phonology, and a collision with the target's own endonym is
        exempt: a garble resembling the original is correct. everything else
        rejects as usual.
        """
        everyone = {s["id"]: s for s in self.store.settlements(run_id)}
        scoped = self.scoped(run_id, lineage)
        endonyms = self.store.existing_texts(run_id, "settlement_name")
        done = self.store.existing_texts(run_id, "exonym")
        self._seed_used(run_id)
        reach = self.store.neighbor_map(
            run_id, list(everyone.values()), self.cfg.world.interaction_radius
        )

        with self.store.conn.cursor() as cur:
            cur.execute(
                "select year, settlement_id, other_id from narrative_event "
                "where run_id = %s and type = 'settlement_conquered' "
                "order by year",
                (run_id,),
            )
            conquests = cur.fetchall()

        written = 0
        for root in sorted(reach):
            if root not in scoped:
                continue
            members = {
                sid for sid in everyone
                if self.lineage_of(everyone, sid) == root
            }
            targets = [
                t for t in sorted(reach[root])
                if f"exonym:{root}:{t}" not in done
                and endonyms.get(f"settlement:{t}")
            ]
            if not targets:
                continue

            def relation(target):
                for year, conquered, conqueror in conquests:
                    if conquered in members and conqueror == target:
                        return f"conquered your people in year {year}"
                    if conquered == target and conqueror in members:
                        return f"your people conquered it in year {year}"
                return "a neighbour within reach"

            voice = voices.get(root) or next(iter(voices.values()))
            system = self._name_system(voice)
            for target in targets:
                native_name = endonyms[f"settlement:{target}"]
                prompt = (
                    "this is another people's place, as yours speak of it. "
                    "give the name YOUR people use for it — you may garble "
                    "the native name into your own sounds, or name the place "
                    "by its sense, in your own sounds."
                    + self._taken_note(root)
                    + f"\n\n- settlement {target}: its own people call it "
                    f"\"{native_name}\"; {relation(target)}"
                    + "\n\nreturn exactly one name in this culture's voice."
                )
                name = self._guarded_name(
                    system, prompt, voice["phonology"], root,
                    exempt={self._name_key(native_name)},
                )
                if not name:
                    continue
                self.store.save_text(
                    run_id, "exonym", f"exonym:{root}:{target}", name,
                    {"target": target, "target_name": native_name},
                    root, self.provider.model, _fingerprint(system, prompt),
                )
                written += 1
                if on_progress:
                    on_progress(root, target, name)
        return written

    def generate_imposed_names(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None, fallback_only: bool = False,
    ) -> int:
        """the conqueror's official name for a place it held.

        runs after exonyms on purpose: if the conqueror's line already calls
        the place something, the imposed name may be that word or a harder,
        official form of it — imposition is how an exonym becomes paperwork.
        the subject keeps re-conquests of the same place distinct, and the
        subject settlement keeps its own name in its own records: both names
        sit side by side in flavor_text, and choosing between them is the
        renderer's rule, not a generation rule.
        """
        settlements = {s["id"]: s for s in self.store.settlements(run_id)}
        scoped = self.scoped(run_id, lineage)
        endonyms = self.store.existing_texts(run_id, "settlement_name")
        exonyms = self.store.existing_texts(run_id, "exonym")
        done = self.store.existing_texts(run_id, "imposed_name")
        self._seed_used(run_id)

        written = 0
        for interval in self.store.subjugation_intervals(run_id):
            conqueror = interval["conqueror"]
            if conqueror is None or conqueror not in scoped:
                continue
            sid = interval["settlement"]
            subject = f"imposed:{sid}:{interval['from_year']}"
            if subject in done:
                continue
            line = self.lineage_of(settlements, conqueror)
            voice = (
                voices.get(line) or voices.get(conqueror)
                or next(iter(voices.values()), None)
            )
            if voice is None:
                continue
            native = endonyms.get(f"settlement:{sid}")
            ours = exonyms.get(f"exonym:{line}:{sid}")
            span = (
                f"from year {interval['from_year']} to the end of the record"
                if interval["open"] else
                f"from year {interval['from_year']} to year {interval['to_year']}"
            )
            prompt = (
                f"settlement {sid}"
                + (f', which its own people call "{native}",' if native else "")
                + f" was held by your people {span}. give the OFFICIAL name "
                "your records impose on it — the name of a subject place, in "
                "your own tongue."
                + (f'\nyour people already call it "{ours}"; the imposed name '
                   "may be that name or a harder, official form of it."
                   if ours else "")
                + self._taken_note(line)
                + "\n\nreturn exactly one name."
            )
            system = self._name_system(voice)
            name = None if fallback_only else self._guarded_name(
                system, prompt, voice["phonology"], line,
                exempt={self._name_key(ours)} if ours else frozenset(),
            )
            generated_by = "model"
            if not name:
                name = self._fallback_new_name(voice["phonology"], subject, line)
                generated_by = "recorded_phonology_fallback"
            if not name:
                continue
            self.store.save_text(
                run_id, "imposed_name", subject, name,
                {"settlement": sid, "conqueror": conqueror,
                 "conqueror_line": line, "from_year": interval["from_year"],
                 "to_year": interval["to_year"], "open": interval["open"],
                 **({"generated_by": generated_by} if generated_by != "model" else {})},
                conqueror, ("recorded-phonology" if generated_by == "recorded_phonology_fallback" else self.provider.model), _fingerprint(system, prompt),
            )
            written += 1
            if on_progress:
                on_progress(interval, name)
        return written

    def _festival_rite_faults(
        self,
        rite: str,
        allowed_text: str,
        previous_rites: tuple[str, ...] | list[str] = (),
    ) -> list[str]:
        faults: list[str] = []
        if re.search(r"\d", rite):
            faults.append("number not supplied by the event")
        if re.search(r"[*`_]", rite):
            faults.append("markdown or chant-like invented language")

        words = set(re.findall(r"[a-z]+", rite.casefold()))
        vocabulary = english_words()
        if vocabulary:
            def known_prose_word(word: str) -> bool:
                candidates = {word}
                short_inflected_stems: set[str] = set()
                if word.endswith("ies"):
                    candidates.add(word[:-3] + "y")
                if word.endswith("es"):
                    stems = {word[:-2], word[:-1]}
                    candidates.update(stems)
                    short_inflected_stems.update(stems)
                elif word.endswith("s"):
                    stem = word[:-1]
                    candidates.add(stem)
                    short_inflected_stems.add(stem)
                if word.endswith("ing"):
                    stem = word[:-3]
                    candidates.update({stem, stem + "e"})
                    short_inflected_stems.add(stem)
                    if len(stem) > 2 and stem[-1] == stem[-2]:
                        candidates.add(stem[:-1])
                if word.endswith("ed"):
                    stem = word[:-2]
                    candidates.update({stem, stem + "e"})
                    if stem.endswith("i"):
                        candidates.add(stem[:-1] + "y")
                    if len(stem) > 2 and stem[-1] == stem[-2]:
                        candidates.add(stem[:-1])
                if word.endswith("ly"):
                    candidates.add(word[:-2])
                if word.endswith("er"):
                    candidates.update({word[:-2], word[:-1]})
                if word.endswith("ers"):
                    candidates.update({word[:-3], word[:-2]})
                if word.endswith("est"):
                    stem = word[:-3]
                    candidates.update({stem, stem + "e"})
                return (
                    any(candidate in vocabulary for candidate in candidates)
                    or any(len(stem) == 3 for stem in short_inflected_stems)
                )

            invented_words = sorted(
                word for word in words
                if len(word) >= 5 and not known_prose_word(word)
            )
            if invented_words:
                faults.append(
                    "invented prose word: " + ", ".join(invented_words)
                )
        unsupported_objects = words & {
            "bell", "bells", "glass", "metal", "mirror", "mirrors",
            "sword", "swords", "wheel", "wheels",
        }
        if unsupported_objects:
            faults.append(
                "unsupported object: " + ", ".join(sorted(unsupported_objects))
            )
        setting_words = words & {
            "beach", "cave", "caves", "coast", "creek", "creeks", "dawn",
            "desert", "dusk", "field", "forest", "grove", "hill", "island",
            "lake", "marsh", "marshes", "moon", "mountain", "ocean", "pond",
            "ponds", "pool", "pools", "rain", "river", "riverbed", "sea",
            "shore", "snow", "spring", "springs", "storm", "stream", "sun",
            "sunrise", "sunset", "swamp", "swamps", "valley", "waterfall",
            "waterfalls", "well", "wells", "wind",
        }
        if setting_words:
            faults.append(
                "unsupplied setting: " + ", ".join(sorted(setting_words))
            )
        participant_words = words & {
            "boy", "boys", "child", "children", "elder", "elders", "girl",
            "girls", "man", "men", "priest", "priests", "woman", "women",
        }
        if participant_words:
            faults.append(
                "unsupplied participant category: "
                + ", ".join(sorted(participant_words))
            )

        allowed_names = {
            token.casefold()
            for token in re.findall(r"\b[A-Z][A-Za-z'\N{RIGHT SINGLE QUOTATION MARK}-]*\b", allowed_text)
        }
        unexpected_names: set[str] = set()
        for sentence in re.split(r"(?<=[.!?])\s+", rite.strip()):
            names = list(re.finditer(
                r"\b[A-Z][A-Za-z'\N{RIGHT SINGLE QUOTATION MARK}-]*\b",
                sentence,
            ))
            first_word = re.search(r"[A-Za-z]", sentence)
            for match in names:
                if first_word and match.start() == first_word.start():
                    continue
                name = match.group(0)
                if name.casefold() not in allowed_names:
                    unexpected_names.add(name)
        if unexpected_names:
            faults.append(
                "unsupplied name: " + ", ".join(sorted(unexpected_names))
            )
        rite_words = set(re.findall(r"[a-z]+", rite.casefold()))
        for previous in previous_rites:
            previous_words = set(re.findall(r"[a-z]+", previous.casefold()))
            shared = rite_words & previous_words
            combined = rite_words | previous_words
            if len(shared) >= 8 and len(shared) / len(combined) >= 0.45:
                faults.append("rite is too similar to another festival in this line")
                break
        return faults

    def generate_festivals(
        self, run_id: int, voices: dict, on_progress=None,
        lineage: int | None = None,
    ) -> int:
        """Annual rites through which each founding line remembers its history."""
        settlements = {s["id"]: s for s in self.store.settlements(run_id)}
        allowed_roots = {
            self.lineage_of(settlements, sid)
            for sid in self.scoped(run_id, lineage)
        }
        candidates = self.store.festival_candidates(
            run_id, self.f.festivals_per_line
        )
        done = self.store.existing_texts(run_id, "festival")
        rites_by_line: dict[int, list[str]] = {}
        for stored_root, stored_rite in self.store.conn.execute(
            "select (detail->>'lineage')::int, detail->>'rite' "
            "from flavor_text where run_id=%s and kind='festival'",
            (run_id,),
        ):
            if stored_rite:
                rites_by_line.setdefault(stored_root, []).append(stored_rite)
        place_names = self.store.existing_texts(run_id, "settlement_name")
        line_names = self.store.existing_texts(run_id, "line_name")
        labels = self._label_index(run_id)
        self._seed_used(run_id)

        def place(sid: int | None) -> str:
            if sid is None:
                return "an unnamed settlement"
            return place_names.get(f"settlement:{sid}", f"settlement {sid}")

        written = 0
        for root in sorted(candidates):
            if root not in allowed_roots:
                continue
            voice = voices.get(root) or next(iter(voices.values()), None)
            if voice is None:
                continue
            system = self._name_system(voice)
            rite_system = (
                "you write an invented culture's festival rite as lived custom. "
                "write only the requested two or three concrete present-tense "
                "action sentences in the rite field; never repeat the title as "
                "the answer. describe actions only, without explaining what an "
                "action or object symbolizes, acknowledges, encourages, or causes. "
                "the supplied historical event is true and may not be changed or "
                "supplemented. do not invent names, words, chants, sounds, utterances, "
                "translations, numbers, geography, weather, crops, buildings, "
                "participant categories, or further historical details. refer to "
                "all participants only as people or families. use no markdown. ritual actions "
                "may use only generic portable objects made from stone, wood, clay, "
                "bone, shell, fiber, cord, rope, cloth, grasses, reeds, leaves, bark, "
                "sand, or water. cultural register: "
                + str(voice.get("register") or "plain and concrete")
            )
            for event in candidates[root]:
                subject = f"festival:{root}:{event['id']}"
                if subject in done:
                    continue
                if event["type"] == "settlement_conquered":
                    fact = (
                        f"in year {event['year']}, {place(event['other_id'])} "
                        f"conquered {place(event['settlement_id'])}"
                    )
                elif event["type"] == "settlement_founded":
                    fact = (
                        f"in year {event['year']}, {place(event['settlement_id'])} "
                        f"was founded from {place(event['other_id'])}"
                    )
                else:
                    custom = self._value_label(
                        labels, event["dimension"], event["to_value"]
                    )
                    fact = (
                        f"in year {event['year']}, the {event['dimension'].replace('_', ' ')} "
                        f'custom "{custom}" took root in {place(event["settlement_id"])}'
                    )
                people = line_names.get(root, f"founding line {root}")
                name_prompt = (
                    f"your people, {people}, remember this true event: {fact}. "
                    "name the annual festival that commemorates it. give a rite "
                    "name in your own tongue, not a description or a sentence."
                    + self._taken_note(root)
                    + "\n\nreturn exactly one name."
                )
                name = self._guarded_name(
                    system, name_prompt, voice["phonology"], root
                )
                if not name:
                    continue

                rite_prompt = (
                    f'the annual festival is named "{name}". it commemorates this '
                    f"true event: {fact}. write exactly two or three sentences "
                    "describing what people repeatedly do during the rite in the "
                    "present tense. invent ritual actions, but no new historical "
                    "event, person, date, number, place, cause, spoken sound, or "
                    "symbolic meaning. the rite field must begin with an action "
                    "sentence, not the festival title."
                )
                previous_rites = rites_by_line.setdefault(root, [])
                if previous_rites:
                    rite_prompt += (
                        "\n\nother festivals in this culture already use these "
                        "rites. choose different actions, objects, and sentence "
                        "structure; do not imitate them:\n- "
                        + "\n- ".join(previous_rites)
                    )
                rite = None
                note = ""
                for attempt in range(3):
                    try:
                        result = self._timed(
                            rite_system, rite_prompt + note, FESTIVAL_RITE_SCHEMA
                        )
                    except OutputLimitError:
                        self.stats["unanswered"] += 1
                        if attempt == 2:
                            break
                        self.stats["retried_batches"] += 1
                        note = "\n\nanswer immediately with only two short sentences."
                        continue
                    candidate = (result.data.get("rite") or "").strip()
                    sentences = len(re.findall(r"[.!?](?:\s|$)", candidate))
                    faults = self._festival_rite_faults(
                        candidate, f"{name} {fact} {people}", previous_rites
                    )
                    if not 2 <= sentences <= 3:
                        faults.append(
                            f"rite has {sentences} sentences instead of two or three"
                        )
                    if not faults:
                        rite = candidate
                        break
                    self.festival_rejections.append({
                        "candidate": candidate,
                        "faults": faults,
                    })
                    self.stats["festival_faults"] += 1
                    if attempt == 2:
                        break
                    self.stats["retried_batches"] += 1
                    note = (
                        "\n\nYOUR PREVIOUS ATTEMPT violated these rules: "
                        + "; ".join(faults)
                        + ". correct every violation and return only the rite."
                    )
                if not rite:
                    self.stats["dropped"] += 1
                    continue
                previous_rites.append(rite)
                self.store.save_text(
                    run_id, "festival", subject, name,
                    {
                        "lineage": root, "event_id": event["id"],
                        "event_year": event["year"],
                        "event_type": event["type"],
                        "event_settlement": event["settlement_id"],
                        "rite": rite,
                    },
                    root, self.provider.model,
                    _fingerprint(system, name_prompt, rite_system, rite_prompt),
                )
                written += 1
                if on_progress:
                    on_progress(root, event, name)
        return written

    def _myth_faults(self, text: str, true_text: str) -> list[str]:
        faults = []
        if len(text) > 800:
            faults.append("account is longer than 800 characters")
        sentences = len(re.findall(r"[.!?](?:\s|$)", text))
        if not 1 <= sentences <= 3:
            faults.append(
                f"account has {sentences} sentences instead of one to three"
            )
        if re.search(r"[*`#_]", text):
            faults.append("markdown is not allowed")

        supplied_words = set(re.findall(r"[a-z]+", true_text.casefold()))
        vocabulary = english_words()
        if vocabulary:
            def known_word(word: str) -> bool:
                if word in supplied_words or word in {
                    "anymore", "asked", "became", "began", "couldn", "fewer",
                    "heard", "oversaw", "weren",
                }:
                    return True
                candidates = {word}
                short_inflected_stems: set[str] = set()
                if word.endswith("ies"):
                    candidates.add(word[:-3] + "y")
                if word.endswith("es"):
                    stems = {word[:-2], word[:-1]}
                    candidates.update(stems)
                    short_inflected_stems.update(stems)
                elif word.endswith("s"):
                    stem = word[:-1]
                    candidates.add(stem)
                    short_inflected_stems.add(stem)
                if word.endswith("ing"):
                    stem = word[:-3]
                    candidates.update({stem, stem + "e"})
                    short_inflected_stems.add(stem)
                    if len(stem) > 2 and stem[-1] == stem[-2]:
                        candidates.add(stem[:-1])
                if word.endswith("ed"):
                    stem = word[:-2]
                    candidates.update({stem, stem + "e"})
                    if stem.endswith("i"):
                        candidates.add(stem[:-1] + "y")
                    if len(stem) > 2 and stem[-1] == stem[-2]:
                        candidates.add(stem[:-1])
                if word.endswith("ly"):
                    candidates.add(word[:-2])
                if word.endswith("er"):
                    candidates.update({word[:-2], word[:-1]})
                if word.endswith("ers"):
                    candidates.update({word[:-3], word[:-2]})
                if word.endswith("est"):
                    stem = word[:-3]
                    candidates.update({stem, stem + "e"})
                return (
                    any(candidate in vocabulary for candidate in candidates)
                    or any(len(stem) == 3 for stem in short_inflected_stems)
                )

            invented_words = sorted({
                word for word in re.findall(r"[a-z]+", text.casefold())
                if len(word) >= 5 and not known_word(word)
            })
            if invented_words:
                faults.append(
                    "invented prose word: " + ", ".join(invented_words)
                )

        invented_labels = sorted({
            label.strip()
            for label in re.findall(r"[\"“‘]([^\"”’]+)[\"”’]", text)
            if label.strip().casefold() not in true_text.casefold()
        })
        if invented_labels:
            faults.append(
                "invented quoted label: " + ", ".join(invented_labels)
            )

        supplied_numbers = set(re.findall(r"\d+", true_text))
        invented_numbers = sorted(set(re.findall(r"\d+", text)) - supplied_numbers)
        if invented_numbers:
            faults.append("unsupplied number: " + ", ".join(invented_numbers))

        count_numbers = {
            match.group(0)
            for match in re.finditer(r"\d+", true_text)
            if not re.search(
                r"settlement\s+$", true_text[max(0, match.start() - 20):match.start()],
                re.IGNORECASE,
            )
        }
        small_numbers = {
            "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4,
            "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
            "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
            "fourteen": 14, "fifteen": 15, "sixteen": 16,
            "seventeen": 17, "eighteen": 18, "nineteen": 19,
        }
        tens = {
            "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
            "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
        }

        def supplied_count_word(word: str) -> bool:
            parts = word.split("-")
            value = small_numbers.get(word, tens.get(word))
            if len(parts) == 2 and parts[0] in tens and parts[1] in small_numbers:
                value = tens[parts[0]] + small_numbers[parts[1]]
            return value is not None and str(value) in count_numbers

        allowed_names = {
            match.group(0).casefold()
            for match in re.finditer(
                r"\b[A-Z][A-Za-z'\N{RIGHT SINGLE QUOTATION MARK}-]*\b",
                true_text,
            )
        }
        unexpected_names = set()
        ordinary_starters = {
            "a", "after", "again", "an", "another", "around", "as", "at",
            "before", "by", "during", "eventually", "every", "families",
            "for", "from", "in", "it", "later", "many", "most", "not",
            "once", "only", "our", "people", "settlement", "soon", "the",
            "their", "then", "there", "they", "this", "those", "though",
            "we", "when", "with", "year", "years",
        }
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            first_word = re.search(r"[A-Za-z]", sentence)
            for match in re.finditer(
                r"\b[A-Z][A-Za-z'\N{RIGHT SINGLE QUOTATION MARK}-]*\b",
                sentence,
            ):
                name = match.group(0)
                folded = name.casefold()
                base_name = re.sub(
                    r"(?:'|\N{RIGHT SINGLE QUOTATION MARK})s$", "", folded
                )
                if first_word and match.start() == first_word.start():
                    if (
                        folded in ordinary_starters
                        or supplied_count_word(folded)
                        or folded in allowed_names
                        or base_name in allowed_names
                    ):
                        continue
                    unexpected_names.add(name)
                elif folded not in allowed_names and base_name not in allowed_names:
                    unexpected_names.add(name)
        if unexpected_names:
            faults.append(
                "unsupplied name: " + ", ".join(sorted(unexpected_names))
            )
        return faults

    def generate_myths(
        self,
        run_id: int,
        voices: dict[int, dict],
        portrait_year: int,
        lineage: int | None = None,
        on_progress=None,
    ) -> int:
        allowed = set(self.scoped(run_id, lineage))
        candidates = self.store.narrated_events_for(run_id, allowed)
        done = self.store.existing_texts(run_id, "myth")
        pending = [
            event for event in candidates
            if f"myth:{event['settlement']}:{event['id']}" not in done
        ]
        written = 0
        generated: dict[int, list[dict]] = {}
        for event in pending:
            tier = myth_tier(
                event["year"], portrait_year,
                self.f.myth_horizon_years, self.f.myth_deep_years,
            )
            event["tier"] = tier
            if tier == "accurate":
                subject = f"myth:{event['settlement']}:{event['id']}"
                self.store.save_text(
                    run_id, "myth", subject, event["true_text"],
                    {
                        "tier": tier,
                        "true_event_id": event["id"],
                        "event_year": event["year"],
                        "event_type": event["type"],
                        "portrait_year": portrait_year,
                        "remembering_settlement": event["settlement"],
                        "source_subject": event["source_subject"],
                        "true_narration": event["true_text"],
                    },
                    event["settlement"], "canonical", "canonical",
                )
                written += 1
                if on_progress:
                    on_progress(event["settlement"], event, tier, event["true_text"])
            else:
                generated.setdefault(event["settlement"], []).append(event)

        for settlement in sorted(generated):
            voice = voices.get(settlement)
            if voice is None:
                continue
            events = generated[settlement]
            for start in range(0, len(events), self.f.narration_batch_size):
                batch = events[start:start + self.f.narration_batch_size]
                system = (
                    "you retell true history as one settlement remembers it. "
                    "return only the requested remembered accounts. introduce no "
                    "new proper names, dates, separate events, invented cultural "
                    "terms, or quoted labels. use common english prose only. refer "
                    "to settlements only by supplied names or as settlement plus "
                    "its numeric id; never spell an id as a name. cultural register: "
                    + str(voice.get("register") or "plain and concrete")
                )
                lines = []
                for event in batch:
                    policy = (
                        "preserve names, date, and outcome; credit and motivation may shift"
                        if event["tier"] == "drifted"
                        else "preserve the identifiable event and names; scale, agency, and cause may become legendary"
                    )
                    lines.append(
                        f"event {event['id']} | tier {event['tier']} | {policy} | "
                        f"true narration: {event['true_text']}"
                    )
                prompt = (
                    "retell each event in one to three sentences from settlement "
                    f"{settlement}'s remembered viewpoint.\n\n" + "\n".join(lines)
                )
                expected = {event["id"]: event for event in batch}
                replies: dict[int, str] = {}
                note = ""
                for attempt in range(3):
                    try:
                        result = self._timed(
                            system, prompt + note, MYTH_BATCH_SCHEMA
                        )
                    except OutputLimitError:
                        self.stats["unanswered"] += len(expected) - len(replies)
                        if attempt == 2:
                            break
                        self.stats["retried_batches"] += 1
                        note = (
                            "\n\nanswer more briefly with one sentence per event."
                        )
                        continue
                    candidates = {
                        item.get("event_id"): (item.get("text") or "").strip()
                        for item in result.data.get("myths", [])
                        if item.get("event_id") in expected
                    }
                    failed = []
                    for event_id, event in expected.items():
                        if event_id in replies:
                            continue
                        candidate = candidates.get(event_id, "")
                        faults = (
                            self._myth_faults(candidate, event["true_text"])
                            if candidate else ["missing response"]
                        )
                        if faults:
                            self.stats["myth_faults"] += 1
                            rejection = {
                                "event_id": event_id,
                                "candidate": candidate,
                                "faults": faults,
                            }
                            self.myth_rejections.append(rejection)
                            failed.append(rejection)
                        else:
                            replies[event_id] = candidate
                    if len(replies) == len(expected) or attempt == 2:
                        break
                    self.stats["retried_batches"] += 1
                    note = (
                        "\n\nreplace every rejected account below; do not repeat its "
                        "wording or defects. use plain, unformatted common english. "
                        "add no person names, titles, quoted labels, rituals, or "
                        "cultural terms; where a person has no supplied name, say "
                        "only 'an elder' or 'the leading families'. return all "
                        "event ids. "
                        + " ".join(
                            f"event {item['event_id']} rejected "
                            f"{item['candidate']!r}: "
                            + "; ".join(item["faults"])
                            for item in failed
                        )
                    )
                for event_id, event in expected.items():
                    text = replies.get(event_id, "")
                    if not text:
                        self.stats["dropped"] += 1
                        continue
                    subject = f"myth:{settlement}:{event_id}"
                    self.store.save_text(
                        run_id, "myth", subject, text,
                        {
                            "tier": event["tier"],
                            "true_event_id": event_id,
                            "event_year": event["year"],
                            "event_type": event["type"],
                            "portrait_year": portrait_year,
                            "remembering_settlement": settlement,
                            "source_subject": event["source_subject"],
                            "true_narration": event["true_text"],
                        },
                        settlement, self.provider.model,
                        _fingerprint(system, prompt),
                    )
                    written += 1
                    if on_progress:
                        on_progress(settlement, event, event["tier"], text)
        return written

    # -- stage 4: material culture and custom descriptions -------------

    def generate_material_profiles(
        self, run_id: int, voices: dict, year: int, on_progress=None, *, roots_only=False
    ) -> int:
        """what each culture wears, holds and lives among.

        one full profile per founding line, grounded in what that line actually
        builds with and refuses to eat; daughters inherit it with a short stated
        deviation, mirroring how their voice descends. cached like everything
        else, so a second pass fills gaps only.
        """
        settlements = self.scoped(run_id, None)
        done = self.store.existing_texts(run_id, "material_profile")
        stored = dict(self.store.conn.execute(
            "select subject, detail from flavor_text where run_id = %s "
            "and kind = 'material_profile'", (run_id,),
        ).fetchall())

        by_lineage: dict[int, list[int]] = {}
        for sid, voice in voices.items():
            by_lineage.setdefault(voice["lineage"], []).append(sid)

        made = 0
        for lineage, members in sorted(by_lineage.items()):
            root_key = f"material:{lineage}"
            if root_key not in done:
                ground = self.store.material_grounding(run_id, members, year)
                voice = voices.get(lineage) or voices[members[0]]
                prompt = (
                    f"describe the material world of the people of founding line "
                    f"{lineage}, around year {year}.\n\n"
                    "FACTS FROM THEIR OWN RECORD — everything you describe must "
                    "sit with these:\n"
                    + self._grounding_lines(ground)
                    + "\nRECORDED CRAFT ANCESTRY AND AGE CONTEXT:\n"
                    + json.dumps(ground.get("_craft", {}), ensure_ascii=False)
                    + "\nSHARED AGE REACHED BY ALL CRAFTS:\n"
                    + json.dumps(ground.get("_shared_age", {}), ensure_ascii=False)
                    + f"\n  settlements in this line at this year: {len(ground['_settlements'])}\n\n"
                    f"how they speak of themselves: {voice.get('register', '')}"
                )
                result = self._timed(MATERIAL_SYSTEM, prompt, MATERIAL_SCHEMA).data
                self.store.save_text(
                    run_id, "material_profile", root_key, result["feel"],
                    {**result, "grounding": ground, "lineage": lineage,
                     "portrait_year": year, "interpretation": True},
                    lineage, self.provider.model, _fingerprint(MATERIAL_SYSTEM, prompt),
                )
                stored[root_key] = {**result, "grounding": ground}
                done[root_key] = result["feel"]
                made += 1
                if on_progress:
                    on_progress(lineage, None, result["feel"])

            if roots_only:
                continue
            parent = stored.get(root_key) or {}
            for sid in sorted(members):
                key = f"material:{sid}"
                if sid == lineage or key in done:
                    continue
                prompt = (
                    f"settlement {sid} walked out of this line and kept its things, "
                    "but not exactly. state the drift in two or three sentences — a "
                    "different fastening, a fabric they stopped making, a vessel "
                    "shape that changed. it must still be obviously the same "
                    "people's belongings.\n\nwhat the line owns:\n"
                    + json.dumps(
                        {k: v for k, v in parent.items() if k != "grounding"}, indent=2
                    )
                )
                result = self._timed(
                    MATERIAL_SYSTEM, prompt, MATERIAL_DEVIATION_SCHEMA
                ).data
                self.store.save_text(
                    run_id, "material_profile", key, result["deviations"],
                    {"inherits": lineage, "deviations": result["deviations"]},
                    sid, self.provider.model, _fingerprint(MATERIAL_SYSTEM, prompt),
                )
                made += 1
                if on_progress:
                    on_progress(lineage, sid, result["deviations"])
        return made

    def material_for(self, run_id: int, settlement: int, settlements: dict) -> dict:
        """a settlement's material profile: its line's, plus its own drift."""
        stored = dict(self.store.conn.execute(
            "select subject, detail from flavor_text where run_id = %s "
            "and kind = 'material_profile'", (run_id,),
        ).fetchall())
        lineage = self.lineage_of(settlements, settlement)
        base = dict(stored.get(f"material:{lineage}") or {})
        own = stored.get(f"material:{settlement}") or {}
        if own.get("deviations"):
            base["deviations"] = own["deviations"]
        return base

    def describe_customs(
        self, run_id: int, voices: dict, variants: list[dict], year: int,
        on_progress=None,
    ) -> int:
        """a custom described in its culture's register, among its own things."""
        settlements = self.scoped(run_id, None)
        done = self.store.existing_texts(run_id, "custom_description")
        pending = [
            v for v in variants
            if f"custom:{v['dimension']}:{v['id']}" not in done
            and v["born_in"] in settlements
        ]
        if not pending:
            return 0

        # Variant IDs are unique only within a dimension; each reply uses that ID.
        by_lineage_and_dimension: dict[tuple[int, str], list[dict]] = {}
        for v in pending:
            key = (self.lineage_of(settlements, v["born_in"]), v["dimension"])
            by_lineage_and_dimension.setdefault(key, []).append(v)

        written = 0
        size = max(1, self.f.description_batch_size)
        for (lineage, _dimension), group in sorted(by_lineage_and_dimension.items()):
            voice = voices.get(lineage) or next(iter(voices.values()))
            material = self.material_for(run_id, lineage, settlements)
            system = (
                "you are describing the practices of one invented culture from the "
                "inside — how a thing is actually done, by people with these "
                "belongings, in this place.\n\n"
                f"{NO_REAL_WORLD}\n\n"
                f"HOW THEY SPEAK OF THEMSELVES: {voice.get('register', '')}\n\n"
                "WHAT THEY OWN AND WEAR — every description must be performed by "
                "people dressed and equipped like this:\n"
                + json.dumps(
                    {k: v for k, v in material.items() if k != "grounding"}, indent=2
                )
                + "\n\nthree or four sentences per custom. describe the doing of it: "
                "who acts, what they hold, what is worn, what is said or withheld. "
                "no history, no origins, no comparisons to other cultures, no "
                "moralising. use the custom's own name, never a translation of it."
            )
            for i in range(0, len(group), size):
                chunk = group[i : i + size]
                lines = [
                    f"- variant_id {v['id']}: the {v['dimension'].replace('_', ' ')} "
                    f'called "{v["label"]}", kept by {v["peak"]} people at its height'
                    for v in chunk
                ]
                prompt = (
                    f"describe these {len(lines)} customs.\n\n" + "\n".join(lines)
                    + f"\n\nreturn exactly {len(lines)} descriptions, one per variant_id."
                )
                result = self._timed(system, prompt, DESCRIPTIONS_SCHEMA)
                by_id = {v["id"]: v for v in chunk}
                for item in result.data.get("descriptions", []):
                    v = by_id.get(item.get("variant_id"))
                    text = (item.get("description") or "").strip()
                    if v is None or not text:
                        continue
                    self.store.save_text(
                        run_id, "custom_description",
                        f"custom:{v['dimension']}:{v['id']}", text,
                        {"dimension": v["dimension"], "label": v["label"],
                         "lineage": lineage},
                        v["born_in"], self.provider.model, "",
                    )
                    del by_id[v["id"]]  # Later duplicate replies are already cached.
                    written += 1
                    if on_progress:
                        on_progress(v, text)
        return written

    # -- stage 3: event narrations -------------------------------------

    def narrate_events(
        self, run_id: int, from_year: int, to_year: int, per_type: int,
        on_progress=None,
    ) -> int:
        """one cached sentence per selected event, in batches by year.

        batched by neighbouring years rather than by lineage: a chronicle reads
        in time order, and a model that can see the year either side of an event
        writes sentences that sit together instead of five unrelated facts that
        happen to share a decade.
        """
        events = self.store.chronicle_events(run_id, from_year, to_year, per_type)
        self._figures = {
            int(subject.split(":", 1)[1]): text
            for subject, text in self.store.existing_texts(run_id, "figure_name").items()
        }
        self._event_principals = self.store.principals_of(
            run_id, [e["id"] for e in events]
        )
        done = self.store.existing_texts(run_id, "event_narration")
        pending = [e for e in events if f"event:{e['id']}" not in done]
        if not pending:
            return 0

        written = 0
        size = max(1, self.f.narration_batch_size)
        for i in range(0, len(pending), size):
            chunk = pending[i : i + size]
            facts = {e["id"]: self._event_facts(e) for e in chunk}
            accepted = self._narrate_batch(chunk, facts, note="")

            # one retry, with the offending nouns quoted and the allowlist
            # restated — the same policy leaks and collisions get
            bad = {
                eid: self.narration_faults(text, facts[eid][1], facts[eid][2])
                for eid, text in accepted.items()
            }
            bad = {eid: f for eid, f in bad.items() if f}
            if bad:
                self.stats["narration_faults"] += len(bad)
                self.stats["retried_batches"] += 1
                again = [e for e in chunk if e["id"] in bad]
                offences = "; ".join(
                    f"for event {eid}: {', '.join(f_[:3])}" for eid, f_ in list(bad.items())[:5]
                )
                retried = self._narrate_batch(again, facts, note=(
                    "YOUR PREVIOUS ATTEMPT STATED THINGS THE RECORD DOES NOT "
                    f"CONTAIN. {offences}. every name and every number in a "
                    "sentence must appear in that event's own facts above — not "
                    "in another event's, and not from anywhere else. figures of "
                    "standing have no names yet; call them by role."
                ))
                for eid, text in retried.items():
                    if not self.narration_faults(text, facts[eid][1], facts[eid][2]):
                        accepted[eid] = text
                        bad.pop(eid, None)

            by_id = {e["id"]: e for e in chunk}
            for event in chunk:
                eid = event["id"]
                sentence = accepted.get(eid, "").strip()
                source = "model"
                if not sentence or eid in bad:
                    # a dull true sentence beats a vivid false one
                    sentence = self._template_sentence(event)
                    source = "template"
                    self.stats["narrations_templated"] += 1
                self.store.save_text(
                    run_id, "event_narration", f"event:{eid}", sentence,
                    {"year": event["year"], "type": event["type"], "source": source},
                    event.get("settlement_id"), self.provider.model,
                    _fingerprint(NARRATION_SYSTEM, facts[eid][0]),
                )
                written += 1
                if on_progress:
                    on_progress(event, sentence)
        return written

    def _narrate_batch(self, chunk: list[dict], facts: dict, note: str) -> dict:
        """one request; returns event_id -> sentence for whatever came back."""
        if not chunk:
            return {}
        lines = [facts[e["id"]][0] for e in chunk]
        prompt = (
            f"chronicle the years {chunk[0]['year']}–{chunk[-1]['year']} of this "
            "world. write one sentence for each event below, in the order given.\n\n"
            + "\n\n".join(lines)
            + f"\n\nreturn exactly {len(chunk)} sentences, one per event_id, none "
            "omitted. use ONLY the names and numbers written above — repeat every "
            "number as digits exactly as given, never spelled out, never rounded "
            "or recomputed."
        )
        if note:
            prompt = f"{prompt}\n\n{note}"
        result = self._timed(NARRATION_SYSTEM, prompt, NARRATION_SCHEMA)
        out = {}
        for item in result.data.get("narrations", []):
            sentence = (item.get("sentence") or "").strip()
            if sentence:
                out[item.get("event_id")] = sentence
        self.stats["unanswered"] += sum(1 for e in chunk if e["id"] not in out)
        return out

    # -- stage 3b: documentary sections --------------------------------

    @staticmethod
    def _numbers_in(text: str) -> set[str]:
        """digit runs, so the guard compares what a narrator would read out."""
        import re

        return set(re.findall(r"\d+(?:\.\d+)?", text or ""))

    def documentary_sections(
        self, run_id: int, from_year: int, to_year: int, sections: int,
        per_type: int, on_progress=None,
    ) -> int:
        """one cached voice-over paragraph per span of the window.

        synthesizes ONLY the already-guarded event narrations: the narrate
        stage is where facts are checked against the record, so this stage
        never sees raw events and cannot restate what narration already
        rejected.
        """
        events = self.store.chronicle_events(run_id, from_year, to_year, per_type)
        narrated = self.store.existing_texts(run_id, "event_narration")
        told = [
            (e, narrated[f"event:{e['id']}"])
            for e in events
            if f"event:{e['id']}" in narrated
        ]
        if not told:
            raise ValueError(
                f"no event narrations cached for years {from_year}–{to_year} — "
                "run `mores flavor narrate` over the window first"
            )

        count = max(1, sections)
        window = f"{from_year}-{to_year}"
        done = self.store.existing_texts(run_id, "documentary_section")
        span_years = max(1, -(-(to_year - from_year + 1) // count))
        written = 0
        for index in range(count):
            subject = f"doc:{window}:{index:02d}"
            if subject in done:
                continue
            span_from = from_year + index * span_years
            if span_from > to_year:
                break
            span_to = min(to_year, span_from + span_years - 1)
            sentences = [s for e, s in told if span_from <= e["year"] <= span_to]
            if not sentences:
                continue
            source_text = "\n".join(sentences)
            prompt = (
                f"the chronicle of years {span_from}–{span_to}, "
                f"section {index + 1} of {count}:\n\n{source_text}\n\n"
                "write this section's voice-over."
            )
            result = self._timed(DOCUMENTARY_SYSTEM, prompt, DOCUMENTARY_SCHEMA)
            title = (result.data.get("title") or "").strip()
            narration = (result.data.get("narration") or "").strip()

            # a narrator may restate any year of its own span and the section
            # numbering without "inventing" a number; everything else must
            # come from the sentences
            allowed = self._numbers_in(source_text)
            allowed.update(str(y) for y in range(span_from, span_to + 1))
            allowed.update({str(index + 1), str(count)})
            invented = self._numbers_in(narration) - allowed
            if narration and invented:
                self.stats["narration_faults"] += 1
                self.stats["retried_batches"] += 1
                retry = self._timed(DOCUMENTARY_SYSTEM, prompt + (
                    "\n\nYOUR PREVIOUS ATTEMPT USED NUMBERS THE RECORD DOES "
                    f"NOT CONTAIN: {', '.join(sorted(invented)[:5])}. every "
                    "number must appear in the sentences above, exactly as "
                    "written."
                ), DOCUMENTARY_SCHEMA)
                title = (retry.data.get("title") or "").strip() or title
                narration = (retry.data.get("narration") or "").strip()
                invented = self._numbers_in(narration) - allowed

            source = "model"
            if not narration or invented:
                # a dull true section beats a vivid false one
                narration = " ".join(sentences)
                title = title or f"years {span_from}–{span_to}"
                source = "template"
                self.stats["narrations_templated"] += 1
            self.store.save_text(
                run_id, "documentary_section", subject, narration,
                {"from_year": from_year, "to_year": to_year,
                 "span_from": span_from, "span_to": span_to, "index": index,
                 "title": title, "source": source},
                None, self.provider.model,
                _fingerprint(DOCUMENTARY_SYSTEM, prompt),
            )
            written += 1
            if on_progress:
                on_progress(index, span_from, span_to, title)
        return written

    # -- stage 3d: one myth against the record --------------------------

    def _substitute_settlement_names(self, text: str, names: dict, year: int) -> str:
        """replace 'settlement N' in older generated prose with era names.

        narrations and myths were generated under the chronicle's
        numbered-settlements policy; quoting them verbatim taught the myth
        narrator to say the numbers too. the numbers were never diegetic.
        """
        import re

        def swap(match: "re.Match[str]") -> str:
            sid = int(match.group(1))
            name = self._name_at(names, sid, year)
            return name if not name.startswith("settlement ") else match.group(0)

        return re.sub(r"[Ss]ettlement (\d+)", swap, text)

    def documentary_myth(
        self, run_id: int, settlement: int, event_id: int, on_progress=None,
    ) -> int:
        """three movements: the telling, the record, the distance.

        requires the remember pass (the myth) — the narration and raw event
        supply the record side.
        """
        with self.store.conn.cursor() as cur:
            cur.execute(
                "select text, detail from flavor_text where run_id=%s and "
                "kind='myth' and subject=%s",
                (run_id, f"myth:{settlement}:{event_id}"),
            )
            row = cur.fetchone()
        if row is None:
            raise ValueError(
                f"no myth cached for settlement {settlement}, event {event_id} "
                "— run `mores flavor remember` first"
            )
        myth_text, myth_detail = row[0], row[1] or {}

        with self.store.conn.cursor() as cur:
            cur.execute(
                "select id, year, type, settlement_id, other_id, dimension, "
                "from_value, to_value, detail, "
                "coalesce((select jsonb_object_agg(c.cause, c.weight) "
                "from narrative_cause c where c.event_id = e.id), '{}'::jsonb) "
                "as causes from narrative_event e "
                "where run_id=%s and id=%s",
                (run_id, event_id),
            )
            columns = [d.name for d in cur.description]
            event_row = cur.fetchone()
        if event_row is None:
            raise ValueError(f"no event {event_id} in run {run_id}")
        event = dict(zip(columns, event_row))

        names = self.store.settlement_names_through(run_id)
        labels = self._label_index(run_id)
        figures = {
            int(s.split(":", 1)[1]): t
            for s, t in self.store.existing_texts(run_id, "figure_name").items()
        }
        principals = self.store.principals_of(run_id, [event_id])
        fact = self._story_fact(event, names, labels, figures, principals)
        narration = self.store.existing_texts(run_id, "event_narration").get(
            f"event:{event_id}", ""
        )
        teller = self._name_at(names, settlement, myth_detail.get(
            "portrait_year", event["year"]))
        tier = myth_detail.get("tier", "remembered")
        gap_years = myth_detail.get("portrait_year", event["year"]) - event["year"]

        myth_text = self._substitute_settlement_names(
            myth_text, names, event["year"])
        narration = self._substitute_settlement_names(
            narration, names, event["year"])
        material = (
            f"the remembering culture: {teller}\n"
            f"memory tier: {tier}; generations passed: about {gap_years} years\n\n"
            f"THE MYTH AS TOLD:\n{myth_text}\n\n"
            f"THE RECORD:\n{fact}"
            + (f"\nchronicle sentence: {narration}" if narration else "")
        )
        movements = ["THE TELLING", "THE RECORD", "THE DISTANCE"]
        window = f"m{settlement}:{event_id}"
        done = self.store.existing_texts(run_id, "documentary_section")
        written = 0
        for index, movement in enumerate(movements):
            subject = f"doc:{window}:{index:02d}"
            if subject in done:
                continue
            prompt = (
                f"{material}\n\nwrite movement {index + 1}, {movement}."
            )
            result = self._timed(MYTH_DOC_SYSTEM, prompt, DOCUMENTARY_SCHEMA)
            title = (result.data.get("title") or "").strip()
            text = (result.data.get("narration") or "").strip()
            allowed = self._numbers_in(material)
            allowed.update({str(index + 1), "3"})
            invented = self._numbers_in(text) - allowed
            if "%" in text and "%" not in material:
                invented.add("a computed percentage")
            if text and invented:
                self.stats["narration_faults"] += 1
                retry = self._timed(MYTH_DOC_SYSTEM, prompt + (
                    "\n\nYOUR PREVIOUS ATTEMPT STATED FIGURES THE MATERIAL "
                    f"DOES NOT CONTAIN: {', '.join(sorted(invented)[:5])}."
                ), DOCUMENTARY_SCHEMA)
                title = (retry.data.get("title") or "").strip() or title
                text = (retry.data.get("narration") or "").strip()
                invented = self._numbers_in(text) - allowed
                if "%" in text and "%" not in material:
                    invented.add("a computed percentage")
            source = "model"
            if not text or invented:
                text = (myth_text if index == 0 else fact) + "."
                title = title or movement.title()
                source = "template"
                self.stats["narrations_templated"] += 1
            self.store.save_text(
                run_id, "documentary_section", subject, text,
                {"from_year": event["year"], "to_year": event["year"],
                 "span_from": event["year"], "span_to": event["year"],
                 "index": index, "settlement": settlement,
                 "settlement_name": teller, "event_id": event_id,
                 "myth": True, "tier": tier, "title": title, "source": source},
                settlement, self.provider.model,
                _fingerprint(MYTH_DOC_SYSTEM, prompt),
            )
            written += 1
            if on_progress:
                on_progress(index, movement, title)
        return written

    # -- stage 3c: one settlement's story, names resolved ---------------

    @staticmethod
    def _name_at(names: dict, sid: int | None, year: int) -> str:
        """the era-appropriate name of a settlement, or its plain number."""
        if sid is None:
            return "an unknown party"
        best = None
        for as_of, name in names.get(sid, []):
            if as_of <= year:
                best = name
        return best or f"settlement {sid}"

    @staticmethod
    def saga_call_names(full_names: list[str]) -> list[str]:
        """short, mutually distinct call-names for a saga's cast.

        the naming pass escapes collisions by growing tails, so full names
        are 70-character near-twins; a drama introduces the full name once
        and then uses a call-name. take each name's leading segments,
        extending word by word until every cast member is distinct."""
        words = [n.replace("-", " ").split() for n in full_names]
        shorts = [w[0] for w in words]
        if len(set(shorts)) == len(shorts):
            return shorts
        # colliding first words: the collision-escape grows TAILS, so the
        # last word is where near-twins differ — first plus last, then
        # first plus second-plus-last as the final resort
        shorts = [w[0] if len(w) == 1 else f"{w[0]} {w[-1]}" for w in words]
        if len(set(shorts)) == len(shorts):
            return shorts
        return [
            w[0] if len(w) < 3 else f"{w[0]} {w[1]} {w[-1]}" for w in words
        ]

    def _saga_cast(
        self, run_id: int, events: list[dict], names_index, figures: dict
    ) -> tuple[list[str], dict]:
        """CAST fact lines for a saga: the highest-standing named figure
        per settlement across the span's events, with call-names."""
        principals = self.store.principals_of(run_id, [e["id"] for e in events])
        best: dict[int, tuple[float, int]] = {}
        with self.store.conn.cursor() as cur:
            cur.execute(
                "select agent_id, settlement_id, max(standing) from "
                "narrative_principal where run_id = %s and event_id = any(%s) "
                "group by 1, 2", (run_id, [e["id"] for e in events]),
            )
            for agent, settlement, standing in cur.fetchall():
                if figures.get(int(agent)) and (
                    settlement not in best or standing > best[settlement][0]
                ):
                    best[settlement] = (standing, int(agent))
        cast = [(s, a) for s, (_, a) in sorted(best.items())]
        fulls = [figures[a] for _, a in cast]
        shorts = self.saga_call_names(fulls)
        lines, called = [], {}
        for (settlement, agent), full, short in zip(cast, fulls, shorts):
            home = names_index(settlement)
            lines.append(
                f"THE CAST: {full} of {home}, called {short} — use the full "
                f"name once, then always {short}."
            )
            called[agent] = short
        return lines, called

    def _eras_of_span(
        self, run_id: int, settlement: int, span_from: int, span_to: int
    ) -> list[str]:
        """AGE fact lines for a section: which era(s) rule the span, with
        the ladder's style and vocabulary so the narration inhabits them."""
        timeline = self.store.era_timeline(run_id, settlement)
        ladder = {e.name: e for e in self.cfg.advancement.eras}
        current = self.cfg.advancement.era_name(0) if ladder else None
        spans: list[tuple[int, str]] = []
        for year, era in timeline:
            if year <= span_from:
                current = era
            elif year <= span_to:
                spans.append((year, era))
        out = []
        segments = ([(span_from, current)] if current else []) + spans
        for year, era in segments:
            rung = ladder.get(era)
            detail = (
                f" — the world of this age: {rung.style}; its words: "
                f"{rung.vocabulary}" if rung else ""
            )
            out.append(
                f"THE AGE from year {year}: this settlement lives in {era}"
                f"{detail}. describe dwellings, tools, work and skylines as "
                f"belonging to this age — never an earlier one, unless the "
                f"record names ruins."
            )
        return out

    def _story_fact(self, event, names, labels, figures, principals) -> str:
        """one dense, name-resolved line of record for the storyteller."""
        year = event["year"]
        dim = event.get("dimension")
        me = self._name_at(names, event["settlement_id"], year)
        detail = event.get("detail") or {}

        def label(value):
            if value is None:
                return None
            text = str(value)
            if "#" in text:
                try:
                    return labels.get((dim, int(text.split("#", 1)[1])), text)
                except ValueError:
                    return text
            return text

        other = (self._name_at(names, event["other_id"], year)
                 if event.get("other_id") is not None else None)
        # conquest and liberation are directional: settlement_id is the one it
        # HAPPENED TO. an ambiguous "with" here made the model narrate a
        # settlement's own fall as its victory.
        if event["type"] == "settlement_conquered" and other:
            bits = [f"year {year}: {me} was conquered by {other}"]
        elif event["type"] == "settlement_freed" and other:
            bits = [f"year {year}: {me} freed itself from {other}"]
        # eras are named ages, never tier digits — "entered tier 3" reads as
        # a count, and the number guard would rightly reject it downstream
        elif event["type"] == "era_entered":
            era = detail.get("era", "a new age")
            was = detail.get("previous_era")
            bits = [f"year {year}: {me} entered {era}"]
            if was and was != era:
                bits.append(f"leaving {was} behind")
        elif event["type"] == "era_lost":
            held = detail.get("previous_era", "its age")
            fell_to = detail.get("era", "an earlier age")
            bits = [f"year {year}: {me} lost {held} and fell back to {fell_to}"]
        else:
            bits = [f"year {year}: {event['type'].replace('_', ' ')} — {me}"]
            if other:
                bits.append(f"with {other}")
        if dim:
            fv, tv = label(event.get("from_value")), label(event.get("to_value"))
            if fv or tv:
                bits.append(f"{dim}: {fv or '—'} -> {tv or '—'}")
        # settlement ids masquerading as numbers get resolved to names, never
        # handed to the storyteller as digits ("conqueror 24" reads as a count)
        id_keys = {"conqueror", "conquered"}
        for key in id_keys & set(detail.keys()):
            try:
                party = self._name_at(names, int(detail[key]), year)
            except (TypeError, ValueError):
                continue
            bits.append(f"{key} {party}")
        numbers = {
            k: self._number(v) for k, v in detail.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)
            and k not in self._DETAIL_HIDDEN and k not in id_keys
        }
        if numbers:
            bits.append(", ".join(f"{k} {v}" for k, v in sorted(numbers.items())))
        led = [figures.get(a) for a in principals.get(event["id"], [])
               if figures.get(a)]
        if led:
            bits.append("led by " + " and ".join(led[:2]))
        causes = event.get("causes") or {}
        if causes:
            top = max(causes, key=causes.get)
            bits.append(f"mainly by {top.replace('_', ' ')}")
        return "; ".join(bits)

    def documentary_story(
        self, run_id: int, settlement: int, from_year: int, to_year: int,
        sections: int, on_progress=None, register: str = "story",
        briefs: list[str] | None = None,
    ) -> int:
        """a story-first documentary script: one settlement as protagonist.

        the dry chronicle stays the source of truth; this stage retells the
        settlement's own events with names resolved and a storyteller's
        register, still bound to the record's names and numbers.
        """
        events = self.store.settlement_events(run_id, settlement, from_year, to_year)
        if not events:
            raise ValueError(
                f"no recorded events for settlement {settlement} in "
                f"{from_year}–{to_year}"
            )
        names = self.store.settlement_names_through(run_id)
        labels = self._label_index(run_id)
        figures = {
            int(subject.split(":", 1)[1]): text
            for subject, text in self.store.existing_texts(run_id, "figure_name").items()
        }
        principals = self.store.principals_of(run_id, [e["id"] for e in events])

        count = max(1, sections)
        window = f"s{settlement}:{from_year}-{to_year}"
        done = self.store.existing_texts(run_id, "documentary_section")
        span_years = max(1, -(-(to_year - from_year + 1) // count))
        hero = self._name_at(names, settlement, to_year)
        titles_used: list[str] = []
        written = 0
        for index in range(count):
            subject = f"doc:{window}:{index:02d}"
            if subject in done:
                continue
            span_from = from_year + index * span_years
            if span_from > to_year:
                break
            span_to = min(to_year, span_from + span_years - 1)
            span_events = [e for e in events if span_from <= e["year"] <= span_to]
            if not span_events:
                continue

            weigh = _saga_event_weight if register == "saga" else _story_event_weight
            # a saga act gets a TIGHT sheet: 120 events of ambient history
            # around 8 conflict beats reads as fog, and the writer answers
            # fog with atmosphere. give it the spine and it must dramatize.
            cap = (min(self.f.story_events_max, 25) if register == "saga"
                   else self.f.story_events_max)
            span_events = select_story_events(span_events, cap, weight=weigh)
            pivotal = max(span_events, key=weigh)
            fact_lines = []
            # THE AGE comes first: the writer's language must modernize
            # with the eras — the first era-arc film described a starfaring
            # society in founding-age words because the script never saw
            # the ages turn.
            for span_era in self._eras_of_span(
                run_id, settlement, span_from, span_to
            ):
                fact_lines.append(span_era)
            if register == "saga" and span_events:
                cast_lines, _ = self._saga_cast(
                    run_id, span_events,
                    lambda s: self._name_at(names, s, span_to) or f"settlement {s}",
                    figures,
                )
                fact_lines.extend(cast_lines)
            for e in span_events:
                line = self._story_fact(e, names, labels, figures, principals)
                if e is pivotal and weigh(pivotal) > 0:
                    line = "PIVOTAL — this event anchors the section: " + line
                fact_lines.append(line)
            facts = "\n".join(fact_lines)
            system = SAGA_SYSTEM if register == "saga" else DOCUMENTARY_STORY_SYSTEM
            ask = ("write this act of the saga." if register == "saga"
                   else "write this part's voice-over.")
            brief = ""
            if briefs and index < len(briefs) and briefs[index]:
                brief = f"\n\nDIRECTOR'S BRIEF — this act is: {briefs[index]}"
            if titles_used:
                brief += ("\n\ntitles already used by earlier acts — never "
                          "reuse or echo them: " + "; ".join(titles_used))
            prompt = (
                f"the story of {hero}, part {index + 1} of {count}, covering "
                f"years {span_from}–{span_to}.{brief}\n\n"
                f"the record:\n{facts}\n\n{ask}"
            )
            result = self._timed(system, prompt, DOCUMENTARY_SCHEMA)
            title = (result.data.get("title") or "").strip()
            narration = (result.data.get("narration") or "").strip()

            def story_faults(text: str) -> set[str]:
                allowed = self._numbers_in(facts)
                allowed.update(str(y) for y in range(span_from, span_to + 1))
                allowed.update({str(index + 1), str(count)})
                faults = self._numbers_in(text) - allowed
                if "%" in text and "%" not in facts:
                    faults.add("a computed percentage")
                return faults

            invented = story_faults(narration)
            if narration and invented:
                self.stats["narration_faults"] += 1
                self.stats["retried_batches"] += 1
                retry = self._timed(system, prompt + (
                    "\n\nYOUR PREVIOUS ATTEMPT STATED FIGURES THE RECORD DOES "
                    f"NOT CONTAIN: {', '.join(sorted(invented)[:5])}. every "
                    "number must appear in the record above, exactly as "
                    "written, and percentages are never computed."
                ), DOCUMENTARY_SCHEMA)
                title = (retry.data.get("title") or "").strip() or title
                narration = (retry.data.get("narration") or "").strip()
                invented = story_faults(narration)

            source = "model"
            if not narration or invented:
                # a dull true section beats a vivid false one
                narration = " ".join(
                    self._story_fact(e, names, labels, figures, principals) + "."
                    for e in span_events
                )
                title = title or f"years {span_from}–{span_to}"
                source = "template"
                self.stats["narrations_templated"] += 1
            self.store.save_text(
                run_id, "documentary_section", subject, narration,
                {"from_year": from_year, "to_year": to_year,
                 "span_from": span_from, "span_to": span_to, "index": index,
                 "settlement": settlement, "settlement_name": hero,
                 "title": title, "source": source},
                settlement, self.provider.model,
                _fingerprint(system, prompt),
            )
            written += 1
            titles_used.append(title)
            if on_progress:
                on_progress(index, span_from, span_to, title)
        return written

    def _label_index(self, run_id: int) -> dict:
        with self.store.conn.cursor() as cur:
            cur.execute(
                "select dimension, variant_id, label from trait_variant where run_id = %s",
                (run_id,),
            )
            return {(d, v): label for d, v, label in cur.fetchall()}

    # facts the chronicle may state, and nothing else -------------------

    # detail keys that are bookkeeping rather than history, or that would put a
    # LATER year in a sentence dated earlier (a chronicle written in 636 citing
    # a confirmation in 661 reads as an error even though the record holds it)
    _DETAIL_HIDDEN = {"permanent", "confirmed_in", "absent_years", "from_tier", "to_tier"}

    # exactly which detail fields each kind of event may state, and whether the
    # figures of standing are material to it.
    #
    # showing a field the sentence should not use is an invitation to use it: a
    # divergence event carries `conqueror` and `conquered` as CONTEXT for why the
    # cultures parted, and the model dutifully wrote "settlement 12 conquered
    # settlement 59" inside a sentence about divergence. the fix is not another
    # guard, it is not putting the field in front of it.
    _FIELDS = {
        "settlement_conquered": (("killed", "tribute"), True),
        "settlement_freed": (("years_held",), True),
        "trait_majority_gained": (("holders", "population"), True),
        "trait_majority_lost": (("holders", "population"), False),
        "trait_extinct": (("peak_practitioners",), False),
        "mutation_survived": (("holders",), False),
        "culture_converged": (("shared_customs", "of"), False),
        "culture_diverged": (("shared_customs", "of"), False),
    }

    @staticmethod
    def _number(value) -> str:
        """numbers reach the prompt already rounded, as digits.

        the model spelled a raw float out as "sixty-three point five five zero
        four five two seven seven two eight two one one units". a chronicle does
        not compute; it repeats. so the arithmetic happens here and the guard
        rejects any figure that was not handed over.
        """
        if isinstance(value, bool):
            return str(value)
        if isinstance(value, float):
            if value != value or value in (float("inf"), float("-inf")):
                return "0"
            if 0 < abs(value) < 1:
                return f"{round(value * 100)}%"
            return str(round(value))
        return str(value)

    def _event_facts(self, event: dict) -> tuple[str, set[str], set[str]]:
        """one event as facts, plus exactly what the sentence is allowed to say.

        the allowlists are per EVENT, not per world. `Pritha Klunu Drinu` is a
        real name in this world and was still a fabrication in a dowry event —
        a world-wide allowlist would have waved it through.

        causes stay weighted rather than resolved to a winner: migration is
        diffuse and cumulative and never wins a share-of-holders vote, so a
        sentence built from the top cause alone erases it from the history of a
        world it demonstrably shapes.
        """
        numbers: set[str] = set()
        names: set[str] = set()
        whole: list[str] = []

        def num(value) -> str:
            text = self._number(value)
            numbers.update(re.findall(r"\d+", text))
            return text

        parts = [f"event_id {event['id']}, year {num(event['year'])}: {event['type']}"]
        role = {
            "settlement_conquered": ("the settlement that was conquered",
                                     "the settlement that conquered it"),
            "settlement_freed": ("the settlement that was freed",
                                 "the settlement that had held it"),
        }.get(event["type"], ("settlement", "the other settlement"))

        if event.get("settlement_id") is not None:
            parts.append(f"{role[0]}: settlement {num(event['settlement_id'])}")
        if event.get("other_id") is not None:
            parts.append(f"{role[1]}: settlement {num(event['other_id'])}")
        # the direction is stated, not left to be inferred from the type name.
        # holding `shared_customs` and `of` with no verb, the model described the
        # measurement instead of the event: "settlement 11 and settlement 37
        # shared 2 customs out of 7" for a DIVERGENCE reads as convergence.
        direction = {
            "culture_diverged": "these two cultures grew APART from each other",
            "culture_converged": "these two cultures grew ALIKE",
        }.get(event["type"])
        if direction:
            parts.append(direction)
        # eras are named ages; the tiers behind them are bookkeeping and stay
        # out of the sentence (a chronicle says "the age of iron", never "tier 2")
        if event["type"] in ("era_entered", "era_lost"):
            era_detail = event.get("detail") or {}
            era, was = era_detail.get("era"), era_detail.get("previous_era")
            if event["type"] == "era_entered" and era:
                line = f'the settlement entered the age called "{era}"'
                if was and was != era:
                    line += f', leaving "{was}" behind'
                parts.append(line)
            elif event["type"] == "era_lost" and era:
                line = f'the settlement fell back to the age called "{era}"'
                if was and was != era:
                    line = (
                        f'the settlement lost the age called "{was}" and '
                        f'fell back to "{era}"'
                    )
                parts.append(line)
            for age in (era, was):
                if age:
                    whole.append(str(age))
                    names.update(re.findall(r"[A-Za-z][A-Za-z\']*", str(age)))
        if event.get("dimension"):
            parts.append(f"custom of {event['dimension'].replace('_', ' ')}")
        for key, label in (("from_name", "from"), ("to_name", "to")):
            value = event.get(key)
            if value:
                parts.append(f'{label} the custom named "{value}"')
                whole.append(str(value))
                names.update(re.findall(r"[A-Za-z][A-Za-z\']*", str(value)))
        # magnitude is deliberately omitted: it means a share for one type and a
        # body count for another, and handing a writer a bare "magnitude 1"
        # produced "with a magnitude of 1" in the prose. every type's magnitude
        # already appears in detail under a name that says what it is.

        # causes as WORDS. given as numbers, 1.0 came back as "drift at 1%" and
        # 0.61 as a percentage of something unnamed. a chronicle says "mainly"
        # and "partly"; the weights are for ranking, not for printing.
        causes = event.get("causes") or {}
        if causes:
            def strength(weight):
                return "mainly" if weight >= 0.6 else ("partly" if weight >= 0.25 else "slightly")
            ranked = sorted(causes.items(), key=lambda kv: -kv[1])
            parts.append("causes: " + ", ".join(
                f"{strength(w)} {c.replace('_', ' ')}" for c, w in ranked
            ))

        # each figure spelled out with its unit. "holders 63, population 127"
        # became "63% held the original custom and 127% of the population".
        phrasing = {
            "holders": "kept by {} people",
            "population": "in a settlement of {} people",
            "killed": "{} killed",
            "tribute": "{} taken in tribute",
            "years_held": "held for {} years",
            "peak_practitioners": "kept by {} people at its height",
            "shared_customs": "{} customs shared",
            "of": "out of {} customs in all",
            "conqueror": "the conquering settlement was {}",
            "conquered": "the conquered settlement was {}",
        }
        allowed_fields, participants_matter = self._FIELDS.get(
            event["type"], (tuple(), False)
        )
        detail = event.get("detail") or {}
        said = []
        for key in allowed_fields:
            if key not in detail or isinstance(detail[key], bool):
                continue
            template = phrasing.get(key)
            said.append(
                template.format(num(detail[key])) if template
                else f"{key.replace('_', ' ')} {num(detail[key])}"
            )
        if said:
            parts.append("; ".join(said))

        # until figures have names of their own, they are roles — and they are
        # only mentioned where they did something. named on every event, "the
        # prominent elders and leading families participated" became a tic on
        # half the chronicle.
        if participants_matter and event.get("principals"):
            # only the figures recorded on THIS event, and only those the flavour
            # pass has actually named. an unnamed figure stays a role — the gap
            # is what produced Kaelen and Lyra out of nothing.
            here_named = [
                self._figures.get(a) for a in self._event_principals.get(event["id"], [])
            ]
            here_named = [n for n in here_named if n]
            if here_named:
                whole.extend(here_named)
                for person in here_named:
                    names.update(re.findall(r"[A-Za-z][A-Za-z']*", person))
                parts.append(
                    "led by " + ", ".join(here_named)
                    + " — these are the only people you may name"
                )
            else:
                count = num(event["principals"])
                parts.append(
                    f"{count} figures of high standing led this, and THEY HAVE NO "
                    "NAMES — call them by role only (a prominent elder, the "
                    "leading families); never invent a name"
                )

        # the allowlist, stated. leaving it implicit meant the model learned it
        # only by being corrected — which is what a 47% retry burn is.
        parts.append(
            "the ONLY proper nouns this sentence may contain: "
            + (", ".join(f'"{w}"' for w in whole) if whole else "none at all")
            + ". the ONLY numbers it may contain: "
            + ", ".join(sorted(numbers, key=lambda n: (len(n), n)))
        )
        return "- " + "; ".join(parts), numbers, names

    # words that read as names but are ordinary prose at a sentence start
    _SENTENCE_STARTERS = {
        "Settlement", "Settlements", "The", "A", "An", "In", "This", "That",
        "Their", "Its", "It", "After", "Following", "During", "By", "Both",
        "Neither", "When", "While", "Roughly", "About", "Nearly", "Some",
    }
    _NUMBER_WORDS = re.compile(
        r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
        r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
        r"thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)\b",
        re.IGNORECASE,
    )

    def narration_faults(
        self, sentence: str, numbers: set[str], names: set[str]
    ) -> list[str]:
        """everything in a sentence that the event's own record does not support."""
        faults = []
        vocabulary = english_words()
        text = sentence or ""
        # a capitalised word is only ordinary english where a sentence begins.
        # mid-sentence it is a name, and the dictionary is no defence: `Lyra`,
        # `Sorin` and `Elara` are all web2 entries, and all three were invented
        # people the record never held.
        starts = {0} | {m.end() for m in re.finditer(r"(?:^|[.!?])\s+", text)}
        for match in re.finditer(r"\b[A-Z][A-Za-z']*\b", text):
            token = match.group(0)
            if token in self._SENTENCE_STARTERS:
                continue
            if match.start() in starts and token.replace("'", "").lower() in vocabulary:
                continue
            if token in names or any(token in n or n in token for n in names):
                continue
            faults.append(f'"{token}" is a name this event\'s record does not contain')
        for figure in re.findall(r"\d+", sentence or ""):
            if figure not in numbers:
                faults.append(f'"{figure}" is a figure this event\'s record does not contain')
        spelled = self._NUMBER_WORDS.search(sentence or "")
        if spelled:
            faults.append(
                f'"{spelled.group(0)}" spells a number out; numbers must be '
                f"repeated as digits exactly as given"
            )
        return sorted(set(faults))

    def _template_sentence(self, event: dict) -> str:
        """a plain, true sentence built from the record alone.

        the chronicle must never contain a false sentence. a dull one is the
        acceptable failure, so this is the floor when the model cannot produce a
        supported one in two attempts.
        """
        year = event["year"]
        here, other = event.get("settlement_id"), event.get("other_id")
        custom = event.get("to_name") or event.get("from_name")
        dimension = (event.get("dimension") or "").replace("_", " ")
        detail = event.get("detail") or {}
        causes = event.get("causes") or {}
        top = max(causes, key=causes.get).replace("_", " ") if causes else None

        if event["type"] in {"trade_route_opened", "trade_route_closed", "outbreak", "epidemic_ended", "disease_deaths", "era_entered", "era_lost"}:
            from .narrative import NarrativeEvent, narrate
            return narrate(NarrativeEvent(year=year, type=event["type"], settlement=here, other=other, detail=detail))
        if event["type"] == "settlement_conquered":
            killed = self._number(detail.get("killed", event.get("magnitude") or 0))
            return f"In {year}, settlement {other} conquered settlement {here}, killing {killed}."
        if event["type"] == "settlement_freed":
            held = self._number(detail.get("years_held", event.get("magnitude") or 0))
            return (f"In {year}, settlement {here} broke free of settlement {other} "
                    f"after {held} years.")
        if event["type"] == "trait_extinct":
            peak = self._number(detail.get("peak_practitioners", 0))
            return (f"In {year}, the {dimension} \"{custom}\" passed out of practice "
                    f"entirely, having once been kept by {peak} people.")
        if event["type"] == "mutation_survived":
            holders = self._number(detail.get("holders", 0))
            kept = f", kept by {holders} people" if detail.get("holders") else ""
            return (f"In {year}, the {dimension} \"{custom}\" had held in settlement "
                    f"{here} long enough to count as established{kept}.")
        if event["type"] == "trait_majority_gained":
            holders = self._number(detail.get("holders", 0))
            because = f", by {top}" if top else ""
            return (f"In {year}, most of settlement {here} kept the {dimension} "
                    f"\"{custom}\"{because}, {holders} people in all.")
        if event["type"] == "trait_majority_lost":
            holders = self._number(detail.get("holders", 0))
            because = f", by {top}" if top else ""
            return (f"In {year}, the {dimension} \"{custom}\" fell out of majority "
                    f"use in settlement {here}{because}, leaving {holders} who kept it.")
        shared = detail.get("shared_customs")
        outof = detail.get("of")
        together = ""
        if shared is not None and outof:
            together = (f", holding {self._number(shared)} customs in common "
                        f"out of {self._number(outof)}")
        if event["type"] == "culture_converged":
            because = f", by {top}" if top else ""
            return (f"In {year}, settlements {here} and {other} had grown alike "
                    f"in their customs{because}{together}.")
        if event["type"] == "culture_diverged":
            because = f", by {top}" if top else ""
            return (f"In {year}, settlements {here} and {other} had grown apart "
                    f"in their customs{because}{together}.")
        # every type the sim emits has a template above; this is the floor for a
        # type added later, and it says plainly that it has none yet
        return (f"In {year}, an event of kind {event['type']} was recorded"
                + (f" in settlement {here}" if here is not None else "") + ".")

    def _timed(self, system: str, prompt: str, schema: dict):
        """every provider call goes through here, so cost and latency are
        measured rather than guessed at."""
        import time

        started = time.perf_counter()
        if schema is NAME_SCHEMA:
            budget = min(self.f.max_tokens, 256)
        elif schema is FESTIVAL_RITE_SCHEMA:
            budget = min(self.f.max_tokens, 1024)
        elif schema is MATERIAL_SCHEMA:
            budget = min(self.f.max_tokens, 3072)
        else:
            budget = self.f.max_tokens
        try:
            result = self.provider.complete(system, prompt, schema, budget)
        except ProviderError:
            elapsed = time.perf_counter() - started
            self.stats["calls"] += 1
            self.stats["seconds"] += elapsed
            self.stats["latencies"].append(round(elapsed, 2))
            raise
        elapsed = time.perf_counter() - started
        self.stats["calls"] += 1
        self.stats["seconds"] += elapsed
        self.stats["latencies"].append(round(elapsed, 2))
        self.stats["input_tokens"] += result.input_tokens
        self.stats["output_tokens"] += result.output_tokens
        return result
