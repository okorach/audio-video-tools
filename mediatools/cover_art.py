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

"""Album covers: finding the cover of an album in its folder or on the internet (MusicBrainz and Cover Art Archive),
and embedding it in the audio files"""

import base64
import io
import os
import re
import unicodedata
from collections import Counter

import musicbrainzngs
import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from PIL import Image, ImageOps

import mediatools.utilities as util
import utilities.file as fil
from mediatools import log, metacopy, version

COVER_SIZE: tuple[int, int] = (600, 600)  # Size of the covers downloaded and, by default, of the embedded ones
COVER_FILE: str = "folder.jpg"  # Name of the file where a downloaded cover is stored
VARIOUS_ARTISTS: str = "Various Artists"

_PREFERRED_NAMES: tuple[str, ...] = ("folder", "cover", "front")
_BRACKETS_RE: re.Pattern = re.compile(r"\s*[\(\[][^\(\)\[\]]*[\)\]]\s*$")
_MAX_CANDIDATES: int = 10
_SQUARE_TOLERANCE: float = 0.03  # Scanned covers are rarely perfectly square


def _simplify(text: str) -> str:
    """Returns a text without its final part between brackets, eg "(Remastered)", unless nothing is left"""
    return _BRACKETS_RE.sub("", text).strip() or text.strip()


def _normalize(text: str) -> str:
    """Returns a name reduced to its letters and digits, without case, accents and final brackets, to compare names"""
    decomposed = unicodedata.normalize("NFKD", _simplify(text).casefold().replace("&", "and"))
    return "".join(c for c in decomposed if c.isalnum()) or text.strip().casefold()


def _read_tag(tags: object, name: str) -> str:
    """Returns the value of a tag, an empty string if it is not set"""
    values = tags.get(name) if tags else None
    return str(values[0]).strip() if values else ""


def _read_album_tags(filename: str) -> tuple[str, str, str]:
    """Returns the (album, album artist, artist) tags of an audio file, empty strings for the ones that are missing or can't be read"""
    try:
        audio = mutagen.File(filename, easy=True)
    except (mutagen.MutagenError, OSError) as e:
        log.logger.warning("Can't read the tags of %s: %s", filename, e)
        return "", "", ""
    tags = None if audio is None else audio.tags
    return _read_tag(tags, "album"), _read_tag(tags, "albumartist"), _read_tag(tags, "artist")


def identify_album(files: list[str]) -> tuple[str, str] | None:
    """Returns the (artist, album) of audio files from their tags. None (with a warning) if they are not clearly from a single album:
    most of the files must have the album tag, and all those that have it the same one. The artist is the album artist, else the artist of
    most of the files, else "Various Artists" """
    tags = [_read_album_tags(f) for f in files]
    albums = [album for album, _, _ in tags if album]
    if len(albums) * 2 <= len(files):
        log.logger.warning("Can't identify the album: most of the files have no album tag")
        return None
    if len({_normalize(album) for album in albums}) > 1:
        log.logger.warning("Can't identify the album: the files are from different albums (%s)", ", ".join(sorted(set(albums))))
        return None
    for index in (1, 2):  # Album artist first, then artist
        artists = [t[index] for t in tags if t[index]]
        if artists:
            name, count = Counter(artists).most_common(1)[0]
            return name if count * 2 > len(artists) else VARIOUS_ARTISTS, albums[0]
    log.logger.warning("Can't identify the album '%s': the files have no artist tag", albums[0])
    return None


def _matches(release: dict, artist: str, album: str) -> bool:
    """Returns True if a release found by a search is the wanted album: the search also returns other albums with close names"""
    found = _normalize(release.get("artist-credit-phrase", ""))
    wanted = _normalize(artist)
    same_artist = found != "" and (found.startswith(wanted) or wanted.startswith(found))
    return same_artist and _normalize(release.get("title", "")) == _normalize(album)


