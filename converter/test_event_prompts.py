"""Headless converter, event editor and preview tests. No source disc required."""

import shutil
import subprocess
import sys
import tempfile
import tkinter as tk
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, patch

from PIL import Image

if __package__:
    from . import gui
else:
    import gui

from preview import preview_frame_files


class Editor(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        events = shutil.copytree(gui.EVENTS_DIR, self.root / "data/events")
        chapters = self.root / "data/chapters"
        chapters.mkdir()

        # Keep real Tk variables and traces. Only replace the display widgets.
        for p in (patch.object(gui, "EVENTS_DIR", events),
                  patch.object(gui, "CHAPTERS_DIR", chapters),
                  patch.object(gui, "DEFAULT_FRAMEFILE", ""),
                  patch.object(gui, "ttk", Mock()),
                  patch.object(tk, "_default_root", tk.Tcl()),
                  patch.object(tk, "Canvas", side_effect=lambda *a, **kw: Mock()),
                  patch.object(tk, "Text", Mock())):
            p.start()
            self.addCleanup(p.stop)
        self.app = app = gui.MSUGeneratorGUI(Mock())
        for canvas in (app.src_canvas, app.evt_canvas, app.snes_canvas):
            canvas.winfo_width.return_value = 256
            canvas.winfo_height.return_value = 160

    def load(self, name):
        self.app.chapter_var.set(name)
        self.app._on_chapter_changed()
        return self.app

    def test_all_scenes_round_trip_without_video(self):
        app = self.app
        self.assertEqual(len(gui.SCENE_PREFIXES), 8)
        chapters = []
        for scene, prefix in gui.SCENE_PREFIXES.items():
            group = app._discover_chapters(scene)
            self.assertTrue(group and all(name.startswith(prefix) for name in group))
            chapters.extend(group)
        self.assertCountEqual(chapters, app._discover_chapters("All Scenes"))
        self.assertEqual(len(chapters), 265)
        shown = 0
        for name in chapters:
            with self.subTest(name=name):
                path = gui.EVENTS_DIR / f"{name}.xml"
                before = ET.canonicalize(from_file=path, strip_text=True)
                app._chapter_events, app._chapter_meta = gui._parse_chapter_events(name)
                shown += sum(ev.show_prompt for ev in app._chapter_events)
                self.assertTrue(app._save_events_xml())
                self.assertEqual(before, ET.canonicalize(from_file=path, strip_text=True))
        self.assertEqual(shown, 194)

    def test_feet_hands_and_edited_alternatives(self):
        app = self.load("csno_move02")
        ev, = app._chapter_events
        self.assertEqual((ev.window, app._frame_count), ((0, 47), 50))
        self.assertEqual(app.src_canvas.create_text.call_args.kwargs["text"], "B")
        app.src_canvas.create_polygon.reset_mock()
        app._draw_event_overlay(47)
        app.src_canvas.create_polygon.assert_not_called()
        app._draw_event_overlay(46)
        app._change_event_direction(0, "action")
        self.assertEqual(app.src_canvas.create_text.call_args.kwargs["text"], "A")
        self.assertEqual(ev.wrong_mask, gui.INPUT_MASK["feet"])
        app._add_alternative(0, "feet")
        app._on_evt_press(Mock(x=240, y=23))
        app._on_evt_drag(Mock(x=217))
        app._on_evt_release(Mock())
        with patch.object(gui.simpledialog, "askstring", return_value="csno_move04"):
            app._edit_event_target(0)
        self.assertTrue(app._save_events_xml())
        events, meta = gui._parse_chapter_events("csno_move02")
        self.assertEqual([(e.direction, e.show_prompt) for e in events],
                         [("action", True), ("feet", False)])
        for e in events:
            self.assertEqual((e.window, e.target, e.wrong_mask), ((0, 43), "csno_move04", 0))
            self.assertEqual(e.element.find("timeline/timeend").get("frame"), "1982")
        lua = gui._move_lua(meta, events)
        self.assertIn('correct_moves = { "hands", "feet" }', lua)
        self.assertIn("end_frame = 1982", lua)
        checkpoint = meta.root.find("events/event[@type='checkpoint']/result/none")
        self.assertEqual(checkpoint.get("name"), "csno_move01")

    def test_rejected_edit_or_cancel_does_not_lose_work(self):
        app = self.load("fnle_move05")
        path = gui.EVENTS_DIR / "fnle_move05.xml"
        before = path.read_bytes()
        app._change_event_direction(1, "left")
        with patch.object(gui.messagebox, "askyesnocancel", return_value=None):
            app.scene_var.set("casino_heist")
            app._on_scene_changed()
        self.assertEqual(app.chapter_var.get(), "fnle_move05")
        self.assertTrue(app._events_dirty)
        with patch.object(gui.messagebox, "showerror") as error:
            app._chapter_events[0].wrong_mask = gui.INPUT_MASK["hands"]
            self.assertFalse(app._save_events_xml())
            error.assert_called_once()
        self.assertEqual(path.read_bytes(), before)

    def test_framefile_and_explicit_sources(self):
        app = self.app
        app.ffmpeg_var.set(sys.executable)
        framefile = self.root / "cliff.txt"
        video = self.root / "source video.m2v"
        audio = video.with_suffix(".ogg")
        framefile.write_text(f".\n150 {video.name}\n")
        video.touch()
        audio.touch()
        app.framefile_var.set(str(framefile))
        app.scene_var.set("casino_heist")
        app.scale_var.set("fit")
        app.aspect_var.set("4:3")
        app.offset_var.set("-2")
        self.assertTrue(app._validate_all())
        args = app._build_args()
        for flag, value in (("--scale-mode", "fit"), ("--aspect-ratio", "4:3"),
                            ("--frame-offset", "-2"), ("--scene", "casino_heist"),
                            ("--framefile", str(framefile))):
            self.assertEqual(args[args.index(flag) + 1], value)
        app.framefile_var.set("")
        app.video_var.set(str(video))
        app.audio_var.set(str(audio))
        self.assertTrue(app._validate_all())
        audio.unlink()
        self.assertFalse(app._validate_all())
        app.phase_audio.set(False)
        self.assertTrue(app._validate_all())

    def test_gui_command_matches_preview_without_touching_cache(self):
        app = self.app
        folder = gui.CHAPTERS_DIR / "csno_move02"
        folder.mkdir()
        (folder / "chapter.id.0").touch()
        pngs = []
        for i in range(2):
            path = folder / f"{i:05d}.gfx_video.png"
            img = Image.new("RGB", (256, 160))
            img.putdata([(x, y, (x + i * y) % 256) for y in range(160) for x in range(256)])
            img.save(path)
            pngs.append(str(path))
        app.phase_extract.set(False)
        app.phase_audio.set(False)
        app.ffmpeg_var.set("")
        app.shared_palette_var.set(True)
        app._chapter_frames = pngs
        self.assertTrue(app._validate_all())
        args = app._build_args()
        self.assertEqual(args[args.index("--dither") + 1], "none")
        self.assertEqual(args[args.index("--palette-method") + 1], "tileaware")

        # Run a real conversion in an isolated miniature project.
        tools = self.root / "tools"
        tools.mkdir()
        for script in gui.TOOLS_DIR.glob("*.py"):
            shutil.copy(script, tools)
        args[1] = str(tools / gui.GENERATE_SCRIPT.name)
        result = subprocess.run(args, cwd=self.root, env=app._build_env(), capture_output=True,
                                text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.root / "distribution/CliffHangerArcade.msu").is_file())
        expected = [preview_frame_files(*(png[:-4] + ext for ext in
                                         (".tiles", ".tilemap", ".palette"))) for png in pngs]
        cache = {p: p.stat().st_mtime_ns for p in folder.iterdir()}
        preview = gui._render_preview(pngs[0], **app._preview_settings())
        self.assertEqual(preview.tobytes(), expected[0].tobytes())

        # Hand off the renderer's callbacks on the main thread, as Tk does.
        callbacks = Queue()
        app.root.after = lambda delay, fn, *args: callbacks.put((fn, args))
        app._display_on_canvas = Mock()
        app._start_clip()
        for _ in range(len(pngs) + 2):
            callback, arguments = callbacks.get(timeout=20)
            callback(*arguments)
        self.assertTrue(app._clip_playing)
        self.assertEqual([f.tobytes() for _, f in app._clip_frames],
                         [f.tobytes() for f in expected])
        app._stop_clip()
        self.assertEqual(cache, {p: p.stat().st_mtime_ns for p in folder.iterdir()})


if __name__ == "__main__":
    unittest.main()
