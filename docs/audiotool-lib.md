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

# audiotool lib

Maintains a directory of audio files and of links (Windows shortcuts, symbolic links on the other platforms) to audio files.

```bash
audiotool lib [-v CRITICAL|ERROR|WARNING|INFO|DEBUG] <directory>
```

All the files of the directory, subdirectories included, are processed:

- An audio file is renamed `<title> - <artist>.<extension>`, from its tags.
- A link whose target is not found is searched at the same path on the drives C, D, E and F, and rewritten if found.
- The audio file targeted by a link is copied into `<directory>` as `<title> - <artist>.<extension>`, with its dates.

A file without a title or an artist tag is neither renamed nor copied (a warning is logged). The characters not allowed in file names
(`< > : " / \ | ? *`) are replaced by `_`. No existing file is overwritten.

The renaming can't be undone: there is no backup of the former names.
