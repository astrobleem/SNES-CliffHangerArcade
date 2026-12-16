# Tools Overview

This folder contains all helper utilities for the SNES Cliff Hanger Arcade build pipeline. Scripts are written in Python 3 (requires Pillow and NumPy); external dependencies such as WLA-DX and superfamiconv are included as pre-built binaries.

Install Python dependencies with `pip install -r requirements.txt`.

## Quick Reference Table

| Tool | Purpose |
| --- | --- |
| **Core Pipeline** | |
| `lua_scene_exporter_cliff.py` | Export DirkSimple `game.lua` scene data to XML event files with frame-accurate timing |
| `xmlsceneparser.py` | Convert XML chapter events to assembly `.script` + `.data` files (265 chapters) |
| `generate_msu_data_cliff.py` | Full MSU-1 video pipeline: frame extraction from cliff.m2v, tile conversion, .msu packaging |
| `generate_playthrough_tests.py` | Generate per-scene Mesen Lua test scripts from the compiled move tables |
| `build_dist.sh` | Full distribution build: ROM + MSU-1 video/audio + frame preservation |
| **Graphics & Assets** | |
| `animationWriter_sfc.py` | Convert PNG frames to SNES animation format via superfamiconv (sprites/backgrounds) |
| `animationWriter.py` | Legacy animation writer using gracon.py instead of superfamiconv |
| `gfx_converter.py` | Unified wrapper for superfamiconv/gracon with consistent output naming |
| `gracon.py` | Legacy Python SNES graphics converter with tile deduplication |
| `img_processor.py` | Resize/crop/quantize images for SNES resolutions (256x224, 16 colors) |
| `check_assets.py` | Validate sprite/background dimensions and transparency |
| `rotate_arrow_sprite.py` | Rotate arrow sprite PNG for directional variants |
| `jpeg_to_png.py` | Convert JPEG images to PNG with colorspace normalization |
| `gimp-batch-convert-indexed.scm` | GIMP Script-Fu for batch indexed color conversion |
| **MSU-1 Audio & Data** | |
| `msu1blockwriter.py` | Package chapter tile/tilemap/palette data into .msu file format |
| `msu1pcmwriter.py` | Validate WAV and prepend MSU-1 PCM header (44.1 kHz stereo 16-bit) |
| `convert_roar_pcm.py` | Convert splash thunder WAV to MSU-1 PCM (track 900) |
| `generate_manifest.py` | Generate manifest.xml for bsnes/higan MSU-1 emulation |
| `verify_msu.py` | Verify .msu binary consistency against chapter.id files |
| **Video Source Processing** | |
| `generate_ld_frame_table.py` | Generate chapter_ld_frames.inc ROM lookup table from chapter IDs |
| `refresh_frames.sh` | Copy extracted video frames to data/videos/frames for preservation |
| **Event & Chapter Management** | |
| `create_event.py` | Generate boilerplate .h + .65816 for new Event classes |
| `remove_event.py` | Delete Event class files |
| `chapter_event_inventory.py` | Inventory all event types across 265 chapters, generate coverage report |
| `expand_cutscene_events.py` | Expand cutscene event macros with boilerplate method code |
| `regen_chapters.sh` | Regenerate chapter include files from all XMLs |
| **FXPAK Pro Hardware** | |
| `fxpak_push.py` | Push ROM to FXPAK Pro via QUsb2Snes and boot it |
| `fxpak_debug.py` | Read SNES memory via QUsb2Snes: OOP stack, allocations, crash diagnostics |
| `fxpak_crash_dump.py` | Quick WRAM capture for post-crash analysis |
| **Testing & Automation** | |
| `mesen_mcp_server.py` | MCP server for Mesen automation: symbol lookup, build, test generation/execution |
| `test_chapter_extraction.sh` / `.bat` | Test single chapter extraction for timing verification |
| `start_build.sh` | Background ROM build with logging |
| `batch_process_video.py` | Concurrent batch execution of xmlsceneparser.py across XML files |
| **Development Utilities** | |
| `find_dupes.py` | Find duplicate macro definitions in macros.inc |
| `find_long_paths.py` | Find file paths exceeding length limits in chapter.include |
| `deduplicate_chapters.py` | Remove duplicate .include lines from chapter.include |
| `clean_macros.py` | Remove duplicate macro definitions from macros.inc |
| `fix_macros.py` | Fix macros.inc by removing lines before .ifndef guard |
| `fix_macros_final.py` | Add missing helper macros (EVENT_ACTION_PRIMARY, etc.) |
| `create_missing_headers.py` | Create missing .h headers for Event .65816 files |
| `rename_long_paths.py` | Rename chapter files to fit within path length limits |
| `compare_anim.py` | Compare animation file headers between two .sp files |
| `cleanup_git_tracking.sh` | Remove build artifacts from git tracking |
| `revert_wladx.sh` | Downgrade WLA-DX from 9.5 to 9.3 (project requires 9.3) |
| **Shared Helpers** | |
| `userOptions.py` | Lightweight CLI option parser for legacy tools |
| `debugLog.py` | Recursive data structure logging for debugging |
| `create_template.py` | Legacy template generator for chapter handler parameters |
| `exporter.py` | Generic export helper |
| `mod2snes.py` | Convert ProTracker MOD to SNES SPC format with BRR samples (legacy) |
| **Bundled Binaries** | |
| `superfamiconv/` | Fast C++ SNES graphics converter (tiles, palettes, tilemaps) |
| `snesbrr-2006-12-13/` | BRR encoder/decoder for SNES audio samples |
| `wla-dx-9.5-svn/` | WLA-DX 9.3 assembler/linker for 65816/SPC700 (pre-built) |

