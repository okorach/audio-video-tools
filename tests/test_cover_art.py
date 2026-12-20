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

"""Tests of the album covers and of the album-art tool. The internet is never accessed: MusicBrainz, Deezer and iTunes are mocked"""

import argparse
import concurrent.futures
import io
import json
import os
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import mutagen
import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.mp4 import MP4
from PIL import Image

import mediatools.utilities as util
from mediatools import album_art, cover_art

HTTP_GET = cover_art._http_get  # The real function: the tests mock it


def picture(width: int = 800, height: int = 800, image_format: str = "JPEG") -> bytes:
    """Returns an image of a size"""
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "red").save(buffer, format=image_format)
    return buffer.getvalue()


def size_of(data: bytes) -> tuple[int, int]:
    """Returns the size of an image"""
    with Image.open(io.BytesIO(data)) as img:
        return img.size


def song(file: Path, **tags: str) -> str:
    """Generates a short real audio file, in the format of its extension, with tags"""
    metadata = [arg for key, value in tags.items() for arg in ("-metadata", f"{key}={value}")]
    command = [util.get_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=duration=0.5", *metadata, str(file)]
    subprocess.run(command, check=True, capture_output=True)
    return str(file)


def embedded(file: str) -> list[bytes]:
    """Returns the pictures embedded in an audio file"""
    extension = file.rsplit(".", maxsplit=1)[-1]
    if extension == "mp3":
        return [frame.data for frame in ID3(file).getall("APIC")]
    if extension == "flac":
        return [p.data for p in FLAC(file).pictures]
    if extension == "m4a":
        return [bytes(c) for c in MP4(file).tags.get("covr", [])]
    return mutagen.File(file).get("metadata_block_picture", [])


def answer(payload: dict) -> bytes:
    """Returns the content of the answer to a search"""
    return json.dumps(payload).encode()


@pytest.fixture(name="stores", autouse=True)
def fixture_stores() -> Iterator[mock.MagicMock]:
    """Mocks the requests to Deezer and iTunes: nothing is found"""
    with mock.patch.object(cover_art, "_http_get", return_value=b"{}") as get:
        yield get


@pytest.fixture(name="musicbrainz")
def fixture_musicbrainz() -> Iterator[mock.MagicMock]:
    """Mocks the search and the download of covers: one release of 'Love Deluxe' by Sade with a square cover"""
    release = {"id": "id1", "title": "Love Deluxe", "artist-credit-phrase": "Sade"}
    with (
        mock.patch.object(cover_art.musicbrainzngs, "search_releases", return_value={"release-list": [release]}) as search,
        mock.patch.object(cover_art.musicbrainzngs, "get_image_front", return_value=picture(1200, 1200)) as image,
    ):
        search.image = image
        yield search


@pytest.mark.parametrize("extension", ["mp3", "flac", "m4a", "ogg", "opus"])
def test_embed_cover_replaces_the_picture(tmp_path: Path, extension: str) -> None:
    """The cover is embedded in the supported formats, replaces the former one, and the tags and dates are kept"""
    file = song(tmp_path / f"a.{extension}", album="Love Deluxe", artist="Sade")
    os.utime(file, (1_000_000_000, 1_000_000_000))
    for size in (100, 600):
        assert cover_art.embed_cover(file, picture(size, size))
    assert len(embedded(file)) == 1
    assert os.stat(file).st_mtime == pytest.approx(1_000_000_000)
    assert cover_art.identify_album([file]) == ("Sade", "Love Deluxe")


def test_embed_cover_unsupported_or_broken(tmp_path: Path) -> None:
    """A format that can't hold a cover and an invalid file are failures"""
    for name in ("a.ac3", "a.flac", "a.m4a"):
        (tmp_path / name).write_text("not audio")
        assert not cover_art.embed_cover(str(tmp_path / name), picture())


def test_make_cover_crops_to_the_size() -> None:
    """Any image becomes a JPEG of the requested size"""
    cover = cover_art.make_cover(picture(900, 500, "PNG"))
    assert size_of(cover) == (600, 600)
    assert cover.startswith(b"\xff\xd8")


@pytest.mark.parametrize(("data", "expected"), [(picture(500, 500), True), (picture(500, 490), True), (picture(500, 400), False), (b"<html>", False)])
def test_is_square(data: bytes, expected: bool) -> None:
    """Square images, within a small tolerance"""
    assert cover_art.is_square(data) is expected


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ([("Album", "", "A"), ("Album", "", "A"), ("", "", "")], ("A", "Album")),
        ([("Album", "AA", "x"), ("album (Remastered)", "AA", "y")], ("AA", "Album")),
        ([("Album", "", "x"), ("Album", "", "y")], (cover_art.VARIOUS_ARTISTS, "Album")),
        ([("Album", "", "A"), ("Other", "", "A")], None),
        ([("Album", "", "A"), ("", "", "A")], None),
        ([("Album", "", "")], None),
    ],
)
def test_identify_album(tags: list[tuple[str, str, str]], expected: tuple[str, str] | None) -> None:
    """The files must clearly be from a single album"""
    with mock.patch.object(cover_art, "_read_album_tags", side_effect=tags):
        assert cover_art.identify_album([f"{i}.mp3" for i in range(len(tags))]) == expected


