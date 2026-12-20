<!--
media-tools
Copyright (C) 2019-2026 Olivier Korach
mailto:olivier.korach AT gmail DOT com

This program is free software; you can redistribute it and/or
modify it under the terms of the GNU Lesser General Public
License as published by the Free Software Foundation; either
version 3 of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
Lesser General Public License for more details.

You should have received a copy of the GNU Lesser General Public License
along with this program; if not, write to the Free Software Foundation,
Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
-->

# audiotool album-art

Embeds an album cover in audio files (mp3, m4a, flac, ogg, opus).

```bash
audiotool album-art [--scale WxH] [--force] [--threads N] [-v CRITICAL|ERROR|WARNING|INFO|DEBUG] <files and/or directories>
```

## Parallel processing

`--threads N` sets the number of files processed in parallel (8 by default, `--threads 1` processes them one by one). The cover of a folder or
of an album is searched once, whatever the number of threads: the files that need it wait for it while the others go on. The searches
on MusicBrainz are spaced by one second, so the speed up is mostly on the embedding and on the files of different albums.

## Files that already have a cover

They are skipped (nothing is searched or downloaded for them), unless `--force` is used: their cover is then replaced.

Without `--force`, the global progress and the ETA are logged every 10 seconds, the files that are skipped being counted like the others (with `--force`, they are logged each time a file is done). The skipped files are only listed in the `DEBUG` logs (`-v DEBUG`).

```bash
audiotool album-art --force D:\Music\Album
```

## Which cover is used

- An image given with the audio files is applied to all of them: `audiotool album-art cover.png D:\Music\Album`.
- Otherwise each folder is processed by itself (the directories are searched recursively):
  - If it has a JPG file, it is used. With several of them, `folder.jpg`, `cover.jpg`, `front.jpg` or `<Artist> - <Album>.cover.jpg` is used
    (in this order), and nothing is done if there is none of these.
  - If it has no JPG file, the cover of the album is searched on the internet, saved as `<Artist> - <Album>.cover.jpg` (600x600) and applied. The characters
    forbidden in file names are replaced by `_`.
  - If it has no JPG file and its album can't be identified (see below), the album of each file is guessed: from its own album and artist
    tags if it has them, else from its name, assuming `<artist> - <title>.mp3` (or m4a, flac...), optionally with a track number before the
    artist (`01. `). The cover is applied to the file and **not saved** in the folder.

## Search on the internet

The album is identified from the tags of the files: most of them must have the album tag, and all those that have it the same one. The artist
is the album artist, else the artist of most of the files, else `Various Artists`.

The cover is searched on [MusicBrainz](https://musicbrainz.org) and the [Cover Art Archive](https://coverartarchive.org), then, if none is
found there (or if they fail), on [Deezer](https://www.deezer.com) and then on iTunes. The album and artist names are sent to the sources
that are searched. Only a release with the same album name (case, accents, punctuation and a final part between brackets such as
`(Remastered)` are ignored) and the same artist is accepted, and only a square image.

## Guessing the album from the file name

The track is searched on MusicBrainz (only its albums are kept, not the singles, compilations and live albums, the oldest first), then on
Deezer and iTunes (the albums before the singles). As for the albums, the artist and the title must be the same as the ones of the file
(case, accents, punctuation and a final part between brackets are ignored), so a track whose name is spelled differently on the internet
gets no cover rather than a wrong one. A track can be on several albums: the oldest album is used. The artist and title are sent to the
sources that are searched.

## Embedding

- The embedded image is a JPEG of 600x600, or of the `--scale` size. An image of other proportions is cropped around its center.
  The image file is not modified.
- With `--force`, the former pictures of the audio files are replaced. There is no backup. The dates of the files are kept.
- The command exits with code 1 if some files got no cover.
