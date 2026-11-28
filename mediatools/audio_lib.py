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

"""Tool that checks the names of the audio files of a directory and fixes the links to the files that moved"""

import os
import re
import shutil
import sys
from pathlib import Path

import mediatools.audiofile as audio
import mediatools.utilities as util
import utilities.file as fil
from mediatools import log, metacopy

_FORBIDDEN_CHARS_RE: re.Pattern = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def search_on_other_drives(file: str) -> str | None:
    """Returns the path of a file on the first of the drives C, D, E and F where it exists, None if it is on none of them"""
    for drive_letter in ("C", "D", "E", "F"):
        new_file = f"{drive_letter}{file[1:]}"
        log.logger.debug("Checking existence of %s", new_file)
        if os.path.isfile(new_file):
            log.logger.debug("Found %s", new_file)
            return new_file
    log.logger.debug("Found no file")
    return None


def library_name(file: str) -> str | None:
    """Returns the library name of an audio file, '<title> - <artist>.<extension>', None (with a warning) if it has no title or no artist tag.
    The characters that are not allowed in file names are replaced by _"""
    f = audio.AudioFile(file)
    f.get_tags()
    if not f.title or not f.artist:
        log.logger.warning("File %s has no title or no artist tag", file)
        return None
    return _FORBIDDEN_CHARS_RE.sub("_", f"{f.title} - {f.artist}.{fil.extension(file)}")


def __check_file_name(file: str) -> None:
    """Renames an audio file as '<title> - <artist>.<extension>'. No existing file is overwritten"""
    if not fil.is_audio_file(file):
        return
    name = library_name(file)
    if name is None:
        return
    new_name = os.path.join(os.path.dirname(file), name)
    if new_name == file:
        return
    # samefile: a change of case only is not a name conflict on Windows
    if os.path.exists(new_name) and not Path(new_name).samefile(file):
        log.logger.warning("Can't rename %s: %s already exists", file, new_name)
        return
    log.logger.info("Renaming %s into %s", file, new_name)
    os.rename(file, new_name)


def fix_symlink(symlink: str, target_file: str) -> str | None:
    """Fixes a link whose target moved to another drive. Returns the new target, None if it can't be found"""
    old_tgt = target_file
    log.logger.info("Trying to fix symlink %s --> Target = %s", symlink, old_tgt)
    target_file = search_on_other_drives(old_tgt)
    if target_file is None:
        log.logger.error("Can't find target %s for file %s", symlink, old_tgt)
    else:
        os.remove(symlink)
        fil.create_link(target_file, symlink)
    return target_file


def __copy_link_target(symlink: str, directory: str) -> None:
    """Copies the audio file targeted by a link into the directory, as '<title> - <artist>.<extension>', after fixing the link if its target
    moved. No existing file is overwritten"""
    target = fil.read_link(symlink)
    if not os.path.isfile(target):
        target = fix_symlink(symlink, target)
    if target is None or not fil.is_audio_file(target):
        return
    log.logger.info("Symlink %s --> Target = %s", symlink, target)
    name = library_name(target)
    if name is None:
        return
    copy = os.path.join(directory, name)
    if os.path.exists(copy):
        log.logger.info("Not copying %s: %s already exists", target, copy)
        return
    shutil.copy(target, copy)
    metacopy.copy_date_and_geotag(target, copy)


def main() -> None:
    """Checks the names of the audio files and the links of a directory, and fixes the links of the files that moved"""
    util.init("audio-lib")
    me = sys.argv.pop(0)
    directory = None
    while sys.argv:
        arg = sys.argv.pop(0)
        if arg in ("-v", "--verbosity", "-g"):
            util.set_debug_level(sys.argv.pop(0))
        elif os.path.isdir(arg):
            directory = arg
    if directory is None:
        print(f"Usage: {fil.basename(me)} [-v CRITICAL|ERROR|WARNING|INFO|DEBUG] <directory>")
        sys.exit(1)
    for file in fil.dir_list(directory, recurse=False):
        if fil.is_link(file):
            __copy_link_target(file, directory)
        else:
            __check_file_name(file)
    sys.exit(0)


if __name__ == "__main__":
    main()
