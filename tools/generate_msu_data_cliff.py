#!/usr/bin/env python3
"""Build Cliff Hanger Arcade MSU-1 video and optional PCM tracks.

Times are absolute, end-exclusive laserdisc frame intervals at 30000/1001 Hz.
Decode each source once and split on those boundaries. The 24000/1001 Hz
video is stored as 256x160, 4bpp frames of up to 512 unique tile patterns.
"""

import os
import sys

# Each worker scores many small matrices. Keep BLAS single-threaded to avoid
# oversubscription and the corrupted tilemaps seen with concurrent BLAS pools.
os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['MKL_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'

import tempfile
import xml.etree.ElementTree as ET
import subprocess
import concurrent.futures
import time
import glob
import hashlib
import io
import argparse
import shutil
import struct
import json
from pathlib import Path
import numpy as np
from PIL import Image
from lua_scene_exporter_cliff import SCENE_PREFIXES
from tiledpalettequant import (RGB_WEIGHTS, color_distances, fit_tile_palettes,
                               map_tiles, palette_colors)

# ---------- Configuration ----------
from paths import (PROJECT_ROOT, BUILD_DIR, TOOLS_DIR, DISTRIBUTION,
                   CLIFF_FRAMEFILE, FFMPEG, wsl_to_windows)

PROJECT_DIR = str(PROJECT_ROOT)
EVENTS_DIR = os.path.join(PROJECT_DIR, 'data', 'events')
CHAPTERS_DIR = os.path.join(PROJECT_DIR, 'data', 'chapters')
MSU_WRITER = os.path.join(str(TOOLS_DIR), 'msu1blockwriter.py')


DEFAULT_FRAMEFILE = str(CLIFF_FRAMEFILE)
FPS = 24  # MSU-1 playback fps (msu1blockwriter uses integer)
SOURCE_FPS = 30000 / 1001  # NTSC laserdisc
BPP = 4
PALETTES = 8
MAX_COLORS = PALETTES * (2 ** BPP)  # 8 * 16 = 128 (8 sub-palettes for color fidelity)
MAX_TILES = 512  # VRAM tile buffer: 512 tiles at 4BPP (32 bytes/tile) = $4000 bytes
FRAME_WIDTH = 256
FRAME_HEIGHT = 160
TILEMAP_TARGET_SIZE = 1280  # 32x20 tiles * 2 bytes per entry

# Dithering method constants
DITHER_NONE = 'none'
DITHER_FLOYD_STEINBERG = 'floyd-steinberg'
DITHER_ORDERED = 'ordered'
DEFAULT_DITHER = DITHER_NONE

# 4x4 Bayer threshold matrix normalized to BGR555 quantization step (~+-4.1 in RGB-255 space)
_BAYER_4x4 = np.array([
    [ 0,  8,  2, 10],
    [12,  4, 14,  6],
    [ 3, 11,  1,  9],
    [15,  7, 13,  5],
], dtype=np.float32)
_BAYER_4x4_SCALED = ((_BAYER_4x4 + 0.5) / 16.0 - 0.5) * (255.0 / 31.0)

# Scale mode constants for frame extraction
SCALE_STRETCH = 'stretch'
SCALE_FIT = 'fit'
SCALE_CROP = 'crop'

AUDIO_SAMPLE_RATE = 44100
AUDIO_CHANNELS = 2
MSU1_AUDIO_HEADER = b"MSU1" + struct.pack('<I', 0)  # "MSU1" + loop point (0 = no loop)

ROM_NAME = 'CliffHangerArcade'
MSU_TITLE = "CLIFF HANGER ARCADE"
OUTPUT_MSU = os.path.join(str(BUILD_DIR), f'{ROM_NAME}.msu')
FINAL_MSU_PATH = os.path.join(str(DISTRIBUTION), f'{ROM_NAME}.msu')


def _build_scale_filter(width, height, scale_mode, aspect_ratio=None):
    """Build ffmpeg video filter chain for scaling to the target resolution.

    Returns a list of ffmpeg filter strings (to be comma-joined into a -vf chain).

    Scale modes:
      stretch: scale=W:H (forces exact dimensions, may distort)
      fit:     scale to fit inside WxH, pad with black bars
      crop:    scale to cover WxH, center-crop overflow
    """
    filters = []

    # Aspect ratio override (pre-scale) — only meaningful for fit/crop
    if aspect_ratio and scale_mode != SCALE_STRETCH:
        ar = aspect_ratio.replace('/', ':')
        ar_w, ar_h = ar.split(':')
        filters.append(f'scale=trunc(ih*{ar_w}/{ar_h}/2)*2:ih')
        filters.append('setsar=1')

    if scale_mode == SCALE_FIT:
        filters.append(f'scale={width}:{height}:force_original_aspect_ratio=decrease')
        filters.append(f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black')
    elif scale_mode == SCALE_CROP:
        filters.append(f'scale={width}:{height}:force_original_aspect_ratio=increase')
        filters.append(f'crop={width}:{height}')
    else:
        # stretch (default)
        filters.append(f'scale={width}:{height}')

    return filters


def read_framefile(framefile_path=None):
    """Resolve the single Daphne segment and the LD number of its first frame."""
    path = Path(framefile_path or CLIFF_FRAMEFILE).resolve()
    lines = [line.strip() for line in path.read_text(encoding='utf-8-sig').splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    if len(lines) != 2 or len(lines[1].split(None, 1)) != 2:
        raise ValueError(f'{path}: expected a directory then one "<frame> <file.m2v>" entry')
    first, filename = lines[1].split(None, 1)
    video = (path.parent / lines[0].replace('\\', '/') / filename.replace('\\', '/')).resolve()
    return str(video), str(video.with_suffix('.ogg')), int(first)


def parse_cliff_framefile(framefile_path=None):
    """Original two-path API for callers that don't need timing."""
    return read_framefile(framefile_path)[:2]


def resolve_sources(args):
    video = audio = None
    first = 0
    if args.framefile or (not args.video and CLIFF_FRAMEFILE.is_file()):
        video, audio, first = read_framefile(args.framefile)
    if args.video:
        video = args.video
        audio = str(Path(video).with_suffix('.ogg'))
    if args.audio:
        audio = args.audio
    if not args.skip_extract and (not video or not Path(video).is_file()):
        raise ValueError(f'Video not found. Supply --video or a valid --framefile ({video or CLIFF_FRAMEFILE})')
    if not args.skip_audio and (not audio or not Path(audio).is_file()):
        if args.audio:
            raise ValueError(f'Audio not found: {audio}')
        print('No matching .ogg file. Continuing without audio extraction.')
        audio = None
    return video, audio, first - args.frame_offset


def chapter_ranges(chapters, origin, allow_manual=False):
    """Yield the absolute [start, end) intervals, excluding script-only nodes."""
    for name, cdir, xml in chapters:
        root = ET.parse(xml).getroot()
        start = root.find('timeline/timestart')
        end = root.find('timeline/timeend')
        if allow_manual and start is None and end is None:
            # Hand-supplied cached frames need no extraction timeline.
            yield Path(cdir), None, None
            continue
        if start is None or end is None:
            raise ValueError(f'{name}: missing chapter timeline')
        if 'frame' not in start.attrib and 'frame' not in end.attrib and start.attrib == end.attrib:
            continue
        if 'frame' not in start.attrib or 'frame' not in end.attrib:
            raise ValueError(f'{name}: missing laserdisc frame attributes')
        first, last = int(start.attrib['frame']), int(end.attrib['frame'])
        if first > last or (first != last and first < origin):
            raise ValueError(f'{name}: invalid LD range {first}..{last} for source origin {origin}')
        if first * 4 // 5 < last * 4 // 5:
            yield Path(cdir), first, last


def _source_id(path):
    path = Path(path).resolve()
    stat = path.stat()
    return [str(path), stat.st_mtime_ns, stat.st_size]


def _read_manifest(stamp):
    try:
        data = json.loads(stamp.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_manifest(stamp, data):
    temporary = stamp.with_suffix('.tmp')
    temporary.write_text(json.dumps(data))
    temporary.replace(stamp)


def _png_signature(pngs):
    signature = []
    for p in pngs:
        stat = p.stat()
        signature.append([p.name, stat.st_mtime_ns, stat.st_size])
    return signature


def _ffmpeg_input(source):
    windows = os.name == 'posix' and FFMPEG.lower().endswith('.exe')
    path = wsl_to_windows(Path(source).resolve()) if windows else str(source)
    return [FFMPEG, '-nostdin', '-loglevel', 'error', '-i', path]


def extract_video(ranges, video, origin, args):
    """Decode once, sharing frames between overlapping branches and death scenes."""
    filters = ['yadif=deint=interlaced', 'setpts=PTS-STARTPTS', 'fps=24000/1001']
    scale = _build_scale_filter(FRAME_WIDTH, FRAME_HEIGHT, args.scale_mode, args.aspect_ratio)
    source = _source_id(video)
    pending = []
    count = 0
    total = 0
    for cdir, first, last in ranges:
        # Round each absolute boundary exactly as the event compiler does.
        begin = (first * 4 // 5) - (origin * 4 // 5)
        end = (last * 4 // 5) - (origin * 4 // 5)
        stamp = cdir / '.msu-source.json'
        metadata = {'source': source, 'filters': filters + scale, 'range': [begin, end],
                    'vsync': 0,
                    'ld': [first, last], 'origin': origin}
        pngs = sorted(cdir.glob('*.gfx_video.png'))
        total += end - begin
        if (not args.clean and len(pngs) == end - begin and
                _read_manifest(stamp) == dict(metadata, frames=_png_signature(pngs))):
            count += 1
            print(f'[{count:3d}/{len(ranges)}] {cdir.name}: {len(pngs)} frames (cached)')
            continue
        pending.append((begin, end, cdir, metadata))

    if not pending:
        return total
    pending.sort(reverse=True)
    start, stop = pending[-1][0], max(item[1] for item in pending)
    # Raw MPEG-2 has no reliable timestamp index. Decode sequentially and trim
    # before scaling, even if only a late chapter needs re-extraction.
    filters += [f'trim=start_frame={start}:end_frame={stop}', 'setpts=PTS-STARTPTS']
    # The fps filter already established our playback cadence. Do not let a
    # second rate conversion at the muxer insert duplicates on long sources.
    cmd = _ffmpeg_input(video) + ['-an', '-vf', ','.join(filters + scale),
                                  '-vsync', '0', '-frames:v', str(stop - start),
                                  '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1']
    active = []
    frame_size = FRAME_WIDTH * FRAME_HEIGHT * 3
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as process:
        try:
            for index in range(start, stop):
                raw = process.stdout.read(frame_size)
                if len(raw) != frame_size:
                    raise ValueError(f'Video ended at frame {index}, expected {stop}. Check the framefile and source.')
                while pending and pending[-1][0] == index:
                    task = pending.pop()
                    cdir = task[2]
                    # An interrupted extraction must never be packaged as a
                    # successful conversion, even when using --skip-extract.
                    _write_manifest(cdir / '.msu-source.json', {'incomplete': True})
                    (cdir / '.msu-encoder.json').unlink(missing_ok=True)
                    for old in cdir.glob('*.gfx_video.png'):
                        old.unlink()
                    active.append(task)
                if not active:
                    continue
                frame = Image.frombytes('RGB', (FRAME_WIDTH, FRAME_HEIGHT), raw)
                for begin, end, cdir, metadata in active:
                    target = cdir / f'video_{index - begin + 1:06d}.gfx_video.png'
                    frame.save(target, compress_level=1)
                    if index + 1 == end:
                        frames = _png_signature(sorted(cdir.glob('*.gfx_video.png')))
                        _write_manifest(cdir / '.msu-source.json', dict(metadata, frames=frames))
                        count += 1
                        print(f'[{count:3d}/{len(ranges)}] {cdir.name}: {len(frames)} frames')
                active = [task for task in active if task[1] > index + 1]
        finally:
            process.stdout.close()
        if process.wait():
            raise ValueError(f'FFmpeg failed to decode {video}')
    return total


def extract_audio(ranges, audio, origin, args):
    """Slice one decoded stereo stream at exact sample boundaries."""
    source = _source_id(audio)
    pending = []
    count = 0
    for cdir, first, last in ranges:
        begin = (first - origin) * AUDIO_SAMPLE_RATE * 1001 // 30000
        end = (last - origin) * AUDIO_SAMPLE_RATE * 1001 // 30000
        metadata = {'source': source, 'samples': [begin, end]}
        pcm = cdir / 'sfx_video.pcm'
        stamp = cdir / '.msu-audio.json'
        if (not args.clean and pcm.is_file() and
                pcm.stat().st_size == 8 + 4 * (end - begin) and
                _read_manifest(stamp) == metadata):
            count += 1
            print(f'[{count:3d}/{len(ranges)}] {cdir.name}: audio (cached)')
            continue
        pending.append((pcm, stamp, metadata))

    if pending:
        cmd = _ffmpeg_input(audio) + ['-vn', '-ar', str(AUDIO_SAMPLE_RATE), '-ac',
                                      str(AUDIO_CHANNELS), '-f', 's16le', 'pipe:1']
        with tempfile.TemporaryFile() as stream:
            subprocess.run(cmd, stdout=stream, check=True)
            for pcm, stamp, metadata in pending:
                begin, end = metadata['samples']
                stream.seek(begin * 4)
                size = (end - begin) * 4
                data = stream.read(size)
                # Very short Vorbis encoder padding differences at the end of
                # the last chapter should not cut a track short.
                if len(data) + 4 * 1024 < size:
                    raise ValueError(f'{pcm.parent.name}: audio ends before the chapter does')
                temporary = pcm.parent / '.msu-audio.tmp'
                temporary.write_bytes(MSU1_AUDIO_HEADER + data.ljust(size, b'\0'))
                temporary.replace(pcm)
                _write_manifest(stamp, metadata)
                count += 1
                print(f'[{count:3d}/{len(ranges)}] {pcm.parent.name}: audio extracted')
    return count


def copy_tracks(chapters):
    """Retain the original standalone audio build, even with --skip-package."""
    count = 0
    for name, cdir, _ in chapters:
        pcm = Path(cdir) / 'sfx_video.pcm'
        if not pcm.is_file():
            continue
        ids = list(Path(cdir).glob('chapter.id*'))
        if len(ids) != 1:
            raise ValueError(f'{name} must have exactly one chapter.id file')
        chapter_id = int(ids[0].name[len('chapter.id'):].lstrip('.'))
        for out in (BUILD_DIR, DISTRIBUTION):
            out.mkdir(parents=True, exist_ok=True)
            shutil.copy2(pcm, out / f'{ROM_NAME}-{chapter_id}.pcm')
        count += 1
    return count


# ---------- Tile Conversion ----------
def pad_tilemap(tilemap_file):
    """Pad tilemap to 32x20 (1280 bytes) for SNES compatibility."""
    with open(tilemap_file, 'rb') as f:
        data = f.read()
    if len(data) < TILEMAP_TARGET_SIZE:
        with open(tilemap_file, 'wb') as f:
            f.write(data)
            f.write(b'\x00' * (TILEMAP_TARGET_SIZE - len(data)))

def read_snes_palette(palette_file):
    """Read a SNES BGR555 palette file as an (N, 3) float32 RGB array.

    SNES color format: 0BBBBBGG GGGRRRRR (little-endian 16-bit)
    Returns RGB values scaled to 0.0-255.0 for distance computation.
    """
    with open(palette_file, 'rb') as f:
        data = f.read()
    num_colors = len(data) // 2
    palette = np.zeros((max(16, num_colors), 3), dtype=np.float32)
    for i in range(num_colors):
        bgr555 = struct.unpack_from('<H', data, i * 2)[0]
        palette[i, 0] = (bgr555 & 0x1F) * (255.0 / 31.0)         # R
        palette[i, 1] = ((bgr555 >> 5) & 0x1F) * (255.0 / 31.0)  # G
        palette[i, 2] = ((bgr555 >> 10) & 0x1F) * (255.0 / 31.0) # B
    return palette


def rgb_to_bgr555(r, g, b):
    """Convert 8-bit RGB to SNES BGR555 (16-bit value)."""
    r5 = int(round(r * 31.0 / 255.0)) & 0x1F
    g5 = int(round(g * 31.0 / 255.0)) & 0x1F
    b5 = int(round(b * 31.0 / 255.0)) & 0x1F
    return r5 | (g5 << 5) | (b5 << 10)


def bgr555_to_rgb_float(bgr555):
    """Convert BGR555 to (R, G, B) as floats in 0-255 range."""
    r = (bgr555 & 0x1F) * (255.0 / 31.0)
    g = ((bgr555 >> 5) & 0x1F) * (255.0 / 31.0)
    b = ((bgr555 >> 10) & 0x1F) * (255.0 / 31.0)
    return (r, g, b)


def simple_kmeans(data, k, max_iter=20):
    """K-means++ clustering on (N, D) float32 array. Returns (labels, centers)."""
    N = data.shape[0]
    if N <= k:
        labels = np.arange(N, dtype=np.int32)
        centers = data.copy()
        # Pad with duplicates if fewer points than clusters
        if N < k:
            centers = np.vstack([centers, np.tile(centers[0], (k - N, 1))])
            labels = np.arange(N, dtype=np.int32)
        return labels, centers

    rng = np.random.RandomState(42)

    # K-means++ initialization
    centers = np.empty((k, data.shape[1]), dtype=data.dtype)
    idx = rng.randint(N)
    centers[0] = data[idx]

    for c in range(1, k):
        dists = np.min(np.sum((data[:, None, :] - centers[None, :c, :]) ** 2, axis=2), axis=1)
        total = dists.sum()
        if total == 0:
            # All points identical — pick random
            idx = rng.randint(N)
        else:
            probs = dists / total
            probs /= probs.sum()  # renormalize for float rounding
            idx = rng.choice(N, p=probs)
        centers[c] = data[idx]

    for _ in range(max_iter):
        dists = np.sum((data[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels = np.argmin(dists, axis=1).astype(np.int32)

        new_centers = np.empty_like(centers)
        for c in range(k):
            mask = labels == c
            if mask.any():
                new_centers[c] = data[mask].mean(axis=0)
            else:
                new_centers[c] = centers[c]

        if np.allclose(new_centers, centers):
            break
        centers = new_centers

    return labels, centers


def _load_rgb(png_path, grayscale):
    with Image.open(png_path) as image:
        if grayscale:
            image = image.convert('L')
        return np.array(image.convert('RGB'), dtype=np.float32)


def _rgb_tiles(rgb):
    """Keep fractional precision until palette entries are written to CGRAM."""
    h, w = rgb.shape[:2]
    if h % 8 or w % 8:
        raise ValueError(f'Frame size {w}x{h} is not aligned to 8x8 tiles')
    tiles = rgb.reshape(h // 8, 8, w // 8, 8, 3).transpose(0, 2, 1, 3, 4)
    return tiles.reshape(-1, 64, 3) * (31.0 / 255.0)


def _fit_palettes(tiles, num_palettes, method):
    labels = None
    if method == 'kmeans':
        labels, _ = simple_kmeans(tiles.mean(axis=1), num_palettes)
    elif method != 'tileaware':
        raise ValueError(f'Unknown palette method {method}')
    return fit_tile_palettes(tiles, num_palettes, initial_labels=labels)


def compute_shared_palette(png_paths, num_palettes=PALETTES, grayscale=False,
                           palette_method='kmeans'):
    """Learn one set of colors from the sampled frames, retaining pixel counts."""
    tiles = np.concatenate([_rgb_tiles(_load_rgb(path, grayscale)) for path in png_paths])
    return _fit_palettes(tiles, num_palettes, palette_method)


def compute_shared_palette_tileaware(png_paths, num_palettes=PALETTES, grayscale=False):
    return compute_shared_palette(png_paths, num_palettes, grayscale, 'tileaware')


def _floyd_steinberg(rgb, labels, palettes):
    """Diffuse within palette boundaries. Limit residuals from out-of-gamut colors."""
    height, width = rgb.shape[:2]
    pixels = rgb * (31.0 / 255.0)
    colors = palette_colors(palettes)
    output = np.empty((height, width), dtype=np.uint8)
    pal_map = labels.repeat(8, axis=0).repeat(8, axis=1)
    # Each of the four diffusion destinations has a larger x + 2*y. Pixels on
    # the same diagonal can therefore be processed together without races.
    for diagonal in range(width + 2 * (height - 1)):
        y = np.arange(max(0, (diagonal - width + 2) // 2), min(height, diagonal // 2 + 1))
        x = diagonal - 2 * y
        p = pal_map[y, x]
        candidates = colors[p]
        delta = pixels[y, x, None, :] - candidates
        nearest = np.sum(delta * delta * RGB_WEIGHTS, axis=2).argmin(axis=1)
        output[y, x] = nearest + 1
        # Otherwise one missing hue can cause a long trail of unrelated dots.
        error = delta[np.arange(len(x)), nearest].clip(-1.5, 1.5)
        for dx, dy, weight in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
            xx, yy = x + dx, y + dy
            valid = (xx >= 0) & (xx < width) & (yy < height)
            same = pal_map[yy[valid], xx[valid]] == p[valid]
            destinations = np.flatnonzero(valid)[same]
            pixels[yy[destinations], xx[destinations]] += error[destinations] * (weight / 16.0)
    return output


def _map_pixels(rgb, tiles, palettes, dither_method):
    height, width = rgb.shape[:2]
    # Cluster numbers from another frame have no relation to palette IDs.
    # Score every palette using the original pixels and its actual opaque colors.
    indices, labels = map_tiles(tiles, palettes)
    grid = labels.reshape(height // 8, width // 8)
    if dither_method == DITHER_FLOYD_STEINBERG:
        return _floyd_steinberg(rgb, grid, palettes), grid
    if dither_method == DITHER_ORDERED:
        # Center the pattern on the original RGB, before 5-bit rounding.
        pattern = np.tile(_BAYER_4x4_SCALED, (2, 2)).reshape(64, 1)
        shifted = (tiles + pattern * (31.0 / 255.0)).clip(0, 31)
        for p, colors in enumerate(palette_colors(palettes)):
            mask = labels == p
            distances = color_distances(shifted[mask].reshape(-1, 3), colors)
            indices[mask] = distances.argmin(axis=1).reshape(-1, 64) + 1
    elif dither_method != DITHER_NONE:
        raise ValueError(f'Unknown dither method {dither_method}')
    blocks = indices.reshape(height // 8, width // 8, 8, 8)
    return blocks.transpose(0, 2, 1, 3).reshape(height, width), grid


def _orientations(blocks):
    """Yield 8x8 blocks in SNES order (bit 14 horizontal, bit 15 vertical)."""
    yield blocks
    yield blocks[:, :, ::-1]
    yield blocks[:, ::-1]
    yield blocks[:, ::-1, ::-1]


def encode_tiles_4bpp(pixel_indices, tile_palettes, width, height):
    """Encode 4bpp tiles, sharing exact and mirrored patterns across palettes."""
    tiles = pixel_indices.reshape(height // 8, 8, width // 8, 8)
    tiles = tiles.transpose(0, 2, 1, 3).reshape(-1, 8, 8)
    tilemap = np.asarray(tile_palettes, dtype='<u2').ravel() << 10
    lookup = {}
    unique = []
    for i, tile in enumerate(tiles):
        key = tile.tobytes()
        if key not in lookup:
            index = len(unique)
            unique.append(tile)
            for flip, variant in enumerate(_orientations(tile[None])):
                lookup.setdefault(variant.tobytes(), index | (flip << 14))
        tilemap[i] |= lookup[key]

    # Two pairs of planes, interleaved per scanline, most significant bit first.
    planes = np.asarray(unique)[:, :, None, :] >> np.arange(4, dtype=np.uint8)[None, :, None]
    packed = np.packbits(planes & 1, axis=-1).reshape(-1, 8, 2, 2)
    return packed.transpose(0, 2, 1, 3).tobytes(), tilemap.astype('<u2').tobytes()


def per_tile_palette_optimize(png_path, pal_file, tile_file, map_file,
                              num_palettes=PALETTES, dither_method=DEFAULT_DITHER,
                              grayscale=False, shared_palette=None,
                              palette_method='tileaware'):
    """Encode full-color PNG pixels, returning the RGB source for tile reduction."""
    if not 1 <= num_palettes <= PALETTES:
        raise ValueError(f'Expected 1..{PALETTES} palettes')
    rgb = _load_rgb(png_path, grayscale)
    tiles = _rgb_tiles(rgb)
    palettes = shared_palette
    if palettes is None:
        palettes = _fit_palettes(tiles, num_palettes, palette_method)
    elif np.shape(palettes) != (num_palettes, 16):
        raise ValueError('Shared palette must contain 16 colors per sub-palette')

    indices, labels = _map_pixels(rgb, tiles, palettes, dither_method)
    tile_data, tilemap_data = encode_tiles_4bpp(indices, labels, rgb.shape[1], rgb.shape[0])
    Path(pal_file).write_bytes(np.asarray(palettes, dtype='<u2').tobytes())
    Path(tile_file).write_bytes(tile_data)
    Path(map_file).write_bytes(tilemap_data)
    return rgb


def decode_tiles_4bpp_rgb(tiles_raw, palette_rgb, tile_pal_offsets=None):
    """Decode SNES 4BPP tiles to RGB values using the frame's actual palette.

    tiles_raw: (N, 32) uint8 array of raw SNES 4BPP tile data
    palette_rgb: (C, 3) float32 array of RGB values (C=16 single, C=128 multi)
    tile_pal_offsets: optional (N,) uint16, per-tile palette base offset
                      (palette_num * 16). If None, all tiles use palette 0.
    Returns: (N, 192) float32 array (64 pixels x 3 RGB channels)

    SNES 4BPP tile format (32 bytes per 8x8 tile):
      Bytes  0-15: bitplanes 0,1 interleaved by row (2 bytes/row x 8 rows)
      Bytes 16-31: bitplanes 2,3 interleaved by row (2 bytes/row x 8 rows)
    Each pixel's 4-bit color index = bp0 | (bp1<<1) | (bp2<<2) | (bp3<<3)
    """
    indices = _decode_indices(tiles_raw).reshape(len(tiles_raw), 64)
    if tile_pal_offsets is not None:
        indices = indices.astype(np.uint16) + tile_pal_offsets[:, None]
    return palette_rgb[indices].reshape(len(tiles_raw), 192)


def _decode_indices(tiles):
    planes = np.unpackbits(tiles.reshape(-1, 2, 8, 2, 1), axis=-1)
    planes = planes.transpose(0, 2, 4, 1, 3).reshape(-1, 8, 8, 4)
    return planes @ np.array([1, 2, 4, 8], dtype=np.uint8)


def _replacement_costs(indices, entries, palette, source):
    """Score every stored pattern in each position's own palette, including flips."""
    costs = np.full((len(entries), len(indices)), np.inf, dtype=np.float32)
    flips = np.zeros(costs.shape, dtype=np.uint16)
    pal_ids = (entries >> 10) & 7
    weights = np.sqrt(RGB_WEIGHTS)
    for p in np.unique(pal_ids):
        rows = np.flatnonzero(pal_ids == p)
        target = (source[rows] * weights).reshape(len(rows), -1)
        candidates = palette[16 * int(p) + indices] * weights
        # A flip changes the dot product but leaves the squared norm unchanged.
        norms = (target * target).sum(axis=1)[:, None] + (candidates ** 2).sum(axis=(1, 2, 3))
        for flip, oriented in enumerate(_orientations(candidates)):
            distance = norms - 2 * (target @ oriented.reshape(len(indices), -1).T)
            better = distance < costs[rows]
            costs[rows] = np.where(better, distance, costs[rows])
            flips[rows] = np.where(better, flip << 14, flips[rows])
    return costs, flips


def _select_patterns(costs, current, max_tiles):
    """Remove the pattern whose loss costs least across all map references.

    Track the next surviving choice at each position. If a replacement itself
    gets removed later, rescore against the original pixels, never a merge chain.
    """
    rows = np.arange(len(current))
    alive = np.ones(costs.shape[1], dtype=bool)
    error = costs[rows, current]
    costs[rows, current] = np.inf
    alternate = costs.argmin(axis=1)
    for _ in range(len(alive) - max_tiles):
        increase = costs[rows, alternate] - error
        penalty = np.bincount(current, weights=increase, minlength=len(alive))
        penalty[~alive] = np.inf
        drop = penalty.argmin()
        alive[drop] = False
        moved = current == drop
        current[moved] = alternate[moved]
        error[moved] = costs[moved, current[moved]]
        costs[:, drop] = np.inf
        costs[moved, current[moved]] = np.inf
        changed = moved | (alternate == drop)
        alternate[changed] = costs[changed].argmin(axis=1)
    return alive


def reduce_tiles(tile_file, tilemap_file, palette_file, max_tiles=MAX_TILES,
                 source_rgb=None):
    """Fit the VRAM budget with source-aware, palette-safe pattern reuse."""
    if not 1 <= max_tiles <= MAX_TILES:
        raise ValueError(f'Expected 1..{MAX_TILES} tiles')
    tiles = np.frombuffer(Path(tile_file).read_bytes(), dtype=np.uint8).reshape(-1, 32)
    if len(tiles) <= max_tiles:
        return

    palette = read_snes_palette(palette_file)
    entries = np.frombuffer(Path(tilemap_file).read_bytes(), dtype='<u2')
    original = entries & 0x3ff
    indices = _decode_indices(tiles)
    if source_rgb is None:
        # Standalone reduction of an existing frame, including mirrored entries.
        displayed = np.stack(list(_orientations(indices)))[entries >> 14, original]
        source = palette[displayed + ((entries >> 10) & 7)[:, None, None] * 16]
    else:
        h, w = source_rgb.shape[:2]
        source = source_rgb.reshape(h // 8, 8, w // 8, 8, 3).transpose(0, 2, 1, 3, 4)
        source = source.reshape(-1, 8, 8, 3)

    costs, flips = _replacement_costs(indices, entries, palette, source)
    current = original.copy()
    alive = _select_patterns(costs, current, max_tiles)
    flags = entries & 0xfc00
    moved = current != original
    flags[moved] = (flags[moved] & 0x3c00) | flips[moved, current[moved]]
    remap = (np.cumsum(alive) - 1).astype(np.uint16)
    Path(tile_file).write_bytes(tiles[alive].tobytes())
    Path(tilemap_file).write_bytes((flags | remap[current]).astype('<u2').tobytes())


def convert_frame_superfamiconv(png_path, num_palettes=PALETTES,
                                dither_method=DEFAULT_DITHER,
                                max_tiles=MAX_TILES, grayscale=False,
                                shared_palette=None,
                                palette_method='tileaware'):
    """Convert one PNG frame to SNES tiles/tilemap/palette.

    Uses per-tile sub-palette optimization with configurable dithering
    for smooth gradients and high color fidelity.
    """
    base = os.path.splitext(png_path)[0]
    pal_file = base + '.palette'
    tile_file = base + '.tiles'
    map_file = base + '.tilemap'

    try:
        if not 1 <= max_tiles <= MAX_TILES:
            raise ValueError(f'Expected 1..{MAX_TILES} tiles')
        source = per_tile_palette_optimize(
            png_path, pal_file, tile_file, map_file, num_palettes=num_palettes,
            dither_method=dither_method, grayscale=grayscale,
            shared_palette=shared_palette, palette_method=palette_method)
        reduce_tiles(tile_file, map_file, pal_file, max_tiles, source_rgb=source)
        pad_tilemap(map_file)
    except Exception as e:
        return False, str(e)

    return True, ""


def compute_chapter_palette(pngs, num_palettes, grayscale, palette_method):
    """Sample the whole chapter, including its last frame, for both CLI and GUI."""
    sample = np.linspace(0, len(pngs) - 1, min(20, len(pngs)), dtype=int)
    return compute_shared_palette([pngs[i] for i in sample], num_palettes,
                                  grayscale, palette_method)


def convert_chapter_frames(chapter_dir, max_workers=4, num_palettes=PALETTES,
                           dither_method=DEFAULT_DITHER, max_tiles=MAX_TILES,
                           grayscale=False, shared_palette_enabled=False,
                           palette_method='tileaware'):
    """Convert all PNG frames in a chapter directory to SNES tiles."""
    pngs = sorted(glob.glob(os.path.join(chapter_dir, "*.gfx_video.png")))
    if not pngs:
        return 0

    # Animation often holds the same frame for several ticks. Reuse only exact
    # PNG matches within this chapter, preserving every playback timestamp.
    unique = {}
    duplicates = []
    for png in pngs:
        data = Path(png).read_bytes()
        key = hashlib.sha256(data).digest()
        if key in unique:
            duplicates.append((Path(unique[key]), Path(png)))
            continue
        unique[key] = png
        with Image.open(io.BytesIO(data)) as image:
            if image.size != (FRAME_WIDTH, FRAME_HEIGHT) or image.mode != 'RGB':
                raise ValueError(f'{png}: expected RGB {FRAME_WIDTH}x{FRAME_HEIGHT}, '
                                 f'got {image.mode} {image.width}x{image.height}. Re-extract this chapter.')

    shared_pal = None
    if shared_palette_enabled:
        shared_pal = compute_chapter_palette(pngs, num_palettes, grayscale, palette_method)

    converted = 0
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(convert_frame_superfamiconv, p,
                                   num_palettes=num_palettes,
                                   dither_method=dither_method,
                                   max_tiles=max_tiles,
                                   grayscale=grayscale,
                                   shared_palette=shared_pal,
                                   palette_method=palette_method): p for p in unique.values()}
        for future in concurrent.futures.as_completed(futures):
            success, err = future.result()
            if success:
                converted += 1
            else:
                failed += 1
                if failed <= 3:  # Only print first few errors
                    print(f"    WARN: Failed {os.path.basename(futures[future])}: {err}")

    if not failed:
        for original, copy in duplicates:
            for ext in ('.tiles', '.tilemap', '.palette'):
                shutil.copyfile(original.with_suffix(ext), copy.with_suffix(ext))
        converted += len(duplicates)
    return converted


def _conversion_signature(pngs, args):
    """Invalidate legacy conversions and any change to input frames or quality."""
    return {
        'encoder': 2,
        'method': args.palette_method, 'palettes': args.palettes,
        'shared': args.shared_palette, 'dither': args.dither,
        'grayscale': args.grayscale, 'tiles': args.max_tiles,
        'frames': _png_signature(pngs),
    }


def _cache_matches(stamp, signature, pngs):
    try:
        if json.loads(stamp.read_text()) != signature:
            return False
        for p in pngs:
            size = p.with_suffix('.tiles').stat().st_size
            if (not 0 < size <= 32 * signature['tiles'] or size % 32
                    or p.with_suffix('.tilemap').stat().st_size != TILEMAP_TARGET_SIZE
                    or p.with_suffix('.palette').stat().st_size != 32 * signature['palettes']):
                return False
        return True
    except (OSError, ValueError):
        return False


# ---------- Main Pipeline ----------
def main():
    parser = argparse.ArgumentParser(
        description='Generate MSU-1 .msu video data for Cliff Hanger Arcade')
    parser.add_argument('--workers', type=int, default=8,
                        help='Parallel workers for tile conversion (default: 8)')
    parser.add_argument('--chapter', type=str,
                        help='Process a single chapter by name')
    parser.add_argument('--skip-extract', action='store_true',
                        help='Skip frame extraction (use existing PNGs)')
    parser.add_argument('--skip-convert', action='store_true',
                        help='Skip tile conversion (use existing tiles)')
    parser.add_argument('--skip-package', action='store_true',
                        help='Skip .msu packaging step')
    parser.add_argument('--skip-audio', action='store_true',
                        help='Skip audio extraction')
    parser.add_argument('--clean', action='store_true',
                        help='Remove existing video frames before extraction')
    parser.add_argument('--framefile', type=str, default=None,
                        help=f'Path to cliff.txt frame index (default: {CLIFF_FRAMEFILE})')
    parser.add_argument('--video', type=str, default=None,
                        help='Path to .m2v video file (default: auto-detected from cliff.txt)')
    parser.add_argument('--audio', type=str, default=None,
                        help='Path to .ogg audio file (default: auto-detected from cliff.txt)')
    parser.add_argument('--frame-offset', type=int, default=0,
                        help='Adjust video and audio by this many laserdisc frames')
    parser.add_argument('--dither', type=str, default=DEFAULT_DITHER,
                        choices=[DITHER_NONE, DITHER_FLOYD_STEINBERG, DITHER_ORDERED],
                        help='Dithering method (default: %(default)s)')
    parser.add_argument('--palettes', type=int, default=PALETTES,
                        help='Number of sub-palettes per frame (default: %(default)s)')
    parser.add_argument('--max-tiles', type=int, default=MAX_TILES,
                        help='Maximum tiles per frame (default: %(default)s)')
    parser.add_argument('--grayscale', action='store_true',
                        help='Convert frames to grayscale before processing')
    parser.add_argument('--shared-palette', action='store_true',
                        help='Use shared palette across all frames in each chapter')
    parser.add_argument('--palette-method', type=str, default='tileaware',
                        choices=['kmeans', 'tileaware'],
                        help='Palette optimization method (default: %(default)s)')
    parser.add_argument('--scale-mode', type=str, default=SCALE_STRETCH,
                        choices=[SCALE_STRETCH, SCALE_FIT, SCALE_CROP],
                        help='Frame scaling mode (default: %(default)s)')
    parser.add_argument('--aspect-ratio', type=str, default=None,
                        help='Aspect ratio override for fit/crop modes (e.g. 16:9)')
    parser.add_argument('--scene', type=str, default=None,
                        choices=list(SCENE_PREFIXES.keys()),
                        help='Process only chapters belonging to a specific scene')
    args = parser.parse_args()
    if args.workers < 1:
        parser.error('--workers must be positive')
    if not 1 <= args.palettes <= PALETTES:
        parser.error(f'--palettes must be in 1..{PALETTES}')
    if not 1 <= args.max_tiles <= MAX_TILES:
        parser.error(f'--max-tiles must be in 1..{MAX_TILES}')

    scene_prefix = SCENE_PREFIXES.get(args.scene)

    print("=" * 60)
    print("MSU-1 Video Data Generator - Cliff Hanger Arcade")
    print("=" * 60)
    print(f"Chapters dir: {CHAPTERS_DIR}")
    print(f"Output MSU:   {OUTPUT_MSU}")
    print(f"Workers:      {args.workers}")

    print(f"ffmpeg:       {FFMPEG}")
    print(f"Dithering:    {args.dither}")
    print(f"Palette opt:  {args.palette_method}")
    print(f"Palettes:     {args.palettes}")
    print(f"Max tiles:    {args.max_tiles}")
    print(f"Scale mode:   {args.scale_mode}")
    if args.aspect_ratio:
        print(f"Aspect ratio: {args.aspect_ratio}")
    if args.grayscale:
        print(f"Grayscale:    Yes")
    if args.shared_palette:
        print(f"Shared pal:   Yes (per-chapter)")
    if args.scene:
        print(f"Scene filter: {args.scene} (prefix: {scene_prefix})")

    if args.aspect_ratio:
        try:
            width, height = map(int, args.aspect_ratio.replace('/', ':').split(':'))
            if min(width, height) <= 0:
                raise ValueError
            args.aspect_ratio = f'{width}:{height}'
        except ValueError:
            parser.error('--aspect-ratio must be two positive integers like 4:3')

    chapters = []
    for cdir in sorted(Path(CHAPTERS_DIR).iterdir()):
        if (not cdir.is_dir() or (args.chapter and cdir.name != args.chapter)
                or (scene_prefix and not cdir.name.startswith(scene_prefix))):
            continue
        xml = Path(EVENTS_DIR) / (cdir.name + '.xml')
        if xml.is_file():
            chapters.append((cdir.name, cdir, xml))
    if not chapters:
        parser.error('No matching chapters. Check data/chapters and data/events.')

    total_frames = total_audio = 0
    cached_only = args.skip_extract and args.skip_audio
    video, audio, origin = (None, None, 0) if cached_only else resolve_sources(args)
    ranges = list(chapter_ranges(chapters, origin, allow_manual=cached_only))
    timelines = {cdir: [first, last] for cdir, first, last in ranges}
    # A former video branch may now be a zero-duration jump. Suppress stale
    # tiles/PCM on those routes without deleting any user-provided files.
    for name, cdir, xml in chapters:
        if cdir not in timelines and (any(cdir.glob('*.gfx_video.tiles'))
                                      or (cdir / '.msu-source.json').exists()
                                      or (cdir / '.msu-encoder.json').exists()):
            _write_manifest(cdir / '.msu-encoder.json', {'frames': []})
    chapters = [item for item in chapters if item[1] in timelines]

    if not args.skip_extract:
        print(f'--- Phase 1: Extracting video frames from {video} (LD origin {origin}) ---')
        total_frames = extract_video(ranges, video, origin, args)
    if not args.skip_audio and audio:
        print(f'--- Phase 1b: Extracting audio from {audio} ---')
        total_audio = extract_audio(ranges, audio, origin, args)

    print('--- Phase 1c: Copying PCM files to numbered output ---')
    print(f'Copied {copy_tracks(chapters)} PCM tracks')

    # Phase 2: Convert frames to SNES tiles
    total_converted = 0
    if not args.skip_convert:
        print(f"--- Phase 2: Converting frames to SNES tiles ({args.dither} dither, {args.workers} workers) ---")
        convert_start = time.time()

        for i, (name, cdir, xml) in enumerate(chapters):
            pngs = sorted(Path(cdir).glob("*.gfx_video.png"))
            source = cdir / '.msu-source.json'
            if source.exists() and args.skip_extract:
                cached = _read_manifest(source) or {}
                if cached.get('frames') != _png_signature(pngs) or cached.get('ld') != timelines[cdir]:
                    raise ValueError(f'{name}: incomplete or changed video cache. Re-extract this chapter.')
            if not pngs:
                continue

            stamp = Path(cdir) / ".msu-encoder.json"
            signature = _conversion_signature(pngs, args)
            if not args.clean and _cache_matches(stamp, signature, pngs):
                print(f"[{i+1:3d}/{len(chapters)}] {name}: {len(pngs)} tiles (cached)")
                total_converted += len(pngs)
                continue

            # An interrupted rebuild must not leave an old, valid-looking stamp.
            _write_manifest(stamp, {"incomplete": True})

            n = convert_chapter_frames(cdir, max_workers=args.workers,
                                       num_palettes=args.palettes,
                                       dither_method=args.dither,
                                       max_tiles=args.max_tiles,
                                       grayscale=args.grayscale,
                                       shared_palette_enabled=args.shared_palette,
                                       palette_method=args.palette_method)
            if n != len(pngs):
                sys.exit(f"ERROR: {name} converted {n}/{len(pngs)} frames. Packaging stopped.")
            _write_manifest(stamp, signature)
            total_converted += n
            print(f"[{i+1:3d}/{len(chapters)}] {name}: {n}/{len(pngs)} converted")

        convert_elapsed = time.time() - convert_start
        print(f"\nConversion done: {total_converted} tiles in {convert_elapsed:.1f}s\n")
    else:
        for name, cdir, xml in chapters:
            total_converted += len(glob.glob(os.path.join(cdir, "*.gfx_video.tiles")))
        print(f"Skipping conversion. {total_converted} existing tile files found.\n")

    # Phase 3: Package .msu file
    if not args.skip_package:
        print("--- Phase 3: Packaging .msu file ---")

        # Ensure build directory exists
        os.makedirs(os.path.dirname(OUTPUT_MSU), exist_ok=True)

        cmd = [
            sys.executable, MSU_WRITER,
            '-title', MSU_TITLE,
            '-infilebase', CHAPTERS_DIR,
            '-outfile', OUTPUT_MSU,
            '-bpp', str(BPP),
            '-fps', str(FPS),
            '-copyaudio', '0',
        ]
        print(f"Running: {' '.join(cmd)}")
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if result.returncode == 0:
            msu_size = os.path.getsize(OUTPUT_MSU) if os.path.exists(OUTPUT_MSU) else 0
            print(f"Success! MSU file: {OUTPUT_MSU} ({msu_size / 1024 / 1024:.1f} MB)")
            if result.stdout.strip():
                print(result.stdout.strip())

            # Copy to distribution folder
            final_path = os.path.normpath(FINAL_MSU_PATH)
            os.makedirs(os.path.dirname(final_path), exist_ok=True)
            shutil.copy2(OUTPUT_MSU, final_path)
            print(f"Copied to: {final_path}")
            if not args.skip_audio and (PROJECT_ROOT / 'data/sounds/loud_thunder.wav').is_file():
                from convert_roar_pcm import generate_thunder
                generate_thunder()
        else:
            sys.exit(f"ERROR packaging .msu: {result.stderr}")
    else:
        print("Skipping .msu packaging.\n")

    print("\n" + "=" * 60)
    print("Done!")
    print(f"  Frames extracted: {total_frames}")
    print(f"  Audio extracted:  {total_audio}")
    print(f"  Tiles converted:  {total_converted}")
    if os.path.exists(OUTPUT_MSU):
        print(f"  MSU file size:    {os.path.getsize(OUTPUT_MSU) / 1024 / 1024:.1f} MB")
    print("=" * 60)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
        sys.exit(f'ERROR: {error}')
