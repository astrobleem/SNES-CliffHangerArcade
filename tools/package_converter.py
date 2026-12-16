#!/usr/bin/env python3
"""Bundle a built ROM and the converter, excluding all local media and caches."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from paths import PROJECT_ROOT as ROOT


def package():
    rom = ROOT / 'distribution' / 'CliffHangerArcade.sfc'
    data = rom.read_bytes()
    if (len(data) != 0x100000 or data[0xffc0:0xffd5] != b'CLIFF HANGER ARCADE  '
            or int.from_bytes(data[0xffde:0xffe0], 'little') != sum(data) & 0xffff):
        raise ValueError('Build the Cliff Hanger ROM before packaging')
    events = sorted((ROOT / 'data/events').glob('*.xml'))
    ids = sorted((ROOT / 'data/chapters').glob('*/chapter.id.*'))
    if (len(events) != 265 or [p.parent.name for p in ids] != [p.stem for p in events]
            or [int(p.suffix[1:]) for p in ids] != list(range(265))):
        raise ValueError('Mismatched chapter tables. Rebuild the ROM and retry.')
    files = [
        'README.md', 'BUILD.md', 'NEXT_STEPS.md', 'LICENSE', 'requirements.txt',
        'project.conf.example', 'data/sounds/loud_thunder.wav', 'distribution/README.md',
        'converter/GenerateMSUData.bat', 'converter/gui.py', 'converter/preview.py',
        'converter/segments.py', 'tools/generate_msu_data_cliff.py', 'tools/paths.py',
        'tools/lua_scene_exporter_cliff.py', 'tools/xmlsceneparser.py',
        'tools/msu1blockwriter.py', 'tools/tiledpalettequant.py', 'tools/userOptions.py',
        'tools/convert_roar_pcm.py', 'tools/verify_msu.py', 'tools/generate_manifest.py',
    ]
    path = ROOT / 'distribution' / 'CliffHangerArcade-Converter.zip'
    with ZipFile(path, 'w', compression=ZIP_DEFLATED, compresslevel=9) as bundle:
        bundle.write(ROOT / 'converter/START-HERE.txt', 'START-HERE.txt')
        for name in files:
            bundle.write(ROOT / name, name)
        for item in [rom, *events, *ids]:
            bundle.write(item, item.relative_to(ROOT))
    print(path)


if __name__ == '__main__':
    package()
