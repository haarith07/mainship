"""mainship — camera-based drone detection, identification and launch-zone estimation."""
__version__ = "0.1.1"

# the video reader prints a line for every damaged packet and failed try: the console and our own lines say what matters. Set these to see it all.
import os as _os
_os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8"); _os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")
