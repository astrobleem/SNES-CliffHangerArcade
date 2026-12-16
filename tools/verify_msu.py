#!/usr/bin/env python3
"""Check Cliff Hanger Arcade MSU data, including sparse chapters and DMA bounds."""

import argparse
import json
from pathlib import Path
import struct
import sys
import xml.etree.ElementTree as ET

from paths import BUILD_DIR, DISTRIBUTION, PROJECT_ROOT

ROM_NAME = 'CliffHangerArcade'
HEADER = struct.Struct('<6s21sBBHB')
FRAME = struct.Struct('<HI')


def chapter_ids():
    result = {}
    for folder in (PROJECT_ROOT / 'data/chapters').iterdir():
        if not folder.is_dir():
            continue
        ids = list(folder.glob('chapter.id*'))
        if len(ids) != 1:
            raise ValueError(f'{folder.name}: expected one chapter.id file')
        chapter_id = int(ids[0].name[len('chapter.id'):].lstrip('.'))
        if chapter_id < 0 or chapter_id in result:
            raise ValueError(f'{folder.name}: invalid or duplicate ID {chapter_id}')
        result[chapter_id] = folder
    if not result:
        raise ValueError('No chapter IDs found')
    return result


def xml_range(name):
    root = ET.parse(PROJECT_ROOT / 'data/events' / (name + '.xml')).getroot()
    first = root.find('timeline/timestart')
    last = root.find('timeline/timeend')
    if first is None or last is None:
        raise ValueError(f'{name}: missing timeline')
    if first.attrib == last.attrib:
        return 0, 0
    if 'frame' not in first.attrib or 'frame' not in last.attrib:
        raise ValueError(f'{name}: missing laserdisc frames')
    return int(first.attrib['frame']), int(last.attrib['frame'])


def verify_audio(path, first, last):
    with path.open('rb') as audio:
        if audio.read(8) != b'MSU1' + bytes(4):
            raise ValueError(f'{path.name}: invalid PCM header')
    # The integer sample at the start may shift the length by one sample.
    frames = (last - first) * 44100 * 1001 // 30000
    if path.stat().st_size - 8 not in (4 * frames, 4 * (frames + 1)):
        raise ValueError(f'{path.name}: PCM length disagrees with XML')


def verify_chapter(folder, chapter_id, count, path, require_complete, require_audio):
    if folder is None:
        if count:
            raise ValueError(f'Unexpected video for missing chapter ID {chapter_id}')
        return
    stamp = folder / '.msu-encoder.json'
    if stamp.exists():
        manifest = json.loads(stamp.read_text())
        if 'frames' not in manifest:
            raise ValueError(f'{folder.name}: incomplete conversion')
        frames = len(manifest['frames'])
        if count != (frames + 2 if frames else 0):
            raise ValueError(f'{folder.name}: frame count disagrees with encoder manifest')
    if require_complete or (require_audio and count):
        first, last = xml_range(folder.name)
        frames = last * 4 // 5 - first * 4 // 5
        expected = frames + 2 if frames else 0
        if first > last or count != expected:
            raise ValueError(f'{folder.name}: expected {expected} frames from XML, found {count}')
        if require_audio and count:
            verify_audio(path.with_name(f'{path.stem}-{chapter_id}.pcm'), first, last)


def verify_frames(stream, chapter_id, offsets):
    last = None
    for frame_id, offset in enumerate(offsets):
        label = f'Chapter {chapter_id}, frame {frame_id}'
        if stream.tell() != offset:
            raise ValueError(f'{label}: invalid frame pointer {offset}')
        number, lengths = FRAME.unpack(stream.read(FRAME.size))
        words = lengths & 0x7ff
        tiles = (lengths >> 11) & 0x7ff
        colors = lengths >> 22
        if (number != frame_id or words != 640 or not 1 <= tiles <= 512 or
                not 16 <= colors <= 128 or colors % 16):
            raise ValueError(f'{label}: invalid ID or frame sizes ({number}, {words}, {tiles}, {colors})')
        size = words * 2 + tiles * 32 + colors * 2
        payload = stream.read(size)
        if len(payload) != size:
            raise ValueError(f'{label}: truncated frame data')
        if frame_id >= len(offsets) - 2 and payload != last:
            raise ValueError(f'{label}: missing final frame copy')
        last = payload
        for entry, in struct.iter_unpack('<H', payload[:words * 2]):
            if (entry & 0x3ff) >= tiles or ((entry >> 10) & 7) >= colors // 16:
                raise ValueError(f'{label}: tilemap refers to a missing tile or palette')


def verify(path, require_complete=False, require_audio=False):
    folders = chapter_ids()
    with path.open('rb') as stream:
        magic, title, depth, fps, slots, padding = HEADER.unpack(stream.read(HEADER.size))
        if (magic != b'S-MSU1' or title != b'CLIFF HANGER ARCADE  ' or
                depth != 5 or fps != 24 or padding != 0):
            raise ValueError('Expected Cliff Hanger Arcade 4bpp, 24 fps MSU header')
        if slots != max(folders) + 1:
            raise ValueError(f'Expected {max(folders) + 1} chapter slots, found {slots}')
        pointers = struct.unpack(f'<{slots}I', stream.read(4 * slots))
        dummy = stream.tell()
        if stream.read(4) != b'\xff\0\0\0':
            raise ValueError('Missing empty chapter header')
        chapters = {}
        for chapter_id, pointer in enumerate(pointers):
            count = 0
            if pointer != dummy:
                if stream.tell() != pointer:
                    raise ValueError(f'Chapter {chapter_id}: invalid chapter pointer {pointer}')
                header, = struct.unpack('<I', stream.read(4))
                count = header >> 8
                if (header & 255) != (chapter_id & 255) or not 3 <= count <= 65536:
                    raise ValueError(f'Chapter {chapter_id}: invalid ID or frame count')
                chapters[chapter_id] = struct.unpack(f'<{count}I', stream.read(4 * count))
            verify_chapter(folders.get(chapter_id), chapter_id, count, path,
                           require_complete, require_audio)
        for chapter_id, offsets in chapters.items():
            verify_frames(stream, chapter_id, offsets)
        if not chapters or stream.read(1):
            raise ValueError('Empty video or unreferenced trailing data')
        print(f'{path.name} OK: {slots} slots, {len(chapters)} video chapters, '
              f'{sum(map(len, chapters.values()))} frames including end padding')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('msu', type=Path, nargs='?', help='Path to the .msu file')
    parser.add_argument('--require-complete', action='store_true',
                        help='Require video matching every chapter XML timeline')
    parser.add_argument('--require-audio', action='store_true',
                        help='Check MSU1 PCM headers and sample counts for every video chapter')
    args = parser.parse_args()
    path = BUILD_DIR / f'{ROM_NAME}.msu'
    if not path.is_file():
        path = DISTRIBUTION / path.name
    try:
        verify(args.msu or path, args.require_complete, args.require_audio)
    except (OSError, ValueError, struct.error, ET.ParseError) as error:
        sys.exit(f'ERROR: {error}')


if __name__ == '__main__':
    main()
