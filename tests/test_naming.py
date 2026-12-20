"""artifact names must describe content, never be bare indexes."""

from __future__ import annotations

from mores.naming import board_names, shot_name, slug
import pytest


def test_slug_drops_camera_words_and_noise():
    assert slug("Wide: A flat, ochre plain under dawn light") == "flat-ochre-plain"
    assert slug("Close-up: Hands counting clay tokens") == "hands-counting-clay"
    assert slug("") == "scene"


def test_shot_name_is_sortable_and_self_describing():
    name = shot_name(1, 3, "Medium: Warriors breach the gate at night")
    assert name == "act2-shot03-warriors-breach-gate"
    assert not name.split("-")[-1].isdigit(), "a name must not end in a bare index"


def test_board_names_prefers_stored_names():
    board = {"acts": [{"index": 0, "shots": [
        {"scene": "A river at dawn", "name": "act1-shot00-river-dawn"},
        {"scene": "Boats on the water"},
    ]}]}
    assert board_names(board) == [
        "act1-shot00-river-dawn", "act1-shot01-boats-water",
    ]


def test_film_name_is_the_whole_title_kebabbed():
    from mores.naming import film_name
    assert film_name("the pact of 4613 — a scene") == "the-pact-of-4613-a-scene"
    assert film_name("") == "film"


@pytest.mark.parametrize('name', ['../outside', '/outside', r'..\outside', '.', '..',
                                  'line\nbreak', 'line\rbreak', 'nul\0byte', 42])
def test_saved_board_names_reject_unsafe_filename_components(name):
    with pytest.raises(ValueError, match='artifact'):
        board_names({'acts': [{'index': 0, 'shots': [{'name': name, 'scene': 'River'}]}]})


def test_artifact_path_preserves_manual_names_and_rejects_symlinks(tmp_path):
    from mores.naming import artifact_path

    film = tmp_path / 'film'
    frames = film / 'keyframes'
    frames.mkdir(parents=True)
    assert artifact_path(film, 'keyframes', "Owner's opening (2)", '.png') == frames / "Owner's opening (2).png"
    outside = tmp_path / 'outside.png'
    outside.write_bytes(b'sentinel')
    (frames / 'linked.png').symlink_to(outside)
    with pytest.raises(ValueError, match='artifact'):
        artifact_path(film, 'keyframes', 'linked', '.png')
    (film / 'clips').symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match='artifact'):
        artifact_path(film, 'clips', 'outside', '.mp4')
    assert outside.read_bytes() == b'sentinel'