def test_download_cover_only_accepts_the_same_album_and_a_square_image(musicbrainz: mock.MagicMock) -> None:
    """Other albums, other artists, missing and non square covers are skipped"""
    releases = [
        {"id": "other-title", "title": "Love Deluxe Live", "artist-credit-phrase": "Sade"},
        {"id": "other-artist", "title": "Love Deluxe", "artist-credit-phrase": "Someone"},
        {"id": "no-cover", "title": "Love Deluxe", "artist-credit-phrase": "Sade"},
        {"id": "not-square", "title": "Love deluxe!", "artist-credit-phrase": "Sade"},
        {"id": "good", "title": "LOVE DELUXE (Remastered)", "artist-credit-phrase": "Sade"},
    ]
    musicbrainz.return_value = {"release-list": releases}
    musicbrainz.image.side_effect = [cover_art.musicbrainzngs.ResponseError(), picture(1000, 600), picture(300, 300)]
    cover = cover_art.download_cover("Sade", "Love Deluxe [2000]")
    assert size_of(cover) == (600, 600)
    assert [c.args[0] for c in musicbrainz.image.call_args_list] == ["no-cover", "not-square", "good"]
    musicbrainz.assert_called_once_with(artist="Sade", release="Love Deluxe", limit=10)


def test_download_cover_failures(musicbrainz: mock.MagicMock) -> None:
    """No cover when nothing matches or the network fails"""
    assert cover_art.download_cover("Sade", "Promise") is None
    musicbrainz.side_effect = cover_art.musicbrainzngs.NetworkError()
    assert cover_art.download_cover("Sade", "Love Deluxe") is None


def test_download_cover_from_deezer(musicbrainz: mock.MagicMock, stores: mock.MagicMock) -> None:
    """Without a cover on MusicBrainz, the one of the album with the exact name on Deezer is used, never a placeholder or another album"""
    musicbrainz.image.side_effect = cover_art.musicbrainzngs.ResponseError()
    albums = [
        {"title": "Love Deluxe", "artist": {"name": "Sade"}, "cover_xl": "https://x/images/cover//1000.jpg"},
        {"title": "Love Deluxe (Anniversary)", "artist": {"name": "Sade"}, "cover_xl": "https://x/anniversary.jpg"},
        {"title": "Promise", "artist": {"name": "Sade"}, "cover_xl": "https://x/promise.jpg"},
        {"title": "Love Deluxe", "artist": {"name": "Sade"}, "cover_xl": "https://x/album.jpg"},
    ]
    stores.side_effect = [answer({"data": albums}), picture(1000, 1000)]
    assert size_of(cover_art.download_cover("Sade", "Love Deluxe")) == (600, 600)
    assert [c.args[0] for c in stores.call_args_list] == [cover_art._DEEZER_URL, "https://x/album.jpg"]


def test_download_cover_from_itunes(musicbrainz: mock.MagicMock, stores: mock.MagicMock) -> None:
    """When MusicBrainz and Deezer fail, the large cover of iTunes is used. Failed and non square downloads are skipped"""
    musicbrainz.side_effect = cover_art.musicbrainzngs.NetworkError()
    albums = [{"artistName": "Sade", "collectionName": "Love Deluxe", "artworkUrl100": f"https://x/{i}/100x100bb.jpg"} for i in range(3)]
    stores.side_effect = [
        OSError("unreachable"),
        answer({"results": albums}),
        TimeoutError(),
        picture(1000, 600),
        picture(1200, 1200),
    ]
    assert size_of(cover_art.download_cover("Sade", "Love Deluxe")) == (600, 600)
    assert stores.call_args.args[0] == "https://x/2/1200x1200bb.jpg"


