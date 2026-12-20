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

"""Album covers: finding the cover of an album in its folder or on the internet (MusicBrainz and Cover Art Archive,
else Deezer, else iTunes), and embedding it in the audio files"""

import base64
import concurrent.futures
import functools
import http.client
import io
import json
import os
import re
import threading
import unicodedata
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Hashable

import musicbrainzngs
import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError
from mutagen.mp4 import MP4, MP4Cover
from PIL import Image, ImageOps

import mediatools.utilities as util
import utilities.file as fil
from mediatools import log, metacopy, tls, version

DEFAULT_THREADS: int = 8  # Number of files processed in parallel by default
PROGRESS_INTERVAL: float = 10  # Seconds between 2 logs of the global progress and ETA

COVER_SIZE: tuple[int, int] = (600, 600)  # Size of the covers downloaded and, by default, of the embedded ones
COVER_SUFFIX: str = ".cover"  # A downloaded cover is stored as "<artist> - <album>.cover.jpg"
VARIOUS_ARTISTS: str = "Various Artists"

_PREFERRED_NAMES: tuple[str, ...] = ("folder", "cover", "front")
_FORBIDDEN_CHARS_RE: re.Pattern = re.compile(r'[<>:"/\\|?*\x00-\x1f]')  # In file names
_BRACKETS_RE: re.Pattern = re.compile(r"\s*[\(\[][^\(\)\[\]]*[\)\]]\s*$")
_MAX_CANDIDATES: int = 10
_TIMEOUT: int = 15  # Seconds
_DEEZER_URL: str = "https://api.deezer.com/search/album"
_DEEZER_TRACK_URL: str = "https://api.deezer.com/search/track"
_ITUNES_URL: str = "https://itunes.apple.com/search"
_TRACK_NUMBER_RE: re.Pattern = re.compile(r"^\d{1,3}\s*[-.)]\s*")  # "01. ", "01 - ", "1-"
_BACKUP_RE: re.Pattern = re.compile(r"\.before_\w+$")  # Backup left by the volume tool
_NETWORK_ERRORS: tuple[type[Exception], ...] = (OSError, http.client.HTTPException, ValueError)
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


def _matches(found_artist: str, found_album: str, artist: str, album: str) -> bool:
    """Returns True if an album found by a search is the wanted one: the searches also return other albums with close names"""
    found = _normalize(found_artist)
    wanted = _normalize(artist)
    same_artist = found != "" and (found.startswith(wanted) or wanted.startswith(found))
    return same_artist and _normalize(found_album) == _normalize(album)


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


def _musicbrainz_cover(artist: str, album: str) -> bytes | None:
    """Returns the square front cover of an album found on MusicBrainz and the Cover Art Archive, None if there is none"""
    # Only the name of the application is sent to identify the client
    musicbrainzngs.set_useragent("audio-video-tools", version.MEDIA_TOOLS_VERSION)
    try:
        found = tls.with_fallback(lambda: musicbrainzngs.search_releases(artist=artist, release=_simplify(album), limit=_MAX_CANDIDATES))
    except musicbrainzngs.MusicBrainzError as e:
        log.logger.error("The search of '%s' on MusicBrainz failed: %s", album, e)
        return None
    for release in found.get("release-list", []):
        if not _matches(release.get("artist-credit-phrase", ""), release.get("title", ""), artist, album):
            continue
        try:
            data = tls.with_fallback(functools.partial(musicbrainzngs.get_image_front, release["id"], size="1200"))
        except musicbrainzngs.MusicBrainzError as e:
            log.logger.info("No cover for the release %s: %s", release["id"], e)
            continue
        if is_square(data):
            return data
        log.logger.info("The cover of the release %s is not a square image", release["id"])
    return None


