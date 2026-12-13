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
import io
import json
import os
import subprocess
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
    assert cover_art.apply_album_art(files)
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