def test_http_get() -> None:
    """Only HTTPS resources are read, with the parameters in the URL"""
    with mock.patch.object(cover_art.urllib.request, "urlopen") as urlopen:
        urlopen.return_value.__enter__.return_value.read.return_value = b"data"
        assert HTTP_GET("https://x/search", {"q": "a b"}) == b"data"
    assert urlopen.call_args.args[0].full_url == "https://x/search?q=a+b"
    with pytest.raises(ValueError, match="HTTPS"):
        HTTP_GET("file:///etc/passwd")


def test_download_stores_the_cover_and_applies_it(tmp_path: Path, musicbrainz: mock.MagicMock) -> None:
    """A folder without JPG gets '<artist> - <album>.cover.jpg' in 600x600, embedded in its files. The next run uses it without the internet"""
    files = [song(tmp_path / f"{i}.mp3", album="Love Deluxe", artist="Sade") for i in range(2)]
    assert cover_art.apply_album_art([str(tmp_path)])
    cover = (tmp_path / "Sade - Love Deluxe.cover.jpg").read_bytes()
    assert size_of(cover) == (600, 600)
    assert all(embedded(f) == [cover] for f in files)
    assert cover_art.apply_album_art(files, force=True)
    musicbrainz.assert_called_once()


@pytest.mark.parametrize(
    ("images", "used"),
    [
        (["x.jpg"], "x.jpg"),
        (["a.jpg", "Cover.JPG"], "Cover.JPG"),
        (["cover.jpg", "folder.jpeg"], "folder.jpeg"),
        (["a.jpg", "b.jpg"], None),
        (["a.jpg", "X - Y.cover.jpg"], "X - Y.cover.jpg"),
        (["X - Y.cover.jpg", "folder.jpg"], "folder.jpg"),
        (["X - Y.cover.jpg", "X - Z.cover.jpg"], None),
    ],
)
def test_folder_cover_uses_the_jpg_of_the_folder(tmp_path: Path, musicbrainz: mock.MagicMock, images: list[str], used: str | None) -> None:
    """The JPG of the folder is used and not modified, without searching the internet"""
    for i, name in enumerate(images):
        (tmp_path / name).write_bytes(picture(100 + i, 100 + i))
    with mock.patch.object(cover_art, "make_cover", side_effect=lambda data, _: data):
        cover = cover_art.folder_cover(str(tmp_path), [])
    assert cover == (None if used is None else (tmp_path / used).read_bytes())
    musicbrainz.assert_not_called()


def test_cover_file_name_has_no_forbidden_character() -> None:
    """The characters forbidden in file names are replaced"""
    assert cover_art.cover_file_name("AC/DC", 'Who: "Made" Who?') == "AC_DC - Who_ _Made_ Who_.cover.jpg"


def test_each_folder_has_its_cover(tmp_path: Path, musicbrainz: mock.MagicMock) -> None:
    """The folders are processed one by one: a folder without any cover makes the command fail, the others are done"""
    found, unknown = tmp_path / "found", tmp_path / "unknown"
    found.mkdir()
    unknown.mkdir()
    good = song(found / "a.mp3", album="Love Deluxe", artist="Sade")
    untagged = song(unknown / "b.mp3")
    assert not cover_art.apply_album_art([str(tmp_path)])
    assert len(embedded(good)) == 1
    assert embedded(untagged) == []
    assert not list(unknown.glob("*.jpg"))
    musicbrainz.assert_called_once()


def test_given_image_is_applied(tmp_path: Path, musicbrainz: mock.MagicMock) -> None:
    """An image given as input is used for all the files, at the --scale size, and nothing is downloaded"""
    file = song(tmp_path / "a.mp3")
    image = tmp_path / "art.png"
    image.write_bytes(picture(1000, 700, "PNG"))
    with mock.patch("sys.argv", ["album-art", "--scale", "300x300", str(image), file]):
        album_art.main()
    assert size_of(embedded(file)[0]) == (300, 300)
    musicbrainz.assert_not_called()


@pytest.mark.parametrize("names", [["a.jpg", "b.jpg", "a.mp3"], ["a.jpg"], ["bad.jpg", "a.mp3"], ["a.txt"]])
def test_album_art_errors(tmp_path: Path, names: list[str]) -> None:
    """Several images, no audio file or an invalid image: exit code 1"""
    for name in names:
        (tmp_path / name).write_bytes(b"x")
    argv = ["album-art", *[str(tmp_path / n) for n in names]]
    with mock.patch("sys.argv", argv), pytest.raises(SystemExit) as e:
        album_art.main()
    assert e.value.code == 1