def _http_get(url: str, params: dict[str, str] | None = None) -> bytes:
    """Returns the content of an HTTPS resource. Raises one of _NETWORK_ERRORS if it fails.
    urllib trusts the certificates of the system, eg the one of an antivirus that inspects the connections"""
    if not url.startswith("https://"):
        msg = f"not an HTTPS URL: {url}"
        raise ValueError(msg)
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    # Only the name of the application is sent to identify the client
    request = urllib.request.Request(url, headers={"User-Agent": f"audio-video-tools/{version.MEDIA_TOOLS_VERSION}"})  # noqa: S310
    with tls.with_fallback(lambda: tls.open_url(request, _TIMEOUT)) as response:
        return response.read()


def _search_deezer(artist: str, album: str) -> list[tuple[str, str, str]]:
    """Returns the (artist, album, cover URL) of the albums found on Deezer"""
    found = json.loads(_http_get(_DEEZER_URL, {"q": _deezer_query(artist, "album", _simplify(album)), "limit": str(_MAX_CANDIDATES)}))
    albums = [(a.get("artist", {}).get("name", ""), a.get("title", ""), a.get("cover_xl") or "") for a in found.get("data", [])]
    # An album without a cover has a placeholder image, with an empty identifier in its URL
    return [a for a in albums if "/cover//" not in a[2]]


def _deezer_query(artist: str, field: str, value: str) -> str:
    """Returns the Deezer query of an artist and of an album or a track"""
    return f'artist:"{artist.replace(chr(34), " ")}" {field}:"{value.replace(chr(34), " ")}"'


def _search_deezer_track(artist: str, title: str) -> list[tuple[str, str, str]]:
    """Returns the (artist, track, cover URL of its album) of the tracks found on Deezer"""
    found = json.loads(_http_get(_DEEZER_TRACK_URL, {"q": _deezer_query(artist, "track", _simplify(title)), "limit": str(_MAX_CANDIDATES)}))
    tracks = [(t.get("artist", {}).get("name", ""), t.get("title", ""), t.get("album", {}).get("cover_xl") or "") for t in found.get("data", [])]
    return [t for t in tracks if "/cover//" not in t[2]]


def _search_itunes_track(artist: str, title: str) -> list[tuple[str, str, str]]:
    """Returns the (artist, track, cover URL of its album) of the tracks found on iTunes, those of albums before those of singles"""
    params = {"term": f"{artist} {_simplify(title)}", "entity": "song", "limit": str(_MAX_CANDIDATES)}
    found = json.loads(_http_get(_ITUNES_URL, params)).get("results", [])
    found.sort(key=lambda t: t.get("collectionName", "").endswith((" - Single", " - EP")))
    return [(t.get("artistName", ""), t.get("trackName", ""), t.get("artworkUrl100", "").replace("100x100", "1200x1200")) for t in found]


def _search_itunes(artist: str, album: str) -> list[tuple[str, str, str]]:
    """Returns the (artist, album, cover URL) of the albums found on iTunes"""
    params = {"term": f"{artist} {_simplify(album)}", "entity": "album", "limit": str(_MAX_CANDIDATES)}
    found = json.loads(_http_get(_ITUNES_URL, params))
    # The URL of the thumbnail gives the larger sizes by changing its dimensions
    return [
        (a.get("artistName", ""), a.get("collectionName", ""), a.get("artworkUrl100", "").replace("100x100", "1200x1200"))
        for a in found.get("results", [])
    ]


def _store_cover(source: str, search: Callable[[str, str], list[tuple[str, str, str]]], artist: str, album: str) -> bytes | None:
    """Returns the square cover of an album found on an online store, None if there is none"""
    try:
        found = search(artist, album)
    except _NETWORK_ERRORS as e:
        log.logger.error("The search of '%s' on %s failed: %s", album, source, e)
        return None
    matching = [a for a in found if a[2] and _matches(a[0], a[1], artist, album)]
    # The albums with the exact name come first, before for instance their anniversary editions
    for _, title, url in sorted(matching, key=lambda a: a[1].casefold() != album.casefold()):
        try:
            data = _http_get(url)
        except _NETWORK_ERRORS as e:
            log.logger.info("Can't download the cover of '%s' from %s: %s", title, source, e)
            continue
        if is_square(data):
            return data
        log.logger.info("The cover of '%s' on %s is not a square image", title, source)
    return None


