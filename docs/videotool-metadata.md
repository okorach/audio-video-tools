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

# videotool metadata

Adds metadata to video files, without re-encoding them (the video and audio streams are copied).

```bash
videotool metadata -i <files and/or directories> [--author <name>] [--year <year>] [--copyright <text>]
                   [--default_track <n>] [--language "<track>:<language>[:<title>]" ...] [-o <output> | --keepName] [--restore]
```

- The new file is `<file>.meta.<ext>`, or the file given with `-o` (single input file only).
- With `--keepName`, the new file has the name of the original, which is kept as `<file>.before_metadata.<ext>` (`.before_metadata.2.<ext>`
  and so on if the file has already backups, see [restore.md](restore.md)). `--keepName` can't be combined with `-o`.
- `--restore` puts back the original files from their `.before_metadata` backups and removes the modified ones:
  `videotool metadata -i <files and/or directories> --restore`. When a directory is processed, its backups are ignored.

```bash
videotool metadata -i clip.mp4 --author "Jane Doe" --year 2026 --copyright "Jane Doe 2026" --keepName
videotool metadata -i clip.mp4 --restore
```

The `metadata.bat` batch file uses `--keepName`.
