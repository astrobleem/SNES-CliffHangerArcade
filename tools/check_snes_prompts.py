#!/usr/bin/env python3
"""Exercise the built ROM in Snes9x using generated video and silent PCM.

    python tools/check_snes_prompts.py /path/to/snes9x_libretro.so [--root BUILD_ROOT]

By default, play through Arcade mode. Add --scene N to launch just that scene
using Scene Select. Scene 1 also tests deaths, retries and both Continue paths.

Requires NumPy. All actions use the controller. No laserdisc rip,
pre-encoded video, or edits to the ROM, save file or emulated RAM are needed.
"""
import argparse
import ctypes as c
import os
from pathlib import Path
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET

import numpy as np

import move_hud as art

from generate_playthrough_tests import GAME, SCENES, load_chapters, menu_keys, playback, symbols

# libretro joypad IDs.
PROMPTS = {
    'JOY_DIR_LEFT': 6, 'JOY_DIR_RIGHT': 7, 'JOY_DIR_UP': 4,
    'JOY_DIR_DOWN': 5, 'JOY_BUTTON_A': 8, 'JOY_BUTTON_B': 0,
}


def rgb565(ink):
    # Ignore Snes9x's additional low green bit, absent on the SNES.
    colors = np.frombuffer(art.palettes(), '<u2').reshape(-1, 16)[ink]
    return ((colors & 31) << 11) | ((colors & 992) << 1) | (colors >> 10)


def cue_pixels(image):
    # Each centered cue occupies at most 40x24. Keep the blank margins so
    # an extra or half-erased sprite also fails the comparison.
    pixels = np.zeros((24, 40), dtype='uint16')
    left = (40 - len(image[0])) // 2
    pixels[:, left:40-left] = rgb565(art.GOLD)[image]
    return pixels


CUES = {key: cue_pixels(art.arrow(turn)) for turn, key in enumerate(
    ('JOY_DIR_UP', 'JOY_DIR_RIGHT', 'JOY_DIR_DOWN', 'JOY_DIR_LEFT'))}
CUES['JOY_BUTTON_A'] = cue_pixels(art.fist())
CUES['JOY_BUTTON_B'] = cue_pixels(art.boot())


def meter(frame):
    # Sample ink 2 from each mirrored tick in depletion order. Active ticks
    # change from blue to red at four remaining. Spent ticks must stay dim.
    row = frame[12] & 0xffdf
    ticks = np.column_stack((row[100:68:-4], row[155:187:4])).ravel()
    dim = rgb565(art.DIM)[2]
    left = np.count_nonzero(ticks != dim)
    active = rgb565(art.SKY if left >= 5 else art.RUBY)[2]
    if not (np.all(ticks[:left] == active) and np.all(ticks[left:] == dim)):
        raise RuntimeError(f'Incorrect meter shape or colors: {ticks}')
    return left


def check_countdown(levels):
    if (not levels or levels[0] < 10 or levels[-1] > 4 or len(set(levels)) < 6
            or any(a < b for a, b in zip(levels, levels[1:]))):
        raise RuntimeError(f'Expected a shrinking meter down to red, got {levels}')


def banner_visible(frame, text):
    # Match the centered letters even when dimmed. Keep the space above and
    # below them clear of stale meter pixels or a second pause title.
    left = 128 - 4 * len(text)
    letters = np.hstack([art.letter(art.FONT[ch]) for ch in text])
    return (not frame[:11, 68:188].any() and not frame[19:26, 68:188].any()
            and np.array_equal(frame[11:19, left:256-left] != 0, letters != 0))


def check_number(frame, x, y, text):
    tiles = np.hstack([art.letter(art.FONT[ch]) for ch in text])
    expected = rgb565(art.IVORY)[tiles]
    actual = frame[y:y+8, x:x+8*len(text)] & 0xffdf
    if not np.array_equal(actual, expected):
        raise RuntimeError(f'Expected visible HUD digits {text} at {x}, {y}')