def _first_cover(kind: str, artist: str, name: str, sources: tuple[tuple[str, Callable[[str, str], bytes | None]], ...]) -> bytes | None:
    """Returns the cover found by the first of the sources that finds one, as a square JPEG of 600x600, None if there is none"""
    for source, find in sources:
        log.logger.info("Searching the cover of the %s '%s' by '%s' on %s", kind, name, artist, source)
        data = find(artist, name)
        if data is not None:
            return make_cover(data)
    log.logger.warning("No square cover found for the %s '%s' by '%s'", kind, name, artist)
    return None


def download_cover(artist: str, album: str) -> bytes | None:
    """Returns the front cover of an album found on the internet (MusicBrainz, else Deezer, else iTunes), as a square JPEG of 600x600,
    None if no square cover is found"""
    sources = (
        ("MusicBrainz", _musicbrainz_cover),
        ("Deezer", functools.partial(_store_cover, "Deezer", _search_deezer)),
        ("iTunes", functools.partial(_store_cover, "iTunes", _search_itunes)),
    )
    return _first_cover("album", artist, album, sources)


def _musicbrainz_track_cover(artist: str, title: str) -> bytes | None:
    """Returns the square front cover of the album of a track found on MusicBrainz, None if there is none.
    Only the albums are used (not the singles, compilations or live albums), the oldest ones first"""
    musicbrainzngs.set_useragent("audio-video-tools", version.MEDIA_TOOLS_VERSION)
    try:
        found = tls.with_fallback(lambda: musicbrainzngs.search_recordings(artist=artist, recording=_simplify(title), limit=_MAX_CANDIDATES))
    except musicbrainzngs.MusicBrainzError as e:
        log.logger.error("The search of '%s' on MusicBrainz failed: %s", title, e)
        return None
    groups: dict[str, str] = {}  # Release group (album) -> date of its first release
    for recording in found.get("recording-list", []):
        if not _matches(recording.get("artist-credit-phrase", ""), recording.get("title", ""), artist, title):
            continue
        for release in recording.get("release-list", []):
            group = release.get("release-group", {})
            if group.get("id") and group.get("primary-type") == "Album" and not group.get("secondary-type-list"):
                date = release.get("date") or "9999"
                groups[group["id"]] = min(date, groups.get(group["id"], date))
    for group_id in sorted(groups, key=lambda g: groups[g])[: _MAX_CANDIDATES // 2]:
        try:
            data = tls.with_fallback(functools.partial(musicbrainzngs.get_release_group_image_front, group_id, size="1200"))
        except musicbrainzngs.MusicBrainzError as e:
            log.logger.info("No cover for the album %s: %s", group_id, e)
            continue
        if is_square(data):
            return data
        log.logger.info("The cover of the album %s is not a square image", group_id)
    return None


def guess_cover(artist: str, title: str) -> bytes | None:
    """Returns the cover of the album of a track, found on the internet (MusicBrainz, else Deezer, else iTunes) from its artist and title,
    as a square JPEG of 600x600. None if no square cover is found"""
    sources = (
        ("MusicBrainz", _musicbrainz_track_cover),
        ("Deezer", functools.partial(_store_cover, "Deezer", _search_deezer_track)),
        ("iTunes", functools.partial(_store_cover, "iTunes", _search_itunes_track)),
    )
    return _first_cover("track", artist, title, sources)


def guess_track(filename: str) -> tuple[str, str] | None:
    """Returns the (artist, title) of a track from its file name "<artist> - <title>.<extension>", optionally with a track number before
    the artist. None if the name doesn't have this form"""
    name = _BACKUP_RE.sub("", os.path.splitext(os.path.basename(filename))[0]).strip()
    for candidate in (_TRACK_NUMBER_RE.sub("", name), name):  # A band can be named "311"
        artist, separator, title = candidate.partition(" - ")
        if separator and artist.strip() and title.strip():
            return artist.strip(), title.strip()
    return None


class Memo:  # pylint: disable=too-few-public-methods
    """Computes values once per key, from several threads: the other threads asking for a key being computed wait for its value,
    while the computation of the other keys goes on. A value can be None"""

    def __init__(self) -> None:
        """Creates an empty memo"""
        self._lock = threading.Lock()
        self._entries: dict[Hashable, tuple[threading.Lock, list]] = {}

    def get(self, key: Hashable, compute: Callable[[], object]) -> object:
        """Returns the value of a key, computing it if it is the first time it is asked"""
        with self._lock:
            lock, value = self._entries.setdefault(key, (threading.Lock(), []))
        with lock:
            if not value:
                value.append(compute())
            return value[0]


def file_cover(filename: str, size: tuple[int, int], cache: Memo) -> bytes | None:
    """Returns the cover of the album of an audio file found on the internet, at the given size, None if there is none.
    The album is the one of its tags if it has the album and artist tags, else the one of the track named "<artist> - <title>" by its file name.
    The covers found are kept in the cache, which is shared by the files (and their threads), and are never saved in a file"""
    album, album_artist, artist = _read_album_tags(filename)
    if album and (album_artist or artist):
        key = ("album", album_artist or artist, album)
    else:
        track = guess_track(filename)
        if track is None:
            log.logger.warning("Can't guess the album of %s: no album tag and the name is not '<artist> - <title>'", filename)
            return None
        log.logger.info("No album tag in %s: guessing the album of '%s' by '%s'", filename, track[1], track[0])
        key = ("track", *track)
    cover = cache.get(key, lambda: (download_cover if key[0] == "album" else guess_cover)(key[1], key[2]))
    return cover if cover is None or size == COVER_SIZE else make_cover(cover, size)


def _folder_images(folder: str) -> list[str]:
    """Returns the JPEG files of a folder, in alphabetical order"""
    return sorted(
        (os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith((".jpg", ".jpeg")) and os.path.isfile(os.path.join(folder, f))),
        key=str.lower,
    )


def cover_file_name(artist: str, album: str) -> str:
    """Returns the name of the file where the downloaded cover of an album is stored"""
    return _FORBIDDEN_CHARS_RE.sub("_", f"{artist} - {album}{COVER_SUFFIX}.jpg")


def _choose_image(images: list[str]) -> str | None:
    """Returns the image of a folder to use as cover: the only one, else folder, cover, front or the only downloaded cover.
    None if it can't be chosen"""
    if len(images) == 1:
        return images[0]
    by_name = {os.path.splitext(os.path.basename(f))[0].lower(): f for f in images}
    preferred = next((by_name[name] for name in _PREFERRED_NAMES if name in by_name), None)
    if preferred:
        return preferred
    downloaded = [f for name, f in by_name.items() if name.endswith(COVER_SUFFIX)]
    return downloaded[0] if len(downloaded) == 1 else None


def folder_cover(folder: str, files: list[str], size: tuple[int, int] = COVER_SIZE) -> bytes | None:
    """Returns the cover to apply to the audio files of a folder, at the given size, None if there is none:
    - the JPEG file of the folder: folder.jpg, cover.jpg, front.jpg or "<artist> - <album>.cover.jpg" if there are several
    - without any JPEG file, the cover of the album of the files found on the internet, which is then stored as
      "<artist> - <album>.cover.jpg" """
    images = _folder_images(folder)
    if images:
        image = _choose_image(images)
        if image is None:
            names = ", ".join(_PREFERRED_NAMES)
            log.logger.error("Several JPG files in %s and none named %s or <artist> - <album>.cover: give the one to use", folder, names)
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
    target = os.path.join(folder, cover_file_name(*album))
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


def has_cover(filename: str) -> bool:
    """Returns True if an audio file has an embedded picture. False if it has none, can't be read or its format can't hold one"""
    extension = fil.extension(filename).lower()
    try:
        if extension == "mp3":
            return bool(ID3(filename).getall("APIC"))
        if extension == "flac":
            return bool(FLAC(filename).pictures)
        if extension in ("ogg", "opus"):
            return bool(mutagen.File(filename).get("metadata_block_picture"))
        if extension in ("m4a", "aac"):
            return bool(MP4(filename).tags.get("covr"))
    except (mutagen.MutagenError, OSError, AttributeError, TypeError):  # No tags: ID3NoHeaderError is a MutagenError
        return False
    return False


def apply_album_art(inputs: list[str], size: tuple[int, int] = COVER_SIZE, *, force: bool = False, threads: int = DEFAULT_THREADS) -> bool:
    """Embeds a cover in the audio files given as inputs (files and/or directories, searched recursively).
    The cover is the image given in the inputs if there is one, else the one of the folder of each audio file (see folder_cover()),
    else, for a folder without image and with no clear album, the cover of the album of each file (see file_cover()).
    The files that already have a cover are left as they are, unless force is True, which replaces their cover.
    The files are processed by the given number of threads in parallel.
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
    total = sum(len(files) for files in folders.values())
    # Without --force, the files that have a cover are skipped: they are counted in the progress, which is logged at a regular interval
    progress = util.GlobalProgress(total, interval=None if force else PROGRESS_INTERVAL)
    jobs = _Jobs(given=given, size=size, progress=progress, covers=Memo(), progress_lock=threading.Lock(), force=force)
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=threads, thread_name_prefix="AlbumArt") as executor:
            results = list(
                executor.map(lambda item: jobs.process(*item), [(folder, files, file) for folder, files in folders.items() for file in files])
            )
    finally:
        progress.stop()
    if not force and jobs.skipped == total:
        log.logger.info("All the audio files already have a cover, use --force to replace it")
    return all(results)


class _Jobs:
    """The processing of the audio files, which can run in several threads: the cover of a folder is looked for once, by the first
    thread that needs it, while the files of the other folders go on"""

    def __init__(
        self, *, given: bytes | None, size: tuple[int, int], progress: util.GlobalProgress, covers: Memo, progress_lock: threading.Lock, force: bool
    ) -> None:
        """Creates the jobs of a command: the given cover (if any), the size of the covers, the progress, the covers found so far and
        whether the covers of the files that have one are replaced"""
        self.given, self.size, self.progress, self.covers, self.progress_lock, self.force = given, size, progress, covers, progress_lock, force
        self.skipped = 0  # Number of files that already have a cover and are left as they are

    def folder_plan(self, folder: str, files: list[str]) -> tuple[bytes | None, bool]:
        """Returns the cover of the files of a folder (the given one, else the one of the folder), None if there is none, and
        True if the album of each file must be searched: the folder has no image and the album is not clear"""

        def compute() -> tuple[bytes | None, bool]:
            """Returns the cover of the folder and whether the album of the files must be guessed"""
            cover = self.given if self.given is not None else folder_cover(folder, files, self.size)
            guess = cover is None and not _folder_images(folder)
            if cover is None and not guess:
                log.logger.warning("No cover added to the files of %s", folder)
            return cover, guess

        return self.covers.get(("folder", folder), compute)  # type: ignore[return-value]

    def process(self, folder: str, files: list[str], file: str) -> bool:
        """Embeds a cover in an audio file of a folder: the given one, else the one of the folder, else, if the folder has no image,
        the one of the album of the file. A file that already has a cover is left as it is, unless the covers are replaced.
        Returns False if it got no cover"""
        if not self.force and has_cover(file):
            log.logger.debug("Skipping %s: it already has a cover", file)
            with self.progress_lock:
                self.skipped += 1
                self.progress.done()
            return True
        cover, guess = self.folder_plan(folder, files)
        if guess:
            cover = file_cover(file, self.size, self.covers)
            if cover is None:
                log.logger.warning("No cover added to %s", file)
        success = cover is not None and embed_cover(file, cover)
        with self.progress_lock:
            self.progress.done()
        return success
