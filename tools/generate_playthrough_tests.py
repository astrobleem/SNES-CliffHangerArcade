#!/usr/bin/env python3
"""Generate per-scene Mesen Lua tests from Cliff Hanger's assembled event tables.

    python tools/generate_playthrough_tests.py [--scene 1..8] [--dry-run]

The dry run checks all moves, including automatic clips, without a ROM or core.
"""
import argparse
from dataclasses import dataclass
from pathlib import Path
import re

from lua_scene_exporter_cliff import SCENE_ABBREVS

GAME = 'CliffHangerArcade'
SCENES = tuple(SCENE_ABBREVS.values())
BUTTONS = {
    'JOY_DIR_UP': 0x0800, 'JOY_DIR_DOWN': 0x0400,
    'JOY_DIR_LEFT': 0x0200, 'JOY_DIR_RIGHT': 0x0100,
    'JOY_BUTTON_A': 0x0080, 'JOY_BUTTON_B': 0x8000,
}


@dataclass
class Chapter:
    name: str
    index: int
    length: int
    default: str
    target: str
    key: str = ''
    start: int = 0
    end: int = 0
    alternate: str = ''

    @property
    def press_at(self):
        return (self.start + self.end) // 2


def number(field):
    return int(field[1:], 16) if field.startswith('$') else int(field)


def load_chapters(root):
    """Use the ROM's 24 Hz event windows, including hidden alternate inputs."""
    chapters = {}
    for marker in sorted((root / 'data/chapters').glob('*/chapter.id.*')):
        name = marker.parent.name
        chapter = None
        for line in (marker.parent / 'chapter.data').read_text().splitlines():
            if not line.strip().startswith('.dw Event.'):
                continue
            event, start, end, result, target, key, flags = re.split(r',\s*', line.strip())
            if 'Event.chapter.' in event:
                index = int(marker.suffix[1:])
                if number(key) != index or chapter or name in chapters:
                    raise ValueError(f'{name}: inconsistent chapter ID')
                chapter = Chapter(name, index, number(end), target, target)
            elif 'Event.direction_generic.' in event:
                if not chapter or key not in BUTTONS or result != 'EventResult.playchapter':
                    raise ValueError(f'{name}: unexpected input event {line}')
                if number(flags) & 2:
                    if (not chapter.key or key == chapter.key or chapter.alternate
                            or chapter.target != target or chapter.start != number(start)
                            or chapter.end != number(end)):
                        raise ValueError(f'{name}: invalid alternate input')
                    chapter.alternate = key
                    continue
                chapter.start, chapter.end = number(start), number(end)
                if chapter.key or not 0 <= chapter.start < chapter.end <= chapter.length:
                    raise ValueError(f'{name}: invalid visible prompt')
                chapter.target, chapter.key = target, key
        if not chapter:
            raise ValueError(f'{name}: missing chapter event')
        chapters[name] = chapter
    if not chapters or sorted(c.index for c in chapters.values()) != list(range(len(chapters))):
        raise ValueError('Expected consecutive chapter IDs starting at 0. Rebuild the event tables.')
    return chapters


def scene_moves(chapters, scene):
    """Require every move in order. A shortcut to the exit is a failed test."""
    prefix = SCENES[scene - 1]
    moves = [c for c in chapters.values() if c.name.startswith(prefix + '_move')]
    start = chapters[prefix + '_start_alive']
    if not moves or start.target != moves[0].name:
        raise ValueError(f'{start.name}: invalid opening move')
    for i, c in enumerate(moves):
        expected = moves[i + 1].name if i + 1 < len(moves) else 'scene_router'
        if c.name != f'{prefix}_move{i + 1:02}' or c.target != expected:
            raise ValueError(f'{c.name}: expected move {i + 1} to lead to {expected}, got {c.target}')
        if c.key and (c.default not in chapters or '_death' not in c.default):
            raise ValueError(f'{c.name}: missing failure clip')
    return moves


def playback(chapters, scene):
    # Routing-only chapters can be created and destroyed within a single
    # vblank. Validate their links above, then observe the real video clips.
    opening = chapters[SCENES[scene - 1] + '_start_alive']
    return [c for c in [opening] + scene_moves(chapters, scene) if c.length]


def symbols(root):
    labels = (root / 'build' / f'{GAME}.sym').read_text()
    return {name: int(bank, 16) << 16 | int(offset, 16)
            for bank, offset, name in re.findall(r'^([\da-fA-F]+):([\da-fA-F]+) (\S+)', labels, re.M)}


