#!/usr/bin/env python3

__author__ = "Matthias Nagler <matt@dforce.de>"
__url__ = ("dforce3000", "dforce3000.de")
__version__ = "0.1"

"""
Package multiple animation chapters and their audio into a single MSU-1 data file.
"""

import json
import logging
import os
import sys
import shutil
from pathlib import Path

from userOptions import Options

logging.basicConfig(level=logging.INFO, format='%(message)s')

HEADER_SIZE = 0x20
CHAPTER_SIZE = 0x4
POINTER_SIZE = 0x4
FRAME_SIZE = 0x6
MAX_CHAPTERS = 0x7ff

TILES = 0
TILEMAP = 1
PALETTE = 2


def main():
    options = Options(
        sys.argv,
        {
            'bpp': {'value': 4, 'type': 'int', 'max': 8, 'min': 1},
            'infilebase': {'value': '', 'type': 'str'},
            'outfile': {'value': '', 'type': 'str'},
            'title': {'value': '', 'type': 'str'},
            'copyaudio': {'value': 1, 'type': 'int', 'max': 1, 'min': 0},
            'fps': {'value': 24, 'type': 'int', 'max': 60, 'min': 1},
        },
    )

    if not os.path.exists(options.get('infilebase')):
        logging.error('Chapter base-folder "%s" is nonexistant.' % options.get('infilebase'))
        sys.exit(1)

    # Retain script-only IDs at the end of the table as well as gaps in it.
    # This matters when the last entry is the Rooftops start-alive route.
    base = Path(options.get('infilebase'))
    all_chapters = sorted((Chapter(path.name, options) for path in base.iterdir()
                           if path.is_dir()), key=lambda chapter: chapter.id)
    chapters = [chapter for chapter in all_chapters if chapter.frames]
    if not chapters:
        sys.exit(f'No video frames found in {base}.')
    ids = [chapter.id for chapter in all_chapters]
    if min(ids) < 0 or len(ids) != len(set(ids)):
        sys.exit('Chapter IDs must be distinct non-negative integers.')
    maxChapterId = max(ids)
    if maxChapterId + 1 > MAX_CHAPTERS:
        logging.error('Too many chapters, maximum of %s are allowed, %s are present (max id %s).' % (MAX_CHAPTERS, len(chapters), maxChapterId))
        sys.exit(1)

    outFile = getOutFile(options.get('outfile'))
    outFile.write(b"S-MSU1")
    outFile.write(("%-21.21s" % options.get('title').upper()).encode('ascii'))
    if options.get('bpp') == 2:
        colorDepth = 4
    elif options.get('bpp') == 4:
        colorDepth = 5
    elif options.get('bpp') == 8:
        colorDepth = 6
    else:
        logging.error('Invalid color depth %s.' % options.get('bpp'))
        sys.exit(1)

    outFile.write(bytes((colorDepth,)))
    outFile.write(bytes((options.get('fps'),)))

    # chapter count as 2 bytes (little-endian), for >255 chapter support
    totalChapters = maxChapterId + 1
    outFile.write(bytes((totalChapters & 0xff,)))
    outFile.write(bytes(((totalChapters >> 8) & 0xff,)))

    for _ in range(HEADER_SIZE - outFile.tell()):
        outFile.write(b"\x00")

    # Build dense chapter map (indexed by chapter ID, entries for all IDs 0..max)
    chapterById = {ch.id: ch for ch in chapters}

    # Dense pointer table: one entry for every ID from 0 to max
    scenePointerOffset = HEADER_SIZE
    sceneOffset = scenePointerOffset + (totalChapters * POINTER_SIZE)

    # Add a dummy chapter entry for empty/missing IDs (0 frames)
    # Dummy chapter: ID(1) + frameCount(3) = 4 bytes, no frame pointers
    dummyChapterOffset = sceneOffset
    dummyChapterSize = CHAPTER_SIZE  # just the header, 0 frames

    # Compute scene data offsets (after dummy chapter)
    realSceneOffset = dummyChapterOffset + dummyChapterSize
    frameOffset = realSceneOffset
    for chapter in chapters:
        frameOffset += CHAPTER_SIZE + (len(chapter.frames) * POINTER_SIZE)

    # Write dense pointer table
    outFile.seek(scenePointerOffset)
    pointer = realSceneOffset
    for chId in range(totalChapters):
        if chId in chapterById:
            writePointer(outFile, pointer)
            ch = chapterById[chId]
            pointer += CHAPTER_SIZE + (len(ch.frames) * POINTER_SIZE)
        else:
            # Point to dummy chapter entry
            writePointer(outFile, dummyChapterOffset)

    # Write dummy chapter entry (0 frames)
    outFile.seek(dummyChapterOffset)
    outFile.write(bytes((0xff,)))  # dummy ID
    outFile.write(bytes((0,)))     # frameCount low = 0
    outFile.write(bytes((0,)))     # frameCount mid = 0
    outFile.write(bytes((0,)))     # frameCount high = 0

    # Write real chapter data
    outFile.seek(realSceneOffset)
    pointer = frameOffset
    for chapter in chapters:
        logging.debug('Now writing scene %02d (%s) at offset 0x%08x.' % (chapter.id, chapter.name, outFile.tell()))
        outFile.write(bytes((chapter.id & 0xff,)))
        outFile.write(bytes((len(chapter.frames) & 0xff,)))
        outFile.write(bytes(((len(chapter.frames) & 0xff00) >> 8,)))
        outFile.write(bytes(((len(chapter.frames) & 0xff0000) >> 16,)))
        for frame in chapter.frames:
            writePointer(outFile, pointer)
            pointer += FRAME_SIZE + frame.length

        if options.get('copyaudio') and chapter.audio.is_file():
            target = "%s-%d.pcm" % (os.path.splitext(options.get('outfile'))[0], chapter.id)
            shutil.copy2(chapter.audio, target)

    outFile.seek(frameOffset)
    for chapter in chapters:
        frameId = 0
        for frame in chapter.frames:
            logging.debug(
                'Now writing frame %s of scene %02d (%s) at offset 0x%08x.'
                % (frame.name, chapter.id, chapter.name, outFile.tell())
            )
            lengthHeader = ((frame.map_size // 2) & 0x7ff) | (((frame.tile_size >> colorDepth) & 0x7ff) << 11) | (
                ((frame.palette_size // 2) & 0xff) << 22
            )
            outFile.write(bytes((frameId & 0xff,)))
            outFile.write(bytes(((frameId & 0xff00) >> 8,)))
            outFile.write(bytes((lengthHeader & 0xff,)))
            outFile.write(bytes(((lengthHeader & 0xff00) >> 8,)))
            outFile.write(bytes(((lengthHeader & 0xff0000) >> 16,)))
            outFile.write(bytes(((lengthHeader & 0xff000000) >> 24,)))
            frame.write(outFile)
            frameId += 1

    outFile.close()
    logging.info(
        'Successfully wrote msu1 data file %s, processed %s chapters containing %s frames.'
        % (options.get('outfile'), len(chapters), len([frame for chapter in chapters for frame in chapter.frames]))
    )


def writePointer(fileHandle, pointer):
    fileHandle.write(bytes((pointer & 0xff,)))
    fileHandle.write(bytes(((pointer & 0xff00) >> 8,)))
    fileHandle.write(bytes(((pointer & 0xff0000) >> 16,)))
    fileHandle.write(bytes(((pointer & 0xff000000) >> 24,)))


class Chapter:
    def __init__(self, chapterDir, options):
        self.name = chapterDir
        self.path = '%s/%s/' % (options.get('infilebase'), chapterDir)

        if not os.path.exists(self.path):
            logging.error('Chapter folder "%s" is nonexistant.' % self.path)
            sys.exit(1)

        idFiles = [idFile for root, dirs, files in os.walk(self.path) for idFile in sorted(files) if idFile.find("chapter.id") >= 0]
        if len(idFiles) != 1:
            logging.error('Chapter folder %s must contain exactly one id file, but actually contains %s.' % (chapterDir, len(idFiles)))
            sys.exit(1)

        idFile = idFiles.pop()
        id_suffix = idFile.split('chapter.id')[-1].lstrip('.')
        try:
            self.id = int(id_suffix)
        except ValueError:
            logging.error('Invalid chapter id in id-file %s.' % idFile)
            sys.exit(1)

        # Ignore orphaned files after a shorter extraction. A legacy tiles-only
        # chapter can still be packaged if it meets the current hardware limits.
        folder = Path(self.path)
        manifest = folder / '.msu-encoder.json'
        if manifest.is_file():
            data = json.loads(manifest.read_text())
            if 'frames' not in data:
                sys.exit(f'{self.name}: interrupted conversion. Reconvert this chapter.')
            frame_names = [entry[0] for entry in data['frames']]
        elif (folder / '.msu-source.json').exists():
            sys.exit(f'{self.name}: frames have been re-extracted. Reconvert this chapter.')
        else:
            frame_names = sorted(p.name for p in folder.glob('*.gfx_video.tiles'))
        self.frames = [Frame(folder / os.path.splitext(name)[0], options)
                       for name in frame_names]
        if self.frames:
            self.frames.extend([self.frames[-1]] * 2)
        self.audio = folder / 'sfx_video.pcm'


class Frame:
    """Keep only sizes for the index pass, then stream the payloads in order."""
    def __init__(self, base, options):
        self.name = str(base)
        self.map_size, self.tile_size, self.palette_size = (
            os.path.getsize(self.name + ext) for ext in ('.tilemap', '.tiles', '.palette'))
        if options.get('bpp') == 4:
            if (not 0 < self.tile_size <= 512 * 32 or self.tile_size % 32
                    or not 0 < self.palette_size <= 8 * 32 or self.palette_size % 32
                    or self.map_size != 32 * 20 * 2):
                sys.exit(f'Invalid 4bpp MSU frame sizes for {self.name}. Reconvert this chapter.')
        self.length = self.tile_size + self.map_size + self.palette_size

    def write(self, output):
        for ext, size in (('.tilemap', self.map_size), ('.tiles', self.tile_size),
                          ('.palette', self.palette_size)):
            data = Path(self.name + ext).read_bytes()
            if len(data) != size:
                sys.exit(f'{self.name}{ext} changed while packaging.')
            output.write(data)


def getOutFile(fileName):
    try:
        outFile = open(fileName, 'wb')
    except IOError:
        logging.error('unable to access required output-file %s' % fileName)
        sys.exit(1)
    return outFile


if __name__ == "__main__":
    main()
