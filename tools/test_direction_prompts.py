"""Check the Lua → XML → SNES event pipeline without a disc image or assembler."""

import re
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import lua_scene_exporter_cliff as lua
import xmlsceneparser as compiler

DATA = TOOLS.parent / 'data'
BUTTONS = {
    'left': 'JOY_DIR_LEFT', 'right': 'JOY_DIR_RIGHT',
    'up': 'JOY_DIR_UP', 'down': 'JOY_DIR_DOWN',
    'hands': 'JOY_BUTTON_A', 'feet': 'JOY_BUTTON_B',
}
REGISTERS = (TOOLS.parent / 'src/definition/snes.registers').read_text()
MASKS = {name: 1 << int(bit) for name, bit in
         re.findall(r'\.define\s+(JOY_\w+)\s+1\s*<<\s*(\d+)', REGISTERS)}


def interval(chapter):
    return tuple(int(chapter.find('timeline/' + tag).get('frame', 0))
                 for tag in ('timestart', 'timeend'))


def records(folder):
    """Read the seven words the ROM consumes from each compiled record."""
    return [line.strip().split(', ') for line in (folder / 'chapter.data').read_text().splitlines()
            if line.strip().startswith('.dw Event.')]


class EventPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.events = Path(temp.name) / 'events'
        cls.chapters = Path(temp.name) / 'chapters'
        src = DATA / 'game.lua'
        cls.scenes = lua.parse_scenes_table(lua.strip_lua_comments(src.read_text(encoding='utf-8')))
        subprocess.run([sys.executable, str(TOOLS / 'lua_scene_exporter_cliff.py'),
                        '--input', str(src), '--outfolder', str(cls.events)],
                       check=True, capture_output=True)
        cls.xml = {}
        cls.compiled = {}
        for path in sorted(cls.events.glob('*.xml')):
            with patch.object(sys, 'argv', ['xmlsceneparser.py', '-infile', str(path),
                                            '-outfolder', str(cls.chapters), '-appendincludes', 'off']):
                compiler.main()
            cls.xml[path.stem] = ET.parse(path).getroot()
            cls.compiled[path.stem] = records(cls.chapters / path.stem)

    def test_reproducible_chapters_and_playback_offsets(self):
        self.assertEqual(len(self.xml), 265)
        self.assertEqual(set(self.xml), {p.stem for p in (DATA / 'events').glob('*.xml')})
        self.assertFalse((self.chapters / 'chapter.include').exists())
        table = self.chapters / 'chapter_ld_frames.inc'
        subprocess.run([sys.executable, str(TOOLS / 'generate_ld_frame_table.py'),
                        '--events-dir', str(self.events), '--chapters-dir', str(self.chapters),
                        '--output', str(table)], check=True, capture_output=True)
        self.assertEqual(table.read_text(), (DATA / 'chapters' / table.name).read_text())
        offsets = [int(v) for v in re.findall(r'\.dw (\d+)', table.read_text())]
        for chapter_id, (name, xml) in enumerate(self.xml.items()):
            with self.subTest(chapter=name):
                self.assertEqual((self.events / (name + '.xml')).read_text(),
                                 (DATA / 'events' / (name + '.xml')).read_text())
                for filename in ('chapter.data', 'chapter.script', f'chapter.id.{chapter_id:03d}'):
                    self.assertEqual((self.chapters / name / filename).read_text(),
                                     (DATA / 'chapters' / name / filename).read_text())
                first, last = interval(xml)
                header = self.compiled[name][0]
                self.assertEqual(offsets[chapter_id], first * 4 // 5)
                self.assertEqual(int(header[5]), chapter_id)
                self.assertEqual(int(header[2][1:], 16), last * 4 // 5 - first * 4 // 5)

    def test_all_lua_paths_windows_and_buttons(self):
        decisions = alternatives = wrong_inputs = 0
        deaths = set()
        for scene_id, scene in enumerate(self.scenes, 1):
            prefix = lua.abbreviate_scene(lua.normalize_scene_name(scene['scene_name']))
            entry = prefix + '_start_alive'
            script = (self.chapters / entry / 'chapter.script').read_text()
            for field in ('currentScene', 'sceneRow'):
                self.assertIn(f'lda #{scene_id}\n    sta.w GLOBAL.{field}', script)
            self.assertEqual(self.compiled[entry][0][4], prefix + '_move01')
            cursor = previous_end = scene['start_frame']
            lead_in, end = interval(self.xml[entry])
            if end:
                self.assertEqual(lead_in, cursor)
                cursor = end
            for num, move in enumerate(scene['moves'], 1):
                name = f'{prefix}_move{num:02d}'
                with self.subTest(chapter=name):
                    start, end = interval(self.xml[name])
                    self.assertEqual(start, cursor)
                    self.assertGreaterEqual(end, start)
                    cursor = end
                    target = (f'{prefix}_move{num + 1:02d}' if num < len(scene['moves'])
                              else 'scene_router')
                    header, *events = self.compiled[name]
                    self.assertEqual(header[3], 'EventResult.playchapter')
                    # Lua advances only after the prior move expires, even in overlaps.
                    active = max(previous_end, move['start_frame'])
                    previous_end = max(previous_end, move['end_frame'])
                    if not move['correct_moves']:
                        self.assertEqual(header[4], target)
                        self.assertEqual(header[6], '0')
                        self.assertEqual(events, [])
                        continue

                    decisions += 1
                    self.assertEqual(start, active)
                    self.assertEqual(header[6], '1')  # first-frame skip protection
                    deaths.add(header[4])
                    self.assertEqual(interval(self.xml[header[4]]),
                                     (move['death_start_frame'], move['death_end_frame']))
                    self.assertEqual(self.compiled[header[4]][0][3], 'EventResult.lastcheckpoint')
                    checkpoint, *choices = events
                    self.assertEqual(checkpoint[0], '.dw Event.checkpoint.CLS.PTR')
                    self.assertEqual(checkpoint[4], f"{prefix}_move{move['restart_move']:02d}")
                    self.assertEqual(len(choices), len(move['correct_moves']))
                    wrong = sum(MASKS[BUTTONS[k]] for k in move['incorrect_moves'])
                    wrong_inputs += len(move['incorrect_moves'])
                    deadline = move['end_frame'] * 4 // 5 - start * 4 // 5
                    self.assertGreater(deadline, 0)
                    for index, choice in enumerate(choices):
                        alternatives += 1
                        button = BUTTONS[move['correct_moves'][index]]
                        self.assertEqual(choice, [
                            '.dw Event.direction_generic.CLS.PTR', '$0000', f'${deadline:04x}',
                            'EventResult.playchapter', target, button, str(wrong | (2 if index else 0)),
                        ])
            self.assertEqual(cursor, scene['end_frame'])
        self.assertEqual((decisions, alternatives, wrong_inputs, len(deaths)), (194, 196, 643, 25))

    def test_clock_uses_absolute_frames_before_rounding(self):
        # At multiples of five, going through a rounded millisecond can lose a frame.
        self.assertEqual(compiler.playback_frame(ET.Element('t', frame='10', ms='333')), 8)
        self.assertEqual(compiler.playback_frame(ET.Element('t', second='1')), 23)

    def test_alternatives_cannot_disagree_about_window_target_or_wrong_inputs(self):
        options = {'infile': str(self.events / 'fnle_move05.xml'), 'fps': compiler.EVENT_FPS,
                   'chapternumber': 127}
        for field, value in [('framestart', 0), ('frameend', 1), ('arg1', '0'),
                             ('resultname', 'scene_router')]:
            with self.subTest(field=field):
                events = compiler.parseEvents(options)
                setattr(events[-1], field, value)
                with self.assertRaises(ValueError):
                    compiler.validate_input_choices(events[0], events, self.events)

    def test_hidden_alternatives_and_traps_do_not_claim_prompts(self):
        visible = []
        def show(name):
            return compiler.select_prompt(self.events, visible, 'playchapter', name, 0, 15)

        self.assertFalse(show('csno_death01'))
        self.assertTrue(show('csno_move02'))
        self.assertFalse(show('csno_move02'))
        self.assertEqual(len(visible), 1)


if __name__ == '__main__':
    unittest.main()
