#
# media-tools
# Copyright (C) 2019-2026 Olivier Korach
# mailto:olivier.korach AT gmail DOT com
#
# This program is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 3 of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public License
# along with this program; if not, write to the Free Software Foundation,
# Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
#
"""Tests of the audio library tool"""

import os
import platform
import shutil
from pathlib import Path
from unittest import mock

import pytest

import mediatools.audio_lib as ad
import mediatools.utilities as util
import utilities.file as fil

SONG = "it/song.mp3"
TITLE = "Love Is Stronger Than Pride"
ARTIST = "Sade"


def test_changed_drive() -> None:
    """Changed drive"""
    if platform.system() != "Windows":
        pytest.skip("The drives are a Windows feature")
    original_file = os.path.abspath(SONG)
    moved_file = "Z" + original_file[1:]
    assert os.path.normcase(ad.search_on_other_drives(moved_file)) == os.path.normcase(original_file)
    moved_file = "Z:\\foo.txt"
    assert ad.search_on_other_drives(moved_file) is None


def test_fix_symlink(tmp_path: Path) -> None:
    """Fix symlink"""
    if platform.system() != "Windows":
        pytest.skip("The shortcuts (.lnk) are a Windows feature")
    symlink = str(tmp_path / "shortcut.lnk")
    util.set_debug_level(5)
    original_file = os.path.abspath(SONG)
    moved_file = "Z" + original_file[1:]
    f = fil.File(moved_file)
    f.create_link(symlink)
    assert os.path.normcase(ad.fix_symlink(symlink, moved_file)) == os.path.normcase(original_file)
    f2 = fil.File(symlink)
    assert os.path.normcase(f2.read_link()) == os.path.normcase(original_file)


def test_fix_symlink_2(tmp_path: Path) -> None:
    """Fix symlink 2"""
    if platform.system() != "Windows":
        pytest.skip("The shortcuts (.lnk) are a Windows feature")
    symlink = str(tmp_path / "shortcut.lnk")
    moved_file = "doesnotexit.txt"
    f = fil.File(moved_file)
    f.create_link(symlink)
    assert ad.fix_symlink(symlink, moved_file) is None


def run_lib(directory: Path) -> None:
    """Runs the tool on a directory"""
    with mock.patch("sys.argv", ["audio-lib", str(directory)]), pytest.raises(SystemExit) as e:
        ad.main()
    assert e.value.code == 0


def names(directory: Path) -> list[str]:
    """Returns the sorted names of the files of a directory"""
    return sorted(f.name for f in directory.iterdir())


def tagged(title: str | None, artist: str | None) -> object:
    """Mocks the reading of the tags: every audio file has this title and artist"""

    def get_tags(self: object) -> None:
        """Sets the tags"""
        self.title, self.artist = title, artist

    return mock.patch.object(ad.audio.AudioFile, "get_tags", autospec=True, side_effect=get_tags)


def links(target: str) -> object:
    """Mocks the links: the .lnk files are links to the target"""
    return mock.patch.multiple(fil, is_link=lambda f: f.endswith(".lnk"), read_link=lambda _: target)


def test_rename_from_the_tags(tmp_path: Path) -> None:
    """Real file: it is renamed '<title> - <artist>' from its tags, and a second run changes nothing"""
    shutil.copy(SONG, tmp_path / "original.mp3")
    for _ in range(2):
        run_lib(tmp_path)
        assert names(tmp_path) == [f"{TITLE} - {ARTIST}.mp3"]


@pytest.mark.parametrize(("title", "artist"), [(None, None), ("Title", None), (None, "Artist"), ("", "")])
def test_no_rename_without_title_and_artist(tmp_path: Path, title: str | None, artist: str | None) -> None:
    """A file without title or artist keeps its name"""
    (tmp_path / "original.mp3").write_text("x")
    with tagged(title, artist):
        run_lib(tmp_path)
    assert names(tmp_path) == ["original.mp3"]


def test_forbidden_characters(tmp_path: Path) -> None:
    """The characters not allowed in file names are replaced"""
    (tmp_path / "original.mp3").write_text("x")
    with tagged("Who?", "AC/DC"):
        run_lib(tmp_path)
    assert names(tmp_path) == ["Who_ - AC_DC.mp3"]


def test_rename_never_overwrites(tmp_path: Path) -> None:
    """2 files with the same tags: the second one keeps its name"""
    for name in ("a.mp3", "b.mp3"):
        (tmp_path / name).write_text(name)
    with tagged("T", "A"):
        run_lib(tmp_path)
    assert len(names(tmp_path)) == 2
    assert "T - A.mp3" in names(tmp_path)
    assert sorted(f.read_text() for f in tmp_path.iterdir()) == ["a.mp3", "b.mp3"]


def test_link_to_a_moved_file_is_fixed_and_copied(tmp_path: Path) -> None:
    """The link is rewritten (not the file it targeted) and the target is copied with its own extension"""
    library, elsewhere = tmp_path / "library", tmp_path / "elsewhere"
    library.mkdir()
    elsewhere.mkdir()
    target = elsewhere / "target.flac"
    target.write_text("sound")
    link = library / "shortcut.lnk"
    link.write_text("link")
    moved = str(tmp_path / "moved.flac")
    with (
        tagged("T", "A"),
        links(moved),
        mock.patch.object(ad, "search_on_other_drives", return_value=str(target)) as search,
        mock.patch.object(fil, "create_link") as create,
        mock.patch.object(ad.metacopy, "copy_date_and_geotag"),
    ):
        run_lib(library)
    search.assert_called_once_with(moved)
    create.assert_called_once_with(str(target), str(link))
    assert (library / "T - A.flac").read_text() == "sound"


def test_link_to_a_lost_file_is_kept(tmp_path: Path) -> None:
    """A link whose target can't be found is left as is, without error"""
    (tmp_path / "shortcut.lnk").write_text("link")
    with links(str(tmp_path / "lost.mp3")), mock.patch.object(ad, "search_on_other_drives", return_value=None):
        run_lib(tmp_path)
    assert names(tmp_path) == ["shortcut.lnk"]


def test_existing_copy_is_not_overwritten(tmp_path: Path) -> None:
    """The copy of a link target doesn't replace an existing file"""
    target = tmp_path / "target.mp3"
    target.write_text("new")
    library = tmp_path / "library"
    library.mkdir()
    (library / "T - A.mp3").write_text("old")
    (library / "shortcut.lnk").write_text("link")
    with tagged("T", "A"), links(str(target)):
        run_lib(library)
    assert (library / "T - A.mp3").read_text() == "old"
