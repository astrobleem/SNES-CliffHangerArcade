#!/usr/bin/env python3
"""Convert the bundled splash sound into MSU-1 audio track 900."""

import os
import subprocess

from paths import BUILD_DIR, DISTRIBUTION, FFMPEG, PROJECT_ROOT, wsl_to_windows


def generate_thunder():
    source = PROJECT_ROOT / 'data' / 'sounds' / 'loud_thunder.wav'
    # A Windows ffmpeg.exe launched from WSL needs a drive path. Native
    # Linux FFmpeg must keep /mnt/... paths intact.
    path = wsl_to_windows(source) if os.name == 'posix' and FFMPEG.lower().endswith('.exe') else str(source)
    audio = subprocess.check_output([
        FFMPEG, '-v', 'error', '-nostdin', '-i', path, '-vn',
        '-ar', '44100', '-ac', '2', '-f', 's16le', 'pipe:1',
    ], timeout=30)
    if not audio or len(audio) % 4:
        raise ValueError('Invalid stereo audio for splash track')
    for folder in (BUILD_DIR, DISTRIBUTION):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'CliffHangerArcade-900.pcm').write_bytes(b'MSU1' + bytes(4) + audio)


if __name__ == '__main__':
    generate_thunder()