@pytest.mark.parametrize("value", ["600", "0x600", "axb"])
def test_invalid_size(value: str) -> None:
    """Invalid --scale values are rejected"""
    with pytest.raises(argparse.ArgumentTypeError):
        album_art.parse_size(value)


@pytest.fixture(name="recordings", autouse=True)
def fixture_recordings() -> Iterator[mock.MagicMock]:
    """Mocks the search of tracks and the download of the covers of albums on MusicBrainz: nothing is found"""
    with (
        mock.patch.object(cover_art.musicbrainzngs, "search_recordings", return_value={"recording-list": []}) as search,
        mock.patch.object(cover_art.musicbrainzngs, "get_release_group_image_front", return_value=picture(1200, 1200)) as image,
    ):
        search.image = image
        yield search


def recording(title: str, *releases: tuple[str, str, str, list[str]], artist: str = "Sade") -> dict:
    """Returns a recording found by MusicBrainz, with its releases (release group id, type, date, secondary types)"""
    release_list = [
        {"title": "x", "date": date, "release-group": {"id": group, "primary-type": kind, "secondary-type-list": secondary}}
        for group, kind, date, secondary in releases
    ]
    return {"title": title, "artist-credit-phrase": artist, "release-list": release_list}


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Sade - Smooth Operator.mp3", ("Sade", "Smooth Operator")),
        ("01. Sade - Smooth Operator.m4a", ("Sade", "Smooth Operator")),
        ("D:/Music/12 - Sade - Smooth Operator - Live.mp3", ("Sade", "Smooth Operator - Live")),
        ("Sade - Smooth Operator.before_volume.mp3", ("Sade", "Smooth Operator")),
        ("311 - Amber.mp3", ("311", "Amber")),
        ("50 Cent - Candy Shop.mp3", ("50 Cent", "Candy Shop")),
        ("Smooth Operator.mp3", None),
        ("Sade - .mp3", None),
    ],
)
def test_guess_track(name: str, expected: tuple[str, str] | None) -> None:
    """The artist and the title come from the file name, without the track number"""
    assert cover_art.guess_track(name) == expected


def test_guess_cover_musicbrainz_uses_the_oldest_album_only(recordings: mock.MagicMock) -> None:
    """Singles, compilations and live albums are ignored, other artists and titles too, and the oldest album with a square cover is used"""
    recordings.return_value = {
        "recording-list": [
            recording("Smooth Operator", ("single", "Single", "1984", []), ("best", "Album", "1994", ["Compilation"])),
            recording("Smooth Operator (Remastered)", ("late", "Album", "2000", []), ("early", "Album", "1984-10", []), ("none", "Album", "", [])),
            recording("Smooth Operator", ("other", "Album", "1900", []), artist="Someone"),
            recording("Cherish the Day", ("wrong", "Album", "1900", [])),
        ]
    }
    recordings.image.side_effect = [cover_art.musicbrainzngs.ResponseError(), picture(1200, 600), picture(900, 900)]
    cover = cover_art.guess_cover("Sade", "Smooth Operator")
    assert size_of(cover) == (600, 600)
    assert [c.args[0] for c in recordings.image.call_args_list] == ["early", "late", "none"]


def test_guess_cover_failures_then_deezer_then_itunes(recordings: mock.MagicMock, stores: mock.MagicMock) -> None:
    """When MusicBrainz fails, the cover of the album of the track on Deezer is used, else the one on iTunes, the albums before the singles"""
    recordings.side_effect = cover_art.musicbrainzngs.NetworkError()
    tracks = [{"title": "Smooth Operator", "artist": {"name": "Sade"}, "album": {"cover_xl": "https://x/images/cover//1000.jpg"}}]
    songs = [
        {
            "artistName": "Sade",
            "trackName": "Smooth Operator",
            "collectionName": "Smooth Operator - Single",
            "artworkUrl100": "https://x/single/100x100.jpg",
        },
        {"artistName": "Sade", "trackName": "Smooth Operator", "collectionName": "Diamond Life", "artworkUrl100": "https://x/album/100x100.jpg"},
    ]
    stores.side_effect = [answer({"data": tracks}), answer({"results": songs}), picture(1000, 1000)]
    assert size_of(cover_art.guess_cover("Sade", "Smooth Operator")) == (600, 600)
    assert stores.call_args.args[0] == "https://x/album/1200x1200.jpg"


