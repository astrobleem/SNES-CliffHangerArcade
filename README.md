# Cliff Hanger Arcade for SNES

An NTSC SNES port built on the Super Dragon’s Lair Arcade and [Super Road Blaster](https://github.com/snesdev0815/SNES-SuperRoadBlaster) engines. The ROM drives an MSU-1 video stream and separate PCM tracks. Supply your own Cliff Hanger video and audio.

## Download the ROM

[**Download CliffHangerArcade.sfc**](https://github.com/astrobleem/SNES-CliffHangerArcade/releases/download/rom-v0.1/CliffHangerArcade.sfc) · [Release notes](https://github.com/astrobleem/SNES-CliffHangerArcade/releases/tag/rom-v0.1)

**Already using the eight-scene conversion from `31b9abb` or its seek fix?** Replace only `CliffHangerArcade.sfc`. Keep your MSU, PCM tracks and saves. Earlier conversions with different clip boundaries still need a one-time rebuild using the current converter.

## Getting started

- With the converter kit, extract the ZIP to a writable folder and run `converter/GenerateMSUData.bat` on Windows or `python3 converter/gui.py` on Linux. Choose your single-segment Daphne framefile and FFmpeg executable on the Generate tab. Leave all scenes selected and click **Generate**.
- From a source checkout, see [BUILD.md](BUILD.md) for the Linux and WSL build, dependencies and automated tests.
- Keep `CliffHangerArcade.sfc`, `CliffHangerArcade.msu` and all numbered `.pcm` files together. Load the ROM from `distribution/` in an MSU-1 capable emulator or on a compatible cartridge.

## Controls

| Input | During play | Menus |
| --- | --- | --- |
| D-pad | Match the arrow | Move the cursor or change a selection |
| A | Hands | Confirm |
| B | Feet | Back |
| Start | Pause or resume | Spend a credit to continue |
| Select | Insert a credit, including while paused | Insert a credit |

Watch the strip above the movie for the room, lives, score and next move. Match the D-pad arrow, press **A** for the hand or **B** for the boot. Alternate inputs still work where the arcade game accepts them. The bars shrink toward the center as time runs out. **GOOD** and **MISS** show the result.

Arcade starts with six attempts. A correct press clears the prompt and lets the footage continue to the cut. The wrong moves listed in the game data fail immediately. Unrelated buttons are ignored. A missed prompt fails when its input window closes. A continue restores six attempts at the saved checkpoint and keeps the score.

Each correct decision earns 5,000 points and each completed scene earns 10,000. The 194 decisions and eight scenes total 1,050,000 points on a perfect run. Qualifying scores go to the five-entry SRAM leaderboard.

## Scene Select

Open **Options → Scene Select**. Use Left or Right to choose a scene and A to start. Play continues in order from that scene. After a minute of inactivity the title menu demonstrates Casino Heist, shows High Scores, and returns to the menu. Press any button to leave the demo.

| # | Scene | Prompts |
| --- | --- | ---: |
| 1 | Casino Heist | 10 |
| 2 | The Getaway | 24 |
| 3 | Rooftops | 30 |
| 4 | Highway | 40 |
| 5 | The Castle Battle | 9 |
| 6 | Finale | 9 |
| 7 | Finale II | 26 |
| 8 | Ending | 46 |

## Playback and verification

The converter scales video to 256×160 at 24000/1001 fps. Each frame can use eight palettes and 512 unique 8×8 patterns. Palette fitting and tile reduction use the source colors, including the palette and flip flags of each displayed tile. Dithering is off by default. The ROM streams sequential frames and presents a new buffer after the palette transfer.

The test suite covers all eight scenes with synthetic video and audio. It checks each displayed prompt, alternative moves, deaths, credits, continues, pause and the ending in Snes9x. See [the remaining hardware checks](NEXT_STEPS.md) for what still needs a real disc capture and cartridge.

## Credits

The 65816 and SPC700 engine descends from Super Road Blaster by d4s. The timing source in [data/game.lua](data/game.lua) derives from [DirkSimple](https://github.com/icculus/DirkSimple). The tile palette optimizer is based on [tiledpalettequant](https://github.com/rilden/tiledpalettequant). See [LICENSE](LICENSE) and the notices in the source tree. The laserdisc video and audio are excluded.
