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

# videotool mux

Adds audio tracks to a video, without re-encoding anything. The inputs are one video file and the audio files to add as extra tracks.

```bash
videotool mux -i <video> <audio> [<audio> ...] [-o <output> | --keepName] [--restore]
```

- The new file is `<video>.muxed.<ext>`, or the file given with `-o`.
- With `--keepName`, the new file has the name of the video, which is kept as `<video>.before_mux.<ext>` (`.before_mux.2.<ext>` and so on
  if the video has already backups, see [restore.md](restore.md)). `--keepName` can't be combined with `-o`.
- `--restore` puts back the original videos from their `.before_mux` backups and removes the muxed ones:
  `videotool mux -i <video or directory> --restore`.

```bash
videotool mux -i clip.mp4 commentary.mp3 --keepName
videotool mux -i clip.mp4 --restore
```

The `mux.bat` batch file uses `--keepName`.