def test_guess_cover_not_found() -> None:
    """No cover when no source knows the track"""
    assert cover_art.guess_cover("Sade", "Smooth Operator") is None


def test_files_without_album_get_the_cover_of_their_guessed_album(tmp_path: Path, recordings: mock.MagicMock) -> None:
    """In a folder without image and with no clear album, each file gets the cover of its album, nothing is saved in the folder,
    a file with an album tag uses it, and the covers found are used for the files of the same album"""
    recordings.side_effect = lambda artist, recording, **_: {
        "recording-list": [
            {"title": recording, "artist-credit-phrase": artist, "release-list": [{"release-group": {"id": "g", "primary-type": "Album"}}]}
        ]
    }
    guessed = [song(tmp_path / "01. Sade - Smooth Operator.mp3"), song(tmp_path / "Sade - Smooth Operator.before_volume.mp3")]
    tagged = song(tmp_path / "x.flac", album="Promise", artist="Sade")
    unknown = song(tmp_path / "unknown.mp3")
    with mock.patch.object(cover_art.musicbrainzngs, "search_releases", return_value={"release-list": []}) as releases:
        assert not cover_art.apply_album_art([str(tmp_path)], size=(300, 300))
    assert all(size_of(embedded(f)[0]) == (300, 300) for f in guessed)
    assert embedded(tagged) == [] and embedded(unknown) == []  # No cover for 'Promise' (nothing found) and for a name without artist
    assert recordings.call_count == 1  # One search for the two files of the same track
    releases.assert_called_once()
    assert sorted(f.name for f in tmp_path.iterdir() if f.suffix == ".jpg") == []


def test_files_with_a_jpg_in_their_folder_are_not_guessed(tmp_path: Path, recordings: mock.MagicMock) -> None:
    """The image of the folder is applied and nothing is guessed when it is there"""
    (tmp_path / "front.jpg").write_bytes(picture(100, 100))
    file = song(tmp_path / "Sade - Smooth Operator.mp3")
    assert cover_art.apply_album_art([file])
    assert len(embedded(file)) == 1
    recordings.assert_not_called()


@pytest.mark.parametrize("extension", ["mp3", "flac", "m4a", "ogg", "opus"])
def test_has_cover(tmp_path: Path, extension: str) -> None:
    """A file has a cover once one is embedded, not before"""
    file = song(tmp_path / f"a.{extension}")
    assert not cover_art.has_cover(file)
    assert cover_art.embed_cover(file, picture())
    assert cover_art.has_cover(file)


def test_has_cover_unreadable(tmp_path: Path) -> None:
    """Unreadable files and unsupported formats have no cover"""
    for name in ("a.mp3", "a.m4a", "a.ac3"):
        (tmp_path / name).write_text("not audio")
        assert not cover_art.has_cover(str(tmp_path / name))


def test_files_with_a_cover_are_skipped_unless_forced(tmp_path: Path, musicbrainz: mock.MagicMock) -> None:
    """The files that have a cover are left as they are and trigger no search, --force replaces their cover"""
    done, todo = song(tmp_path / "done.mp3", album="Love Deluxe", artist="Sade"), song(tmp_path / "todo.mp3", album="Love Deluxe", artist="Sade")
    assert cover_art.embed_cover(done, picture(50, 50))
    (tmp_path / "folder.jpg").write_bytes(picture(100, 100))
    assert cover_art.apply_album_art([str(tmp_path)])
    assert size_of(embedded(done)[0]) == (50, 50)
    assert size_of(embedded(todo)[0]) == (600, 600)
    assert cover_art.apply_album_art([str(tmp_path)])  # Nothing left to do
    assert cover_art.apply_album_art([str(tmp_path)], force=True)
    assert size_of(embedded(done)[0]) == (600, 600)
    musicbrainz.assert_not_called()