def menu_keys(scene):
    """Start Arcade mode or navigate Options → Scene Select with single taps."""
    keys = []
    if scene is not None:
        keys = ['JOY_DIR_UP', 'JOY_BUTTON_A', 'JOY_DIR_UP', 'JOY_BUTTON_A']
        keys += ['JOY_DIR_RIGHT'] * (scene - 1)
    keys.append('JOY_BUTTON_A')
    taps = {i: 'JOY_BUTTON_A' for i in range(14, 240, 30)}
    taps.update({640 + 12 * i: key for i, key in enumerate(keys)})
    return taps


def generate_lua(scene, moves, chapters, sym):
    nav = menu_keys(scene)
    taps = ', '.join(f'[{t}] = 0x{BUTTONS[key]:04x}' for t, key in nav.items())
    rows = '\n'.join(f'    {{{c.index}, 0x{BUTTONS.get(c.key, 0):04x}, {c.press_at}, "{c.name}"}},'
                     for c in moves)
    # The last scene is complete only when the score entry script executes.
    next_id = playback(chapters, scene + 1)[0].index if scene < len(SCENES) else -1
    limit = max(nav) + sum(c.length * 3 + 90 for c in moves) + 600
    return f"""-- Cliff Hanger scene {scene} generated by tools/generate_playthrough_tests.py
local nav = {{{taps}}}
local steps = {{
{rows}
}}
local step, tapped, done = 0, false, false
local function finish(message)
    if done then return end
    done = true
    print(message .. " scene {scene} step " .. step .. "/" .. #steps)
    emu.stop()
end

local function readWord(addr)
    return emu.read(addr, emu.memType.snesMemory)
        + 256 * emu.read(addr + 1, emu.memType.snesMemory)
end

local function writeWord(addr, val)
    emu.write(addr, val & 255, emu.memType.snesMemory)
    emu.write(addr + 1, val >> 8, emu.memType.snesMemory)
end

emu.addMemoryCallback(function() finish("FAIL: ROM exception") end,
    emu.callbackType.exec, 0x{sym['core.error.trigger']:06x})
emu.addMemoryCallback(function() finish("FAIL: checkpoint restart") end,
    emu.callbackType.exec, 0x{sym['EventResult.lastcheckpoint'] + 2:06x})
emu.addMemoryCallback(function()
    finish(({next_id} == -1 and step == #steps and tapped) and "PASS" or "FAIL: early score entry")
end, emu.callbackType.exec, 0x{sym['score_entry'] + 2:06x})

-- Inject on return from _checkInputDevice, before pendingTrigger is collected.
emu.addMemoryCallback(function()
    if done then return end
    local tick = emu.getState()["ppu.frameCount"]
    local button = nav[tick] or 0
    if tick > {max(nav)} then
        local id = readWord(0x{sym['GLOBAL.currentChapter']:06x})
        local frame = readWord(0x{sym['GLOBAL.currentFrame']:06x})
        if step == #steps and tapped and id == {next_id} then
            finish("PASS")
            return
        end
        if step < #steps and id == steps[step + 1][1] then
            if step > 0 and not tapped then finish("FAIL: skipped input") return end
            step = step + 1
            tapped = steps[step][2] == 0
        end
        if step > 0 and not tapped and id == steps[step][1] and frame >= steps[step][3] then
            button, tapped = steps[step][2], true
        end
    end
    if button ~= 0 then
        writeWord(0x{sym['inputDevice.press']:06x}, button)
        writeWord(0x{sym['inputDevice.trigger']:06x}, button)
        writeWord(0x{sym['inputDevice.old']:06x}, button)
    end
end, emu.callbackType.exec, 0x{sym['_checkInputDevice.done']:06x})

emu.addEventCallback(function()
    if emu.getState()["ppu.frameCount"] > {limit} then finish("FAIL: timeout") end
end, emu.eventType.endFrame)
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scene', type=int, choices=range(1, len(SCENES) + 1))
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output-dir', type=Path)
    args = parser.parse_args()
    chapters = load_chapters(args.root)
    if not args.dry_run:
        sym = symbols(args.root)
        output = args.output_dir or args.root / 'distribution'
        output.mkdir(parents=True, exist_ok=True)
    for i, name in enumerate(SCENE_ABBREVS, 1):
        if args.scene and i != args.scene:
            continue
        moves = scene_moves(chapters, i)
        print(f'{i}. {name}: {len(moves)} moves, {sum(bool(c.key) for c in moves)} inputs')
        if args.dry_run:
            for c in moves:
                action = f'{c.key} at {c.press_at}' if c.key else 'automatic'
                print(f'    {c.name} ({c.index}) {action} -> {c.target}')
        else:
            path = output / f'test_scene_{i:02}_{name}.lua'
            path.write_text(generate_lua(i, playback(chapters, i), chapters, sym))
            print(f'    {path}')


if __name__ == '__main__':
    main()