def make_cover(data: bytes, size: tuple[int, int] = COVER_SIZE) -> bytes:
    """Returns an image converted to a JPEG of the given size. It is cropped around its center if its proportions differ.
    Raises an OSError if the data is not an image"""
    with Image.open(io.BytesIO(data)) as img:
        fitted = ImageOps.fit(img.convert("RGB"), size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    fitted.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def is_square(data: bytes) -> bool:
    """Returns True if the data is a square image"""
    try:
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
    except OSError:
        return False
    return abs(width - height) <= _SQUARE_TOLERANCE * max(width, height)


def download_cover(artist: str, album: str) -> bytes | None:
    """Returns the front cover of an album found on the internet, as a square JPEG of 600x600, None if no square cover is found"""
    # Only the name of the application is sent to identify the client
    musicbrainzngs.set_useragent("audio-video-tools", version.MEDIA_TOOLS_VERSION)
    log.logger.info("Searching the cover of '%s' by '%s' on MusicBrainz", album, artist)
    try:
        found = musicbrainzngs.search_releases(artist=artist, release=_simplify(album), limit=_MAX_CANDIDATES)
    except musicbrainzngs.MusicBrainzError as e:
        log.logger.error("The search of '%s' failed: %s", album, e)
        return None
    for release in found.get("release-list", []):
        if not _matches(release, artist, album):
            continue
        try:
            data = musicbrainzngs.get_image_front(release["id"], size="1200")
        except musicbrainzngs.MusicBrainzError as e:
            log.logger.debug("No cover for the release %s: %s", release["id"], e)
            continue
        if is_square(data):
            return make_cover(data)
        log.logger.debug("The cover of the release %s is not a square image", release["id"])
    log.logger.warning("No square cover found for '%s' by '%s'", album, artist)
    return None


def _folder_images(folder: str) -> list[str]:
    """Returns the JPEG files of a folder, in alphabetical order"""
    return sorted(
        (os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith((".jpg", ".jpeg")) and os.path.isfile(os.path.join(folder, f))),
        key=str.lower,
    )


def folder_cover(folder: str, files: list[str], size: tuple[int, int] = COVER_SIZE) -> bytes | None:
    """Returns the cover to apply to the audio files of a folder, at the given size, None if there is none:
    - the JPEG file of the folder: folder.jpg, cover.jpg or front.jpg if there are several
    - without any JPEG file, the cover of the album of the files found on the internet, which is then stored as folder.jpg"""
    images = _folder_images(folder)
    if images:
        by_name = {os.path.splitext(os.path.basename(f))[0].lower(): f for f in images}
        image = next((by_name[name] for name in _PREFERRED_NAMES if name in by_name), images[0] if len(images) == 1 else None)
        if image is None:
            log.logger.error("Several JPG files in %s and none named %s: give the one to use", folder, ", ".join(_PREFERRED_NAMES))
            return None
        log.logger.info("Using the cover %s", image)
        try:
            with open(image, "rb") as fh:
                return make_cover(fh.read(), size)
        except OSError as e:
            log.logger.error("Can't read the image %s: %s", image, e)
            return None
    album = identify_album(files)
    cover = None if album is None else download_cover(*album)
    if cover is None:
        return None
    target = os.path.join(folder, COVER_FILE)
    try:
        with open(target, "xb") as fh:
            fh.write(cover)
    except OSError as e:
        log.logger.error("Can't save the cover in %s: %s", target, e)
        return None
    util.generated_file(target)
    return cover if size == COVER_SIZE else make_cover(cover, size)


def _picture(cover: bytes) -> Picture:
    """Returns the FLAC and Ogg picture (front cover) of a JPEG image"""
    picture = Picture()
    picture.type = 3  # Front cover
    picture.mime = "image/jpeg"
    picture.data = cover
    with Image.open(io.BytesIO(cover)) as img:
        picture.width, picture.height = img.size
    picture.depth = 24
    return picture


def _embed_mp3(filename: str, cover: bytes) -> None:
    """Replaces the pictures of an mp3 file by the cover, keeping the version of its ID3 tags"""
    try:
        tags = ID3(filename, translate=False)
        id3_version = tags.version[1]
        if id3_version not in (3, 4):
            tags = ID3(filename)
            tags.update_to_v23()
            id3_version = 3
    except ID3NoHeaderError:
        tags, id3_version = ID3(), 3
    tags.delall("APIC")
    tags.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="Cover", data=cover))
    tags.save(filename, v2_version=id3_version)


def embed_cover(filename: str, cover: bytes) -> bool:
    """Embeds a JPEG cover in an audio file, replacing its former pictures. The dates of the file are kept.
    Returns False (with an error) if it fails or the format of the file can't hold a cover"""
    extension = fil.extension(filename).lower()
    try:
        with metacopy.preserve_dates(filename):
            if extension == "mp3":
                _embed_mp3(filename, cover)
            elif extension == "flac":
                audio = FLAC(filename)
                audio.clear_pictures()
                audio.add_picture(_picture(cover))
                audio.save()
            elif extension in ("ogg", "opus"):
                audio = mutagen.File(filename)
                audio["metadata_block_picture"] = [base64.b64encode(_picture(cover).write()).decode("ascii")]
                audio.save()
            elif extension in ("m4a", "aac"):
                audio = MP4(filename)
                if audio.tags is None:
                    audio.add_tags()
                audio.tags["covr"] = [MP4Cover(cover, imageformat=MP4Cover.FORMAT_JPEG)]
                audio.save()
            else:
                log.logger.error("Can't add a cover to %s: the %s format is not supported", filename, extension)
                return False
    except (mutagen.MutagenError, OSError, TypeError) as e:
        log.logger.error("Can't add a cover to %s: %s", filename, e)
        return False
    log.logger.info("Cover added to %s", filename)
    return True


def apply_album_art(inputs: list[str], size: tuple[int, int] = COVER_SIZE) -> bool:
    """Embeds a cover in the audio files given as inputs (files and/or directories, searched recursively).
    The cover is the image given in the inputs if there is one, else the one of the folder of each audio file (see folder_cover()).
    Returns False if some files got no cover"""
    images = [f for f in inputs if os.path.isfile(f) and fil.is_image_file(f)]
    if len(images) > 1:
        log.logger.error("Too many image files given: %s", ", ".join(images))
        return False
    folders: dict[str, list[str]] = {}
    for file in fil.expand_inputs([f for f in inputs if f not in images], fil.FileType.AUDIO_FILE):
        if os.path.isfile(file) and fil.is_audio_file(file):
            folders.setdefault(os.path.dirname(os.path.abspath(file)), []).append(file)
        else:
            log.logger.warning("Skipping %s: not an audio file", file)
    if not folders:
        log.logger.error("No audio file found in %s", ", ".join(inputs))
        return False
    given = None
    if images:
        try:
            with open(images[0], "rb") as fh:
                given = make_cover(fh.read(), size)
        except OSError as e:
            log.logger.error("Can't read the image %s: %s", images[0], e)
            return False
    progress = util.GlobalProgress(sum(len(files) for files in folders.values()))
    success = True
    for folder, files in folders.items():
        cover = given if given is not None else folder_cover(folder, files, size)
        if cover is None:
            log.logger.warning("No cover added to the files of %s", folder)
        for file in files:
            success = (cover is not None and embed_cover(file, cover)) and success
            progress.done()
    return success