## Core Pipeline

The [build guide](../BUILD.md) covers the full pipeline, optional GUI and tests. Use `build_dist.sh` for an assembled and checked distribution. Use `generate_msu_data_cliff.py` for individual chapters and preview conversions.

The Lua exporter writes XML timelines in laserdisc frames at 30000/1001 Hz. `xmlsceneparser.py` and `generate_ld_frame_table.py` convert absolute boundaries to playback units using integer arithmetic. All 265 IDs must stay in sync with the ROM. A script-only chapter has an empty media pointer.

Run `make check` for the event compiler, quality, packaging and GUI tests. For a controller-driven run with synthetic data, run `python3 tools/check_snes_prompts.py /path/to/snes9x_libretro.so` after building. The separate `check_msu_runtime.py` test exercises the linked CPU routines with simulated registers. Regenerate Mesen scripts with `generate_playthrough_tests.py` whenever the ROM or symbols change.

## Graphics & Assets

### animationWriter_sfc.py

Converts PNG animation frames to SNES sprite/background animation format (`.animation` files with `SP` header) using superfamiconv for tile/palette conversion. Forces `-P 1` (single sub-palette) to prevent CGRAM overflow.

Called automatically by the makefile for `*.gfx_bg` and `*.gfx_sprite` directories.

### gfx_converter.py

Unified wrapper for superfamiconv or gracon.py with consistent output naming (`.palette`, `.tiles`, `.tilemap`).

```bash
python tools/gfx_converter.py --tool superfamiconv --input image.png --output-base output_name --bpp 4
```

**Palette rule:** `-palettes` must match the image's color count / 16 (e.g., 16 colors = `-palettes 1`).

### img_processor.py

Resize, crop, and quantize images for SNES target resolutions.

```bash
python tools/img_processor.py --input art/hiscore.png --output processed.png \
  --width 256 --height 224 --mode cover --colors 16
```

**Modes:** `cover` (fill + crop center), `contain` (fit + pad), `stretch` (exact dimensions)

### check_assets.py

Validates sprite and background image dimensions and transparency against specifications (arrows 32x32 transparent, backgrounds 256x224 opaque, etc.).

### rotate_arrow_sprite.py

Rotates a source arrow sprite PNG to generate directional variants (90 degrees clockwise for up, counter-clockwise for down).

## MSU-1 Audio & Data

The video converter uses `tiledpalettequant.py` and NumPy for palette selection and pattern reuse. The MSU writer packs tilemaps, patterns and palettes, then repeats each final frame twice. `verify_msu.py` checks sizes, palette and tile references, ID slots, pointer offsets and final-frame copies. Pass `--require-complete --require-audio` to check the whole game and track lengths.

The converter writes stereo 44.1 kHz PCM directly. `convert_roar_pcm.py` retains its historical filename and converts `data/sounds/loud_thunder.wav` to track 900. `generate_manifest.py` lists the actual Cliff Hanger tracks in the distribution directory.

## Event & Chapter Management

### create_event.py / remove_event.py

Generate or remove boilerplate for new Event classes. Creates both `.h` (ZP struct, flags, properties) and `.65816` (init/play/kill methods with CLASS macro).

```bash
python tools/create_event.py Event.IntroScene
python tools/remove_event.py Event.IntroScene
```

### chapter_event_inventory.py

Scans all event XMLs and inventories referenced event types, comparing against actual Event class implementations. Generates `data/chapter_event_inventory.md` coverage report.

### regen_chapters.sh

Clears stale chapter include files and re-runs `xmlsceneparser.py` on all XMLs in `data/events/` to regenerate `chapter.include` and `chapter_data.include`.