def check_header(frame, room, score, lives):
    check_number(frame, 50, 6, f'{room:02d}')
    check_number(frame, 190, 18, f'{score * 1000:07d}')
    # Each full or depleted heart uses ink 2 on its second row.
    hearts = frame[19, 14:68:9] & 0xffdf
    expected = [rgb565(art.RUBY if i < lives else art.DIM)[2] for i in range(6)]
    if not np.array_equal(hearts, expected):
        raise RuntimeError(f'Expected {lives} live hearts, got {hearts}')


def make_media(folder, root, chapters, title):
    """Mirror the MSU writer's 29.97 → 23.976 boundaries and two-frame padding."""
    lengths = {}
    for chapter in chapters.values():
        timeline = ET.parse(root / 'data/events' / f'{chapter.name}.xml').find('timeline')
        if chapter.length:
            start, stop = [int(timeline.find(tag).attrib['frame']) * 4 // 5
                           for tag in ('timestart', 'timeend')]
            if stop - start != chapter.length:
                raise ValueError(f'{chapter.name}: event duration differs from laserdisc boundaries')
            lengths[chapter.index] = stop - start + 2
    count = len(chapters)
    with (folder / f'{GAME}.msu').open('wb') as f:
        f.write(struct.pack('<6s21sBBHx', b'S-MSU1', title, 5, 24, count))
        dummy = 32 + count * 4
        f.seek(dummy)
        f.write(struct.pack('<I', 0xff))
        table = [dummy] * count
        data = f.tell() + 4 * (len(lengths) + sum(lengths.values()))
        for i, n in lengths.items():
            table[i] = f.tell()
            f.write(struct.pack('<BHB', i & 255, n, 0))
            f.write(struct.pack(f'<{n}I', *(data + j * 17926 for j in range(n))))
            data += n * 17926
        # The 640 map entries all reference the first of 512 tile patterns.
        # Use a sparse file for the remaining blank tiles, still DMA'd by the ROM.
        for n in lengths.values():
            for j in range(n):
                f.write(struct.pack('<HI', j, 640 | (512 << 11) | (128 << 22)))
                f.seek(1280, 1)
                f.write(bytes([255, 0]) * 8)
                f.seek(16384 - 16 + 2, 1)
                f.write(struct.pack('<H', 0x2400 + (min(j, n - 3) % 8) * 32) + bytes(252))
        f.seek(32)
        f.write(struct.pack(f'<{count}I', *table))
    silent = folder / f'{GAME}-900.pcm'
    with silent.open('wb') as f:
        f.write(b'MSU1' + bytes(4))
        f.truncate(8 + 44100 * 4 * 300)
    for i in lengths:
        os.link(silent, folder / f'{GAME}-{i}.pcm')


class GameInfo(c.Structure):
    _fields_ = [('path', c.c_char_p), ('data', c.c_void_p), ('size', c.c_size_t), ('meta', c.c_char_p)]