def test_skipped_files_are_in_the_progress_logged_at_an_interval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without --force the files that already have a cover are counted in the progress, logged at the interval, not at each file"""
    files = [song(tmp_path / f"{i}.mp3", album="Love Deluxe", artist="Sade") for i in range(3)]
    assert all(cover_art.embed_cover(f, picture(50, 50)) for f in files)
    has_cover = cover_art.has_cover

    def slow_has_cover(file: str) -> bool:
        """Takes time to check the file"""
        time.sleep(0.15)
        return has_cover(file)

    monkeypatch.setattr(cover_art, "has_cover", slow_has_cover)
    monkeypatch.setattr(cover_art, "PROGRESS_INTERVAL", 0.05)
    with mock.patch.object(cover_art.log.logger, "info") as info:
        assert cover_art.apply_album_art([str(tmp_path)], threads=1)
    messages = [c.args[0] % c.args[1:] for c in info.call_args_list]
    progress = [m for m in messages if m.startswith("GLOBAL progress")]
    assert len(progress) > 1
    assert progress[-1].startswith("GLOBAL progress 3/3 - 100%")
    assert "All the audio files already have a cover, use --force to replace it" in messages
    assert [size_of(embedded(f)[0]) for f in files] == [(50, 50)] * 3


def test_force_logs_the_progress_at_each_file(tmp_path: Path) -> None:
    """With --force the progress is logged each time a file is done"""
    files = [song(tmp_path / f"{i}.mp3") for i in range(2)]
    image = tmp_path / "art.png"
    image.write_bytes(picture(100, 100, "PNG"))
    with mock.patch.object(cover_art.log.logger, "info") as info:
        assert cover_art.apply_album_art([str(image), *files], force=True)
    progress = [c.args[0] % c.args[1:] for c in info.call_args_list if c.args[0].startswith("GLOBAL progress")]
    assert len(progress) == 2
    assert progress[0].startswith("GLOBAL progress 1/2 - 50%")
    assert progress[1].startswith("GLOBAL progress 2/2 - 100%")


def test_force_option(tmp_path: Path) -> None:
    """audiotool album-art --force <files> replaces the cover of the files that have one"""
    file = song(tmp_path / "a.mp3")
    image = tmp_path / "art.png"
    image.write_bytes(picture(100, 100, "PNG"))
    assert cover_art.embed_cover(file, picture(50, 50))
    with mock.patch("sys.argv", ["album-art", str(image), file]):
        album_art.main()
    assert size_of(embedded(file)[0]) == (50, 50)
    with mock.patch("sys.argv", ["album-art", "--force", str(image), file]):
        album_art.main()
    assert size_of(embedded(file)[0]) == (600, 600)


def test_memo_computes_once_per_key_in_parallel() -> None:
    """Threads asking for the same key get the same value, computed once, None included. The other keys are not blocked"""
    memo = cover_art.Memo()
    calls: list[str] = []

    def compute(key: str) -> None:
        """Returns None after a delay, noting the call"""
        calls.append(key)
        time.sleep(0.05)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        values = list(executor.map(lambda i: memo.get(f"k{i % 2}", lambda: compute(f"k{i % 2}")), range(16)))
    assert values == [None] * 16
    assert sorted(calls) == ["k0", "k1"]


@pytest.mark.parametrize("threads", [1, 8])
def test_many_files_in_parallel(tmp_path: Path, musicbrainz: mock.MagicMock, threads: int) -> None:
    """Several albums and several files are processed in parallel: every file gets the cover of its album, found once"""
    albums = {"Love Deluxe": "Sade"}
    files = [song(tmp_path / f"{i}.mp3", album="Love Deluxe", artist=albums["Love Deluxe"]) for i in range(10)]
    other = tmp_path / "other"
    other.mkdir()
    files += [song(other / f"{i}.m4a", album="Love Deluxe", artist="Sade") for i in range(6)]
    assert cover_art.apply_album_art([str(tmp_path)], threads=threads)
    assert all(len(embedded(f)) == 1 for f in files)
    assert musicbrainz.call_count == 2  # Once per folder
    assert not cover_art.apply_album_art([str(tmp_path / "other" / "missing.mp3")], threads=threads)


@pytest.mark.parametrize(("value", "valid"), [("1", True), ("8", True), ("0", False), ("-2", False), ("x", False), ("2.5", False)])
def test_parse_threads(value: str, valid: bool) -> None:
    """The number of threads is a positive integer"""
    if valid:
        assert album_art.parse_threads(value) == int(value)
    else:
        with pytest.raises(argparse.ArgumentTypeError):
            album_art.parse_threads(value)


def test_threads_option(tmp_path: Path) -> None:
    """--threads is 8 by default and is given to the processing"""
    file = song(tmp_path / "a.mp3")
    image = tmp_path / "art.png"
    image.write_bytes(picture(100, 100, "PNG"))
    for argv, expected in ((["album-art", str(image), file], 8), (["album-art", "--threads", "3", str(image), file], 3)):
        with mock.patch("sys.argv", argv), mock.patch.object(cover_art, "apply_album_art", return_value=True) as apply:
            album_art.main()
        assert apply.call_args.kwargs["threads"] == expected