```bash
wsl -e bash -c "cd <wsl-project-root> && bash tools/regen_chapters.sh"
```

## FXPAK Pro Hardware

### fxpak_push.py

Pushes the built ROM to FXPAK Pro via QUsb2Snes websocket (localhost:23074) and boots it. Requires QUsb2Snes running and FXPAK connected via USB.

```bash
python tools/fxpak_push.py
```

### fxpak_debug.py

Reads SNES memory via QUsb2Snes for live debugging and crash analysis. Features include OOP stack dump (all 48 object slots), WRAM allocation tables, exception state readout, fingerprint mismatch diagnostics, and memory region inspection.

```bash
python tools/fxpak_debug.py
```

### fxpak_crash_dump.py

Quick WRAM capture from FXPAK for post-crash analysis. Dumps key memory regions (exception state, OOP stack, input registers) immediately after a crash.

```bash
python tools/fxpak_crash_dump.py
```

## Testing & Automation

### mesen_mcp_server.py

FastMCP-based automation server for Mesen 2 emulator. Provides tools for:
- `lookup_symbol` / `lookup_symbols` — auto-calculates `$C0xxxx` Mesen addresses from `.sym` file
- `build_rom` — trigger WSL build from Windows
- `generate_test` — generate playthrough test for a specific scene
- `run_test` — execute a Mesen Lua test script
- `run_lua_snippet` — run arbitrary Lua in Mesen testrunner mode
- `take_screenshot` — capture emulator screen

Configured in `.mcp.json`. Runs on Windows Python, delegates to WSL for builds and test generation.

### test_chapter_extraction.sh / .bat

Tests extraction of a single chapter to verify video/audio timing alignment before running the full pipeline.

## Video Source Processing

### generate_ld_frame_table.py

Generates `chapter_ld_frames.inc` ROM lookup table mapping chapter IDs to laserdisc start frames by scanning XML and `chapter.id.*` files.

### refresh_frames.sh

Copies extracted video frames from `data/chapters/` subdirectories to `data/videos/frames/` for preservation across `make clean` builds.

## Development Utilities

| Tool | Purpose |
| --- | --- |
| `find_dupes.py` | Find duplicate CLASS_NOEXPORT macros in macros.inc |
| `find_long_paths.py` | Find paths > 60 chars in chapter.include (Windows limit awareness) |
| `rename_long_paths.py` | Rename chapter files to fit within path length limits |
| `deduplicate_chapters.py` | Remove duplicate .include lines from chapter.include |
| `clean_macros.py` | Remove duplicate macro definitions from macros.inc |
| `fix_macros.py` | Fix macros.inc guard structure |
| `fix_macros_final.py` | Add missing helper macros (EVENT_ACTION_PRIMARY, etc.) |
| `create_missing_headers.py` | Create missing .h headers for Event .65816 files |
| `compare_anim.py` | Compare animation file headers between two .sp files |
| `cleanup_git_tracking.sh` | Remove build artifacts from git tracking |
| `revert_wladx.sh` | Downgrade WLA-DX to 9.3 (project requirement) |

## Bundled Binaries

### superfamiconv/

Fast C++ SNES graphics converter for tiles, palettes, and tilemaps. Optional converter for static graphics. Pre-built Linux binary included.

### snesbrr-2006-12-13/

BRR encoder/decoder for SNES audio samples with loop handling. Ships Windows `snesbrr.exe`; build from `src/` on Linux.

### wla-dx-9.5-svn/

WLA-DX 9.3 macro assembler/linker for 65816 and SPC700. Pre-built binaries included.

**Important:** Despite the directory name `9.5-svn`, the actual version is **9.3**. Version 9.4+ breaks the build.

## Other Tools

These tools are legacy, one-time-use, or optional:

- `animationWriter.py` — default animation writer
- `gracon.py` — default graphics converter
- `mod2snes.py` — MOD to SPC conversion (bypassed by MSU-1 audio)
- `debugLog.py` — recursive data structure logging helper
- `userOptions.py` — lightweight CLI option parser for legacy tools
- `create_template.py` — legacy chapter handler template generator
- `exporter.py` — generic export helper
- `gimp-batch-convert-indexed.scm` — optional GIMP palette conversion
- `jpeg_to_png.py` — one-time JPEG to PNG conversion

## Platform Notes

- Python tooling requires **Python 3.10+** with Pillow and NumPy (`pip install -r requirements.txt`)
- Build tools run under **WSL** (Ubuntu); FXPAK tools run on **Windows Python**
- `mesen_mcp_server.py` runs on Windows Python, delegates WSL for builds
- Audio scripts use the standard library (`wave`); no external encoders required
