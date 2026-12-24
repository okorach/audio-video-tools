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

# This script multiplexes an extra audio track
# in a video file with already one audio track

"""Tool that adds audio tracks to a video file"""

import sys
import argparse
from mediatools import log
import utilities.file as fil
import mediatools.videofile as video
import mediatools.utilities as util
from mediatools import backups


def main() -> None:
    """Adds audio tracks to a video file"""
    util.init("video-mux")
    parser = argparse.ArgumentParser(description="Multiplexes a video file with several audio tracks")
    util.add_input_args(parser, "List of files to mux", required=False)
    util.add_output_args(parser, "Output file to generate")
    parser.add_argument("--keepName", action="store_true", help="The new file has the name of the video, which is kept as <video>.before_mux.<ext>")
    backups.add_restore_arg(parser)
    util.add_verbosity_arg(parser)
    util.add_hw_accel_arg(parser)
    kwargs = util.parse_media_args(parser, expand_inputs=False)
    if kwargs.pop("restore", False):
        backups.restore(kwargs[util.INPUT_FILES], backups.MUX)
        return
    afiles = backups.expand_inputs(kwargs.pop(util.INPUT_FILES), (fil.FileType.VIDEO_FILE, fil.FileType.AUDIO_FILE))
    vfile = None
    for f in afiles.copy():
        if fil.is_video_file(f):
            vfile = f
            afiles.remove(f)
            break
    if vfile is None:
        log.logger.error("One video file should be listed to mux, aborting...")
        sys.exit(2)
    log.logger.info("Muxing audio files %s in video file %s", str(afiles), vfile)
    videofile = video.VideoFile(vfile)
    output = videofile.add_audio_tracks(*afiles, out_file=kwargs.get(util.OUTPUT_FILE, None), keep_name=kwargs.get("keepName", False))
    util.generated_file(output)


if __name__ == "__main__":
    main()
