"""self-describing names for generated film artifacts.

a browsable artifact must say what it is in Finder without a lookup table:
`act2-shot03-gate-breach.mp4`, never `section-01.mp4`. names derive from the
storyboard — the single manifest — so every pipeline stage agrees.
"""

from __future__ import annotations

import re
from pathlib import Path

# words that describe the camera or add nothing at a glance
_NOISE = {
    "wide", "medium", "close", "closeup", "close-up", "shot", "angle", "view",
    "the", "a", "an", "of", "in", "on", "at", "with", "and", "its", "his",
    "her", "their", "is", "are", "from", "to", "over", "under", "inside",
}


def slug(text: str, words: int = 3) -> str:
    """a short kebab slug from the first meaningful words of a description."""
    cleaned = re.sub(r"[^a-z0-9\s-]", "", (text or "").lower())
    picked = [w for w in cleaned.split() if w not in _NOISE][:words]
    return "-".join(picked) or "scene"


def film_name(title: str) -> str:
    """`the-pact-of-4613-a-scene` — the cut is named after the film, never
    after the pipeline stage that wrote it."""
    cleaned = re.sub(r"[^a-z0-9\s-]", " ", (title or "").lower())
    return "-".join(cleaned.split()) or "film"


def shot_name(act_index: int, shot_index: int, scene: str) -> str:
    """`act2-shot03-gate-breach` — sortable, self-describing."""
    return f"act{act_index + 1}-shot{shot_index:02d}-{slug(scene)}"


def artifact_name(name: str) -> str:
    """A saved name is a filename component, never a path or a control line."""
    if (not isinstance(name, str) or not name or name in {'.', '..'}
            or any(char in '/\\' or ord(char) < 32 or ord(char) == 127 for char in name)):
        raise ValueError('unsafe film artifact name')
    return name


def artifact_path(root: Path, folder: str, name: str, suffix: str) -> Path:
    """Keep a film artifact beneath its selected root, without following links.

    The root is an explicit CLI destination. Its artifact directories and files
    cannot redirect reads, overwrites or rerolls through preexisting symlinks.
    External renderers still require the owner to keep this directory private
    while they run; their pathname interfaces cannot prevent concurrent swaps.
    """
    root = Path(root).resolve()
    directory = root
    for component in (() if folder == '.' else folder.split('/')):
        directory /= artifact_name(component)
        if directory.is_symlink():
            raise ValueError('unsafe film artifact path')
    target = directory / artifact_name(artifact_name(name) + suffix)
    if directory.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError('unsafe film artifact path')
    return target


def board_names(board: dict) -> list[str]:
    """every shot's name, in film order, from a storyboard dict."""
    names = []
    for act in board["acts"]:
        for i, shot in enumerate(act["shots"]):
            names.append(artifact_name(shot.get("name")
                         or shot_name(act["index"], i, shot["scene"])))
    return names
