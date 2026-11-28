"""Check native Armenian choices against actual font cmap tables, never CSS fallbacks."""
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]

def codepoints(path):
    data = path.read_bytes()
    u16 = lambda offset: struct.unpack_from('>H', data, offset)[0]
    u32 = lambda offset: struct.unpack_from('>I', data, offset)[0]
    tables = {data[12+i*16:16+i*16].decode('ascii'): u32(20+i*16) for i in range(u16(4))}
    cmap = tables['cmap']
    result = set()
    for index in range(u16(cmap+2)):
        record = cmap + 4 + index * 8
        platform, encoding = u16(record), u16(record+2)
        if platform != 0 and not (platform == 3 and encoding in (1, 10)): continue
        offset = cmap + u32(record+4)
        if u16(offset) == 4:
            count = u16(offset+6) // 2
            ends = offset+14; starts = ends+count*2+2; deltas = starts+count*2; ranges = deltas+count*2
            for segment in range(count):
                for point in range(u16(starts+segment*2), u16(ends+segment*2)+1):
                    distance = u16(ranges+segment*2)
                    if distance:
                        glyph = u16(ranges+segment*2+distance+2*(point-u16(starts+segment*2)))
                        if glyph: glyph = (glyph+u16(deltas+segment*2)) & 0xffff
                    else: glyph = (point+u16(deltas+segment*2)) & 0xffff
                    if glyph: result.add(point)
        elif u16(offset) == 12:
            for group in range(u32(offset+12)):
                start, end, glyph = struct.unpack_from('>III', data, offset+16+group*12)
                result.update(range(start if glyph else start+1, end+1))
    return result

class ArmenianCoverage(unittest.TestCase):
    def test_native_families_have_armenian_letters(self):
        alphabet = set(range(0x531,0x557)) | set(range(0x561,0x587)) | {0x587,0x589,0x55b,0x55e}
        patterns = ['NotoSansArmenian.ttf','NotoSerifArmenian.ttf','Mardoto-*.ttf','DejaVuSansMono*.ttf','Handjet.ttf','TT2020StyleE-Regular.ttf','Webstart-*.ttf','Kelvinch-*.otf','Bainsley_*.otf','OpenGOSTtypeB-Regular.ttf','Tiny5Duo*.ttf','NotoSansArmenian-Condensed*.ttf']
        for pattern in patterns:
            files = list((ROOT/'fonts').glob(pattern))
            self.assertTrue(files, pattern)
            for path in files:
                with self.subTest(font=path.name):
                    missing = alphabet - codepoints(path)
                    self.assertFalse(missing, f'{path.name}: missing '+','.join(hex(p) for p in sorted(missing)))

if __name__ == '__main__': unittest.main()
