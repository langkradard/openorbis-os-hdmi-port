import zlib, struct, pathlib, ast
import build_universal_hdmi_iso as u, build_hdmi_mirror_iso as b

iso = pathlib.Path('OpenOrbis-OS-Universal-HDMI-v5.iso')
with iso.open('rb') as f:
    f.seek(2877 * 2048)
    print(f.read(1291).decode()[:260], '...\n')
    f.seek(180550 + 10)
    sz = struct.unpack('<I', f.read(4))[0]
    f.seek(691874 * 2048)
    d = f.read(sz)
_, end = b.cpio_entries(d)
off = (end + 511) & ~511
m = zlib.decompressobj(31).decompress(d[off:])
ents, _ = u.parse_full(m)
e = {n: x for _, n, x in ents}
print(e['scripts/init-top/ORDER'].decode())
print(e['scripts/live-bottom/ORDER'])
hook = e['scripts/live-bottom/99-openorbis-video-mirror'].decode()
tag = "<<'OPENORBIS_MIRROR_SCRIPT'\n"
s = hook.split(tag, 1)[1].split('\nOPENORBIS_MIRROR_SCRIPT', 1)[0]
ast.parse(s)
print('embedded mirror script parses OK, bytes', len(s))
print('gpu conf copied to live root:', 'ps4os-gpu.conf' in hook)
print('GPU script bytes', len(e['scripts/init-top/00-openorbis-gpu']))
print('entries', len(ents), '| hardlink entries', sum(1 for fl, n, x in ents if fl[4] > 1))

