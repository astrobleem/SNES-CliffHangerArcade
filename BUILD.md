# Build Cliff Hanger Arcade

## ROM

Use a Linux x86-64 environment or WSL with GNU Make, g++, Python 3.10 or newer, Pillow and NumPy. The repository supplies the WLA executables. The build copies them to `build/bin` and compiles the bundled BRR encoder there. Install FFmpeg for media conversion and Tk for the GUI and its tests.

From the repository root, in an environment with Python dependencies installed:

```bash
python3 -m pip install -r requirements.txt
make -j4
```

The 1 MiB NTSC HiROM goes to both `build/CliffHangerArcade.sfc` and `distribution/CliffHangerArcade.sfc`. Its matching debug symbols are in `build/CliffHangerArcade.sym`. The linker fills the checksum at the end of the build. `make clean` removes build products and retains the XML, generated tables, caches and distribution.

## Full media build

Use one continuous MPEG-2 video and its matching 44.1 kHz or resampleable audio. A Daphne framefile contains the source directory, then the starting laserdisc frame and video filename. For example, if the capture starts at disc frame zero:

```text
.
0 cliff.m2v
```

Place this file at `cliff/cliff.txt` beside `cliff.m2v` and `cliff.ogg`, or pass your own framefile. Use the actual start frame of your capture. The full build assembles the ROM, converts all chapters, generates splash track 900, verifies the video and audio and writes the emulator manifest.

```bash
bash tools/build_dist.sh --framefile /path/to/cliff.txt --workers 8
```

To use your prebuilt ROM in `distribution/`, add `--skip-rom`. With separate paths, pass `--video /path/to/video.m2v --audio /path/to/audio.ogg`. An explicit video without a framefile assumes disc frame zero. A positive `--frame-offset` reads later frames and samples from the same files. The default offset is zero. Use it only after checking alignment against a known cut.

To preview just the first interactive move without replacing the packaged MSU, run:

```bash
python3 tools/generate_msu_data_cliff.py --framefile /path/to/cliff.txt --chapter csno_move02 --skip-package
python3 converter/gui.py
```

A full set has 265 chapter slots. Ten are script-only jumps, so 255 chapter PCM files and one splash track are expected. IDs can exceed 255 and have gaps. Recheck the distribution with:

```bash
python3 tools/verify_msu.py distribution/CliffHangerArcade.msu --require-complete --require-audio
```

## Rebuilding after edits

- The GUI previews the actual tilemap, palette and tile bytes. Save XML changes and rebuild the ROM to change prompt timing or destinations. The prebuilt ROM in a converter kit has fixed events.
- The compiler reads `data/events/*.xml`. Run `make -B -j4 chapters` to regenerate the assembly and the absolute frame table. Each chapter has one decision window at most. Alternative valid inputs share a window and target.
- Only run `python3 tools/lua_scene_exporter_cliff.py` to regenerate the XML from `data/game.lua`. This overwrites manual XML edits.
- Regenerate media after changing clip boundaries. Converted frames live under `data/chapters/`. A normal conversion checks source, timing, frame and encoder metadata. Use `--clean` to force a fresh conversion. Reserve `--skip-extract` and `--skip-convert` for compatible staged builds.

## Tests

```bash
make -j4 check
python3 tools/check_snes_prompts.py /path/to/snes9x_libretro.so
python3 tools/check_snes_prompts.py /path/to/snes9x_libretro.so --scene 8
```

The build generates the move strip with `tools/move_hud.py` and links its tiles, palettes and sprite layouts into the ROM. The emulator checks the strip above the video, including button cues, alternate inputs, countdown, feedback and pause.

The first command builds the ROM and runs converter, event, preview, and routing checks. The libretro test creates temporary synthetic MSU data and drives the controller through Arcade mode by default. `--scene 1` through `--scene 8` use the actual Scene Select menu. No game footage or SRAM file is required. Redirect the core's stdout to a log for less noise.

For the linked CPU checks, put py65 and tmr4/py65816 on PYTHONPATH and run `python3 tools/check_msu_runtime.py`. These checks simulate MSU registers and DMA queues, including delayed IRQs and failed reads. For Mesen, run `python3 tools/generate_playthrough_tests.py` after building to generate test scripts in `distribution/` using the current symbols.

## Troubleshooting

If video or audio starts on the wrong cut, verify the framefile origin and whether the video and audio come from the same capture. If conversion reports a short input, check the source duration. A stale pack can have the right title and still contain the wrong chapter timings.

For a cartridge playback problem, record the chapter and frame from Pause, the error code, cartridge revision, firmware, filesystem and cluster size. A larger cluster size worked for one Dragon’s Lair player. No required cluster size has been established for this build.