class Runner:
    def __init__(self, core_path, root, folder, rom, chapters):
        self.sym = symbols(root)
        self.chapters = chapters
        self.names = {v.index: v.name for v in chapters.values()}
        self.key = self.frame = None
        core = self.core = c.CDLL(str(core_path))
        self.callbacks = []
        ptr, ui, size = c.c_void_p, c.c_uint, c.c_size_t

        def register(name, fn, *types):
            callback = c.CFUNCTYPE(*types)(fn)
            self.callbacks.append(callback)  # Keep native callbacks alive.
            getattr(core, 'retro_set_' + name)(callback)

        # RGB565, input descriptors, no-game support and controller metadata.
        register('environment', lambda cmd, data: cmd in (10, 11, 18, 35, 36), c.c_bool, ui, ptr)
        register('video_refresh', self.video, None, ptr, ui, ui, size)
        register('audio_sample', lambda l, r: None, None, c.c_int16, c.c_int16)
        register('audio_sample_batch', lambda p, n: n, size, ptr, size)
        register('input_poll', lambda: None, None)
        register('input_state', lambda p, d, i, b: int(p == 0 and b == self.key), c.c_int16, ui, ui, ui, ui)
        core.retro_init()
        self.buf = c.create_string_buffer(rom)
        info = GameInfo(os.fsencode(folder / f'{GAME}.sfc'), c.addressof(self.buf), len(rom), None)
        core.retro_load_game.restype = c.c_bool
        if not core.retro_load_game(c.byref(info)) or core.retro_get_region() != 0:
            raise RuntimeError('Expected a loaded NTSC ROM')
        core.retro_get_memory_data.restype = ptr
        core.retro_get_memory_size.restype = core.retro_serialize_size.restype = size
        if core.retro_get_memory_size(2) != 131072:
            raise RuntimeError('Snes9x did not expose SNES system RAM')
        self.ram = (c.c_uint8 * 131072).from_address(core.retro_get_memory_data(2))
        core.retro_serialize.restype = core.retro_unserialize.restype = c.c_bool

    def video(self, data, width, height, pitch):
        if data:
            pixels = (c.c_uint16 * (height * pitch // 2)).from_address(data)
            self.frame = np.ctypeslib.as_array(pixels).reshape(height, -1)[:, :width].copy()

    def word(self, address):
        return struct.unpack_from('<H', self.ram, address & 0x1ffff)[0]

    def run(self, key=None):
        self.key = key
        self.core.retro_run()
        error = self.word(self.sym['excErr'])
        if error not in (0, 0x5555):
            raise RuntimeError(f'ROM exception {error:#x}')

    def chapter(self):
        return self.names[self.word(self.sym['GLOBAL.currentChapter'])]

    def clock(self):
        return self.word(self.sym['GLOBAL.currentFrame'])

    def check_video(self):
        # Use an interval without a move. Each test frame has a unique
        # shade in an eight-frame loop, so we can see clipping and stale frames.
        last = None
        changes = []
        for tick in range(150):
            self.run()
            if self.clock() < 15:
                continue
            video = self.frame[26:186, :]
            color = int(video[0, 0])
            if (video.shape != (160, 256) or not np.all(video == color)
                    or self.frame[:26, 68:188].any() or self.frame[186:].any()):
                raise RuntimeError(f'Clipped or torn NTSC picture at tick {tick}')
            # RGB565 with the SNES five-bit green field shifted left one.
            if color not in range(9, 9 + 8 * 64, 64):
                raise RuntimeError(f'Unexpected video color {color:#06x}')
            if tick == 100:
                check_header(self.frame, 1, 0, 6)
            if color != last:
                if last is not None:
                    if color != 9 + (last - 9 + 64) % 512:
                        raise RuntimeError(f'Skipped video frame at tick {tick}')
                    changes.append(tick)
                last = color
        holds = np.diff(changes)
        if (len(holds) < 35 or not np.all(np.isin(holds, [2, 3]))
                or not np.all(holds[:-1] + holds[1:] == 5)):
            raise RuntimeError(f'Unexpected NTSC frame cadence: {changes}')
        print('Video: 256x160, full frame and NTSC cadence passed', file=sys.stderr)

    def launch(self, scene):
        taps = menu_keys(scene)
        for tick in range(max(taps) + 1):
            self.run(PROMPTS[taps[tick]] if tick in taps else None)
        first = playback(self.chapters, scene or 1)[0].name
        for _ in range(180):
            self.run()
            if self.chapter() == first:
                return
        raise RuntimeError(f'Failed to launch {first}')

    def objects(self, kind):
        for slot in range(self.sym['OopStack'], self.sym['OopStackEnd'], self.sym['oopStackObj.length']):
            if self.word(slot) & 0xff80 == (self.sym['OBJID.' + kind] << 8) | 0x80:
                yield self.word(slot + 8)

    def script_active(self, name):
        # Script.initAdress follows iteratorStruct and timestamp.start.
        return any(self.word(dp + 30) == self.sym[name] & 0xffff for dp in self.objects('Script'))

    def player(self):
        # playerStruct follows iteratorStruct. Scores are stored in thousands.
        dp = next(self.objects('Player'), None)
        if dp is None:
            raise RuntimeError('Player object missing')
        return self.word(dp + 28), self.ram[dp + 34]

    def visible(self, key):
        # Compare silhouettes during chapter fades. In particular, mirrored
        # arrows and the two action icons must not be interchangeable.
        return np.array_equal(self.frame[2:26, 108:148] != 0, CUES[key] != 0)

    def check_hud(self):
        # Let the first Feet window run almost to timeout. The regular route
        # below still tests a press halfway through this same decision.
        move = self.chapters['csno_move02']
        levels = []
        for _ in range(3 * move.length + 30):
            self.run()
            frame = self.clock()
            if self.chapter() != move.name:
                break
            if 12 <= frame < move.end:
                if not np.array_equal(self.frame[2:26, 108:148] & 0xffdf, CUES[move.key]):
                    raise RuntimeError(f'Wrong Feet colors or geometry at {frame}')
                video = self.frame[26:186]
                if not np.all(video == video[0, 0]):
                    raise RuntimeError(f'Prompt obscures the movie at frame {frame}')
                levels.append(meter(self.frame))
            if frame >= move.end - 2:
                break
        check_countdown(levels)
        print('HUD countdown and Feet colors passed', file=sys.stderr)

    def play(self, move, expected, button=None, failure=False):
        """Check both the on-screen cue and its actual outcome through the end of the clip."""
        if self.chapter() != move.name:
            raise RuntimeError(f'Expected {move.name}, got {self.chapter()}')
        seen = pressed = False
        score, lives = self.player()
        last = self.clock()
        for _ in range(3 * move.length + 120):
            frame = self.clock()
            if move.key and move.start <= frame < move.end and not seen and self.frame is not None:
                seen = self.visible(move.key)
            tap = move.key and not pressed and frame >= move.press_at
            if tap:
                if not seen:
                    raise RuntimeError(f'{move.name}: no {move.key} icon by frame {frame}')
                # Very short clips can still be fading in. At full brightness
                # verify actual HUD digits and hearts against the player state.
                if np.array_equal(self.frame[2:26, 108:148] & 0xffdf, CUES[move.key]):
                    room = self.ram[self.sym['GLOBAL.currentScene'] & 0x1ffff]
                    check_header(self.frame, room, score, lives)
                pressed = True
            if (pressed and button and not failure and frame >= move.press_at + 4
                    and self.visible(move.key)):
                raise RuntimeError(f'{move.name}: prompt lingered after the accepted press')
            last = max(last, frame)
            self.run(PROMPTS[button] if button and tap else None)
            if expected in ('score_entry', 'continue_screen') and self.script_active(expected):
                break
            if self.chapter() != move.name:
                for _ in range(10):
                    if self.chapters[self.chapter()].length:
                        break
                    self.run()
                if self.chapter() != expected:
                    raise RuntimeError(f'{move.name} at {last}: expected {expected}, got {self.chapter()}')
                break
        else:
            raise RuntimeError(f'{move.name}: timeout at {self.clock()} waiting for {expected}')
        if move.key and not pressed:
            raise RuntimeError(f'{move.name}: skipped prompt')
        if failure and button and last > move.press_at + 3:
            raise RuntimeError(f'{move.name}: incorrect press was ignored until {last}')
        if failure and not button and abs(last - move.end) > 1:
            raise RuntimeError(f'{move.name}: timeout at {last}, expected {move.end}')
        if not failure and last < move.length - 2:
            raise RuntimeError(f'{move.name}: early exit at {last} of {move.length}')

        if move.key and not failure:
            score += 5
        if move.target == 'scene_router' and not failure:
            score += 10
        if '_death' in move.name:
            lives -= 1
        if self.player() != (score, lives):
            raise RuntimeError(f'{move.name}: expected score/lives {(score, lives)}, got {self.player()}')

    def save(self):
        size = c.c_size_t(self.core.retro_serialize_size())
        state = c.create_string_buffer(size.value)
        if not self.core.retro_serialize(state, size):
            raise RuntimeError('Could not save state')
        return state

    def restore(self, state):
        self.frame = None
        if not self.core.retro_unserialize(state, c.c_size_t(len(state))):
            raise RuntimeError('Could not restore state')

    def failures(self, chapters):
        def retry(name, wrong, restart):
            move = chapters[name]
            self.play(move, move.default, wrong, failure=True)
            self.play(chapters[move.default], restart)

        retry('csno_move02', 'JOY_BUTTON_A', 'csno_move01')
        for i in range(1, 4):
            move = chapters[f'csno_move{i:02}']
            self.play(move, move.target, move.key)
        retry('csno_move04', 'JOY_BUTTON_B', 'csno_move02')
        # LEFT is ignored on the feet cue. DOWN on an UP cue must fail immediately.
        for tick in range(12):
            self.run(PROMPTS['JOY_DIR_LEFT'] if tick == 7 else None)
        for i in range(2, 5):
            move = chapters[f'csno_move{i:02}']
            self.play(move, move.target, move.key)
        retry('csno_move05', 'JOY_DIR_DOWN', 'csno_move02')
        retry('csno_move02', None, 'csno_move01')
        # Exhaust the remaining two attempts. The sixth failure must enter
        # Continue, where a fresh credit + Start returns to the saved checkpoint.
        for attempt in range(5, 7):
            self.play(chapters['csno_move01'], 'csno_move02')
            restart = 'continue_screen' if attempt == 6 else 'csno_move01'
            retry('csno_move02', 'JOY_BUTTON_A', restart)
        final_score, _ = self.player()
        countdown = self.save()
        for _ in range(650):
            self.run()
            if self.script_active('score_entry'):
                break
        else:
            raise RuntimeError('Continue timeout did not reach score entry')
        self.restore(countdown)
        credits = self.word(self.sym['GLOBAL.credits'])
        for tick in range(180):
            self.run({60: 2, 72: 3}.get(tick))  # libretro Select, Start
            if tick == 68 and self.word(self.sym['GLOBAL.credits']) != credits + 1:
                raise RuntimeError('Continue did not register the credit')
            if self.chapter() == 'csno_move01':
                break
        else:
            raise RuntimeError('Continue failed to reload checkpoint')
        if self.word(self.sym['GLOBAL.credits']) != credits:
            raise RuntimeError('Continue did not consume exactly one credit')
        if self.player() != (final_score, 6):
            raise RuntimeError('Continue should retain the score and refill all six attempts')
        self.play(chapters['csno_move01'], 'csno_move02')
        self.play(chapters['csno_move02'], 'csno_move03', 'JOY_BUTTON_B')
        print('Wrong inputs, timeout, six lives, checkpoint retries and continue passed', file=sys.stderr)

    def check_pause(self):
        for _ in range(12):
            self.run()
        if not self.visible('JOY_BUTTON_B'):
            raise RuntimeError('Expected a feet prompt before pausing')
        self.run(3)
        for _ in range(20):
            self.run()
        if not banner_visible(self.frame, 'PAUSED'):
            raise RuntimeError('Missing or overlapping pause banner')
        frozen = self.clock()
        credits = self.word(self.sym['GLOBAL.credits'])
        for key in (0, 8, 4, 5, 6, 7, 2):
            self.run(key)
            self.run()
        if (self.clock() != frozen or self.player() != (0, 6)
                or self.word(self.sym['GLOBAL.credits']) != credits + 1
                or self.visible('JOY_BUTTON_B')):
            raise RuntimeError('Pause lost the clock, input mask, credit or hidden prompt')
        self.run(3)
        for _ in range(12):
            self.run()
        if self.clock() <= frozen or not self.visible('JOY_BUTTON_B'):
            raise RuntimeError('Resume failed to restore the prompt and clock')
        decision = self.save()
        for key, word in (('JOY_BUTTON_A', 'MISS'), ('JOY_BUTTON_B', 'GOOD')):
            self.restore(decision)
            for tick in range(12):
                self.run(PROMPTS[key] if tick == 0 else None)
                if banner_visible(self.frame, word):
                    break
            else:
                raise RuntimeError(f'Missing {word} feedback on {key}')
        self.restore(decision)
        self.play(self.chapters['csno_move02'], 'csno_move03', 'JOY_BUTTON_B')
        print('Pause, input mask, credit, prompt restoration and feedback passed', file=sys.stderr)

    def check_demo(self):
        # Let the idle timer expire. Snapshot at a visible prompt to test
        # both an interruption and an uninterrupted return via High Scores.
        for tick in range(6000):
            self.run(8 if tick < 240 and tick % 30 == 14 else None)
            if (tick > 3700 and self.chapter() == 'csno_move02'
                    and self.visible('JOY_BUTTON_B')):
                break
        else:
            raise RuntimeError('No idle demonstration on the title screen')
        demo = self.save()
        self.run(2)  # Select exits the demo and inserts one credit.
        for _ in range(120):
            self.run()
        if not self.script_active('title_screen') or self.word(self.sym['GLOBAL.credits']) != 2:
            raise RuntimeError('Could not interrupt the demo with a credit')
        self.restore(demo)
        for _ in range(3600):
            self.run()
            if self.script_active('hall_of_fame'):
                break
        else:
            raise RuntimeError('Demo failed to finish at High Scores')
        if self.player() != (0, 6) or self.word(self.sym['GLOBAL.credits']) != 1:
            raise RuntimeError('Demo changed player state')
        for _ in range(2000):
            self.run()
        if not self.script_active('title_screen'):
            raise RuntimeError('Leaderboard failed to return to the title')
        print('Idle demo, interruption, credits and leaderboard timeout passed', file=sys.stderr)

    def test(self, chapters, scene):
        boot = self.save() if scene is None else None
        self.launch(scene)
        if self.player() != (0, 6):
            raise RuntimeError('Expected a new game with six attempts and zero points')
        if scene in (None, 1):
            self.check_video()
        retries = None
        for i, prefix in enumerate(SCENES, 1):
            if scene and scene != i:
                continue
            moves = playback(chapters, i)
            destination = playback(chapters, i + 1)[0].name if i < len(SCENES) else 'score_entry'
            if self.ram[self.sym['GLOBAL.currentScene'] & 0x1ffff] != i:
                raise RuntimeError(f'{prefix}: wrong scene number')
            for move, expected in zip(moves, [m.name for m in moves[1:]] + [destination]):
                if move.name == 'csno_move02':
                    retries = self.save()
                if move.alternate:
                    state = self.save()
                    self.play(move, expected, move.alternate)
                    self.restore(state)
                self.play(move, expected, move.key)
            print(f'{prefix}: {len(moves)} clips, {sum(bool(m.key) for m in moves)} visible prompts, '
                  f'{sum(bool(m.alternate) for m in moves)} alternate inputs → {destination}', file=sys.stderr)
        if scene is None:
            if self.player() != (1050, 6):
                raise RuntimeError(f'Expected perfect score and six lives, got {self.player()}')
            print('Arcade mode complete with 1,050,000 points and six lives', file=sys.stderr)
        if retries is not None:
            self.restore(retries)
            self.check_hud()
            self.restore(retries)
            self.check_pause()
            self.restore(retries)
            self.failures(chapters)
        if boot is not None:
            self.restore(boot)
            self.check_demo()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('core', type=Path)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--scene', type=int, choices=range(1, len(SCENES) + 1))
    args = parser.parse_args()
    chapters = load_chapters(args.root)
    rom = (args.root / 'build' / f'{GAME}.sfc').read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        make_media(Path(tmp), args.root, chapters, rom[0xffc0:0xffd5])
        runner = Runner(args.core.resolve(), args.root, Path(tmp), rom, chapters)
        try:
            runner.test(chapters, args.scene)
        finally:
            runner.core.retro_unload_game()
            runner.core.retro_deinit()


if __name__ == '__main__':
    main()
