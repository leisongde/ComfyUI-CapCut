import os
import sys
from imageio_ffmpeg import get_ffmpeg_exe

executable = get_ffmpeg_exe()
os.execv(executable, [executable, *sys.argv[1:]])
