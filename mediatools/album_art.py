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

"""Tool that adds an album art to audio files: a given image, the one of their folder, or the one of their album found on the internet"""

import argparse
import re
import sys

import mediatools.utilities as util
from mediatools import cover_art

DEFAULT_RESCALING = "x".join(str(v) for v in cover_art.COVER_SIZE)


def parse_size(value: str) -> tuple[int, int]:
    """Converts a size WxH to a (width, height) tuple. Raises an ArgumentTypeError if it is invalid"""
    match = re.fullmatch(r"([1-9]\d*)x([1-9]\d*)", value.strip().lower())
    if not match:
        msg = f"invalid size '{value}', expected WxH, eg {DEFAULT_RESCALING}"
        raise argparse.ArgumentTypeError(msg)
    return int(match[1]), int(match[2])


def parse_threads(value: str) -> int:
    """Converts a number of threads to an integer. Raises an ArgumentTypeError if it is not a positive integer"""
    if not value.strip().isdigit() or int(value) < 1:
        msg = f"invalid number of threads '{value}', expected a positive integer"
        raise argparse.ArgumentTypeError(msg)
    return int(value)


def main() -> None:
    """Adds an album art to audio files. Exits with code 1 if some files got none"""
    util.init("album-art")
    parser = argparse.ArgumentParser(
        description="Adds an album art to audio files: the given image, else the JPG file of their folder, "
        "else the cover of their album found on the internet and saved as '<artist> - <album>.cover.jpg'. "
        "Without any JPG and with no clear album, the album of each file is guessed from its tags or its name "
        "'<artist> - <title>', and its cover is not saved. The files that already have a cover are skipped, unless --force is used"
    )
    parser.add_argument(
        util.INPUT_FILES, metavar="N", type=str, nargs="+", help="Audio files and/or directories, optionally with the image to use as cover"
    )
    parser.add_argument(
        "--scale", type=parse_size, help=f"Size of the embedded image, {DEFAULT_RESCALING} by default. It is cropped if its proportions differ"
    )
    parser.add_argument("--force", action="store_true", help="Replace the cover of the files that already have one (they are skipped by default)")
    parser.add_argument(
        "--threads",
        type=parse_threads,
        default=cover_art.DEFAULT_THREADS,
        help=f"Number of files processed in parallel (default: {cover_art.DEFAULT_THREADS})",
    )
    util.add_verbosity_arg(parser)
    util.add_hw_accel_arg(parser)
    kwargs = util.parse_media_args(parser, expand_inputs=False)

    if not cover_art.apply_album_art(
        kwargs[util.INPUT_FILES], size=kwargs.get("scale", cover_art.COVER_SIZE), force=kwargs.get("force", False), threads=kwargs["threads"]
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
