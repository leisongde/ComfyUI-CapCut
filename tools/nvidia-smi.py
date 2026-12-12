#!/usr/bin/env python
import os
import subprocess
import sys


if __name__ == "__main__":
    result = subprocess.run([os.environ["CAPCUT_TELA_NVIDIA_SMI"], *sys.argv[1:]], stdout=subprocess.PIPE)
    try:
        result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        sys.stdout.buffer.write(result.stdout.decode("mbcs", errors="replace").encode("utf-8"))
    else:
        sys.stdout.buffer.write(result.stdout)
    sys.exit(result.returncode)
