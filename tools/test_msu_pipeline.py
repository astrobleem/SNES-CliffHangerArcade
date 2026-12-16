"""Exercise the video CLI and MSU-1 writer without game media or a ROM."""

import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parent))
from converter.preview import reconstruct_image


class VideoPipelineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # paths.py resolves all input and output paths relative to tools/.
        (self.root / "tools").mkdir()
        for script in TOOLS.glob("*.py"):
            shutil.copy2(script, self.root / "tools")
        self.chapter = self.root / "data/chapters/test"
        self.chapter.mkdir(parents=True)
        (self.chapter / "chapter.id.0").touch()
        (self.root / "data/events").mkdir()
        (self.root / "data/events/test.xml").write_text("<chapter/>")

    def run_tool(self, *options, fail=False, tool="generate_msu_data_cliff.py"):
        result = subprocess.run(
            [sys.executable, "tools/" + tool, *options],
            cwd=self.root, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode != 0, fail, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def generate(self, *options):
        self.run_tool("--skip-extract", "--skip-audio", "--workers", "1", *options)
        return (self.root / "distribution/CliffHangerArcade.msu").read_bytes()

    def decode_first_frame(self, data):
        self.assertEqual(data[:27], b"S-MSU1CLIFF HANGER ARCADE  ")
        self.assertEqual(struct.unpack_from("<BBH", data, 27), (5, 24, 1))
        chapter, = struct.unpack_from("<I", data, 32)
        # One frame plus the two copies appended by the chapter writer.
        self.assertEqual(data[chapter:chapter + 4], b"\x00\x03\x00\x00")
        first, second, third = struct.unpack_from("<III", data, chapter + 4)
        frame_id, sizes = struct.unpack_from("<HI", data, first)
        self.assertEqual(frame_id, 0)
        map_words = sizes & 0x7ff
        tiles = (sizes >> 11) & 0x7ff
        colors = (sizes >> 22) & 0xff
        self.assertEqual(map_words, 32 * 20)
        self.assertTrue(1 <= tiles <= 512)
        self.assertTrue(16 <= colors <= 128 and colors % 16 == 0)
        start = first + 6
        tile_start = start + 2 * map_words
        palette_start = tile_start + 32 * tiles
        self.assertEqual(palette_start + 2 * colors, second)
        self.assertEqual(second - first, third - second)
        self.assertEqual(third + (second - first), len(data))
        tilemap = data[start:tile_start]
        entries = np.frombuffer(tilemap, dtype="<u2")
        self.assertLess(int((entries & 0x3ff).max()), tiles)
        self.assertLess(int(((entries >> 10) & 7).max()), colors // 16)
        return reconstruct_image(data[tile_start:palette_start], tilemap,
                                 data[palette_start:second])

    def test_round_trip_and_quality_cache(self):
        # 640 distinct tiles, even with mirrors. Each 10-bit pattern has a
        # one-pixel neighbor so the 512-tile limit should cost very little.
        tiles = np.zeros((640, 8, 8), dtype=np.uint8)
        tiles[:, 0, 0] = 2
        tiles[:, 4:] = 3
        bits = (np.arange(640)[:, None] >> np.arange(10)) & 1
        tiles[:, 1:3, 1:6] = bits.reshape(640, 2, 5)
        indices = tiles.reshape(20, 32, 8, 8).transpose(0, 2, 1, 3).reshape(160, 256)
        colors = np.array([[255, 0, 0], [0, 255, 0], [255, 255, 0], [0, 0, 255]],
                          dtype=np.uint8)
        source = Image.fromarray(colors[indices])
        source.save(self.chapter / "00001.gfx_video.png")

        # A leftover frame from a longer extraction must not enter the MSU.
        (self.chapter / "00002.gfx_video.tiles").write_bytes(bytes(32))
        initial = self.generate()
        decoded = self.decode_first_frame(initial)
        self.assertLess(np.abs(decoded - np.asarray(source)).mean(), 3)

        tile_file = self.chapter / "00001.gfx_video.tiles"
        first_write = tile_file.stat().st_mtime_ns
        self.assertEqual(self.generate(), initial)
        self.assertEqual(tile_file.stat().st_mtime_ns, first_write)

        # A matching tile count alone doesn't prove a cached frame is usable.
        tile_file.with_suffix(".palette").unlink()
        self.assertEqual(self.generate(), initial)

        tile_file.write_bytes(b"truncated")
        self.assertEqual(self.generate(), initial)

        gray = self.decode_first_frame(self.generate("--grayscale"))
        self.assertLess(np.abs(gray - np.asarray(source.convert("L"))[:, :, None]).mean(), 5)
        np.testing.assert_array_equal(gray[:, :, 0], gray[:, :, 1])
        np.testing.assert_array_equal(gray[:, :, 0], gray[:, :, 2])


    def test_reject_legacy_height(self):
        Image.new('RGB', (256, 192)).save(self.chapter / 'old.gfx_video.png')
        result = self.run_tool('--skip-extract', '--skip-audio', fail=True)
        self.assertIn('256x160', result)
        self.assertFalse((self.root / 'build/CliffHangerArcade.msu').exists())

    def timeline(self, name, first, last):
        (self.root / f'data/events/{name}.xml').write_text(
            f'<chapter name="{name}"><timeline><timestart frame="{first}"/>'
            f'<timeend frame="{last}"/></timeline></chapter>')

    @unittest.skipUnless(shutil.which('ffmpeg'), 'Requires FFmpeg')
    def test_single_source_framefile_audio_and_sparse_chapters(self):
        source = self.root / 'source files'
        source.mkdir()
        video = source / 'test video.m2v'
        audio = source / 'test video.ogg'
        ffmpeg = ['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'lavfi', '-i']
        # A color change and the beginning of an audible tone at 0.5 seconds.
        subprocess.run(ffmpeg + [
            'color=red:size=320x240:r=30000/1001:d=1.5,'
            'drawbox=t=fill:color=blue:enable=gte(t\\,0.5)',
            '-c:v', 'mpeg2video', '-q:v', '2', '-f', 'mpeg2video', str(video)
        ], check=True)
        subprocess.run(ffmpeg + [
            'aevalsrc=if(gt(t\\,0.5)\\,0.2*sin(2*PI*880*t)\\,0):s=44100:d=1.5',
            '-c:a', 'libvorbis', str(audio)
        ], check=True)

        (self.root / 'cliff.txt').write_text('source files\n1800 test video.m2v\n')
        self.timeline('test', 1810, 1825)
        for name, chapter_id, first, last in (
                ('roof_move36', 263, 1820, 1835),
                ('roof_start_alive', 264, 0, 0)):
            other = self.chapter.parent / name
            other.mkdir()
            (other / f'chapter.id.{chapter_id}').touch()
            self.timeline(name, first, last)
        # A former clip has become a script-only route. Old generated tiles
        # must never be attached to the now empty high-numbered slot.
        (other / 'leftover.gfx_video.tiles').write_bytes(bytes(32))
        stale = self.chapter / 'old.gfx_video.png'
        Image.new('RGB', (256, 192)).save(stale)
        args = ('--framefile', 'cliff.txt', '--workers', '2')
        self.run_tool(*args)
        self.assertFalse(stale.exists())

        def pixels(folder, frame):
            with Image.open(folder / f'video_{frame:06d}.gfx_video.png') as image:
                self.assertEqual(image.size, (256, 160))
                return image.getpixel((128, 80))

        other = self.chapter.parent / 'roof_move36'
        self.assertGreater(pixels(self.chapter, 1)[0], 240)
        self.assertGreater(pixels(self.chapter, 12)[2], 240)
        self.assertEqual(pixels(self.chapter, 9), pixels(other, 1))
        self.assertEqual(len(list(other.glob('*.gfx_video.png'))), 12)
        out = self.root / 'distribution'
        pcm = out / 'CliffHangerArcade-263.pcm'
        track = pcm.read_bytes()
        self.assertEqual(track[:8], b'MSU1' + bytes(4))
        samples = (35 * 1001 * 44100 // 30000) - (20 * 1001 * 44100 // 30000)
        self.assertEqual(len(track), 8 + 4 * samples)
        self.assertGreater(np.abs(np.frombuffer(track[8:408], dtype='<i2')).max(), 1000)
        quiet = (out / 'CliffHangerArcade-0.pcm').read_bytes()
        self.assertLess(np.abs(np.frombuffer(quiet[8:408], dtype='<i2')).max(), 50)
        self.assertFalse((out / 'CliffHangerArcade-264.pcm').exists())
        data = (out / 'CliffHangerArcade.msu').read_bytes()
        self.assertEqual(struct.unpack_from('<H', data, 29), (265,))
        pointer, dummy = struct.unpack_from('<II', data, 32 + 4 * 263)
        self.assertEqual(data[pointer:pointer + 4], bytes((7, 14, 0, 0)))
        self.assertEqual(data[dummy:dummy + 4], b'\xff\0\0\0')
        self.run_tool('--require-complete', '--require-audio', tool='verify_msu.py')

        pcm.unlink()
        cached = self.run_tool(*args, '--skip-extract', '--skip-audio')
        self.assertIn('12 tiles (cached)', cached)
        self.assertEqual(pcm.read_bytes(), track)
        result = self.run_tool(*args)
        self.assertIn('12 frames (cached)', result)
        self.assertIn('audio (cached)', result)

        # Move only the selected chapter earlier and verify audio follows.
        self.run_tool(*args, '--chapter', 'roof_move36', '--frame-offset', '-12')
        self.assertGreater(pixels(other, 1)[0], 240)
        self.assertLess(np.abs(np.frombuffer(pcm.read_bytes()[8:408], dtype='<i2')).max(), 50)
        (self.root / 'build/CliffHangerArcade.msu').write_bytes(data[:-1])
        self.run_tool(tool='verify_msu.py', fail=True)

        # A truncated source must not replace the previously playable file.
        previous = (out / 'CliffHangerArcade.msu').read_bytes()
        self.timeline('test', 1810, 1870)
        result = self.run_tool(*args, fail=True)
        self.assertIn('Video ended', result)
        self.run_tool('--skip-extract', '--skip-audio', fail=True)
        self.assertEqual((out / 'CliffHangerArcade.msu').read_bytes(), previous)

    @unittest.skipUnless(shutil.which('ffmpeg'), 'Requires FFmpeg')
    def test_staged_video_only_build(self):
        self.timeline('test', 0, 5)
        video = self.root / 'video.m2v'
        subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'lavfi',
                        '-i', 'color=lime:size=320x240:r=30000/1001:d=0.5',
                        '-c:v', 'mpeg2video', '-f', 'mpeg2video', str(video)], check=True)
        output = self.root / 'distribution/CliffHangerArcade.msu'
        self.run_tool('--video', str(video), '--skip-convert', '--skip-package',
                      '--scale-mode', 'fit', '--aspect-ratio', '4:3')
        self.assertFalse(output.exists())
        self.assertFalse(list(self.chapter.glob('*.tiles')))
        self.assertFalse(list(self.chapter.glob('*.pcm')))
        with Image.open(self.chapter / 'video_000001.gfx_video.png') as image:
            self.assertLess(max(image.getpixel((0, 80))), 10)
            self.assertGreater(image.getpixel((128, 80))[1], 240)
        video.unlink()
        self.run_tool('--skip-extract', '--skip-audio', '--skip-package')
        self.assertFalse(output.exists())
        self.assertEqual(len(list(self.chapter.glob('*.tiles'))), 4)
        self.run_tool('--skip-extract', '--skip-audio', '--skip-convert')
        self.assertTrue(output.exists())
        self.run_tool('--require-complete', tool='verify_msu.py')
        self.run_tool('--require-audio', tool='verify_msu.py', fail=True)


if __name__ == "__main__":
    unittest.main()
