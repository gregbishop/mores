"""the narrator never reads markup aloud — offline, no model.

a finished film shipped with the narrator saying "asterisk found asterisk"
because the script writer emphasized words markdown-style and the voice
stage read the text verbatim.
"""

from mores.voice import spoken


def test_markup_is_never_spoken():
    assert spoken("It *found* them.") == "It found them."
    assert spoken("what it *was*, and **is**") == "what it was, and is"
    assert spoken("plain words stay plain") == "plain words stay plain"
    assert spoken("under_scores and `ticks` and ~waves~") == (
        "underscores and ticks and waves"
    )
