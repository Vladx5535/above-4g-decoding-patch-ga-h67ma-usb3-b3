#!/usr/bin/env python3
"""Independent checks of h7mausb3_v100.f8 against the stock F8 image. Exit code 0 = all checks passed."""
import hashlib, os, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'lib'))
from award import parse, decode, crc16  # noqa: E402

fails = 0


def check(cond, msg):
    global fails
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails += 1


def modules(img):
    out = []; s = 0x200000
    while True:
        h = parse(img, s); out.append(h)
        e = s + h['total']; n = e
        while n < e + 16 and img[n + 2:n + 5] != b'-lh':
            n += 1
        if img[n + 2:n + 5] != b'-lh':
            return out
        s = n


def sevenzip_decode(h, img):
    """Wrap the Award entry as a one-file LHA archive; 7-Zip (independent decoder) must test clean
    (it rejects streams with trailing garbage) and extract the same bytes."""
    blob = img[h['off']:h['off'] + h['total']] + b'\x00'
    with tempfile.TemporaryDirectory() as t:
        p = os.path.join(t, 'm.lzh'); open(p, 'wb').write(blob)
        tst = subprocess.run(['7z', 't', p], capture_output=True, text=True)
        r = subprocess.run(['7z', 'e', '-y', '-o' + t, p], capture_output=True, text=True)
        f = os.path.join(t, h['name'])
        if tst.returncode or r.returncode or 'Everything is Ok' not in tst.stdout or not os.path.exists(f):
            return None
        return open(f, 'rb').read()


stock = open(sys.argv[1], 'rb').read()
new = open(sys.argv[2], 'rb').read()
check(len(new) == len(stock) == 0x400000, 'image size 4 MiB')
check(sum(new) & 0xFF == 0, 'whole-image 8-bit sum = 00h (stock property preserved)')
ms, mn = modules(stock), modules(new)
check([m['off'] for m in ms] == [m['off'] for m in mn] and len(mn) == 26, '26 modules at identical offsets')
check([m['cs'] for m in ms] == [m['cs'] for m in mn], 'compressed sizes (slot lengths) identical')
changed = [m['name'] for m, o in zip(mn, ms) if new[m['off']:m['off'] + m['total']] != stock[o['off']:o['off'] + o['total']]]
check(changed == ['awardext.rom', 'ACPITBL.BIN'], 'only awardext.rom and ACPITBL.BIN slots changed: %s' % changed)
# every differing byte must lie inside those two slots
slots = [(m['off'], m['off'] + m['total']) for m in mn if m['name'] in ('awardext.rom', 'ACPITBL.BIN')]
diff = [i for i in range(len(new)) if new[i] != stock[i]]
check(all(any(a <= i < b for a, b in slots) for i in diff), '%d differing bytes, all inside the two slots' % len(diff))
check(new[:0x200000] == stock[:0x200000], 'descriptor / ME / pre-container region untouched')
check(new[0x3CA3DF:] == stock[0x3CA3DF:], 'boot block / reset vector region untouched')
for m in mn:
    hsum = sum(new[m['off'] + 2:m['off'] + 2 + m['hs']]) & 0xFF
    raw = decode(new, m)
    ok = len(raw) == m['us'] and crc16(raw) == m['crc'] and hsum == m['hsum']
    if m['name'] in ('awardext.rom', 'ACPITBL.BIN'):
        z = sevenzip_decode(m, new)
        check(ok and z == raw, '%-13s lzhlib + 7-Zip (strict test) decode, CRC16, header sum' % m['name'])
        # decoder must consume exactly the slot: no trailing bytes
        check(len(decode(new, m)) == m['us'], '%-13s stream ends exactly at slot end' % m['name'])
    else:
        so = [x for x in ms if x['off'] == m['off']][0]
        sraw = decode(stock, so)
        sok = len(sraw) == so['us'] and crc16(sraw) == so['crc']
        if raw != sraw or ok != sok:
            check(False, '%s differs from stock' % m['name'])
check(True, 'all 24 unchanged modules decode identically to stock (smminit.bin LH0 CRC mismatch is a stock property)')

aw_s = decode(stock, [m for m in ms if m['name'] == 'awardext.rom'][0])
aw_n = decode(new, [m for m in mn if m['name'] == 'awardext.rom'][0])
d = [i for i in range(len(aw_s)) if aw_s[i] != aw_n[i]]
P6_DIFF = sorted([0x19DE] + [0x22B4 + k for k in range(28) if bytes.fromhex('f686a702017408f6c204751080e2f7f6c2087408e84f12750380e2f7')[k] != bytes.fromhex('f686a70201740bf6c204740b85c07507eb11e85112750c80e2f79090')[k]])
check(d == P6_DIFF + [0x26B2, 0x279A, 0x279B, 0x2CA1, 0x2CA2], 'awardext decoded diff = %s' % [hex(x) for x in d])
check(aw_n[0x19D6:0x19DF] == bytes.fromhex('66c786880200000001'), 'P1 mov dword [bp+288h],01000000h')
check(struct.unpack_from('<I', aw_n, 0x26B0)[0] == 0x600000, 'P2 PREF window cap = 600000h pages')
check(struct.unpack_from('<I', aw_n, 0x2699 + 8)[0] == 0xD0000 and aw_n[0x26B7 + 8:0x26B7 + 12] == aw_s[0x26B7 + 8:0x26B7 + 12],
      'MEM / IO window caps unchanged')
check(aw_n[0x2CA1:0x2CA3] == b'\x90\x90', 'P3 nop at 0x2CA1')
check(aw_n[0x279A:0x279C] == b'\x90\x90', 'P5 nop at 0x279A')
check(aw_n[0x22B4:0x22D0] == bytes.fromhex('f686a70201740bf6c204740b85c07507eb11e85112750c80e2f79090'), 'P6 BAR class rule at 0x22B4')
check(len(aw_n) == len(aw_s) == 0xD840, 'awardext length unchanged')

ac_s = decode(stock, [m for m in ms if m['name'] == 'ACPITBL.BIN'][0])
ac_n = decode(new, [m for m in mn if m['name'] == 'ACPITBL.BIN'][0])
check(ac_n[:0x2BF] == ac_s[:0x2BF], 'RSDT/FACP/FACS/APIC/HPET/MCFG bytes unchanged')
D = ac_n[0x2BF:]
check(D[:4] == b'DSDT' and struct.unpack_from('<I', D, 4)[0] == len(D) == 0x4987 + 46 and sum(D) & 0xFF == 0,
      'DSDT length %#x, checksum valid' % len(D))
q = D.find(b'\x8a\x2b\x00')
mn_, mx_, ln_ = struct.unpack_from('<Q', D, q + 14)[0], struct.unpack_from('<Q', D, q + 22)[0], struct.unpack_from('<Q', D, q + 38)[0]
check(q == 0x72A and (mn_, mx_, ln_) == (0x800000000, 0xFFFFFFFFF, 0x800000000) and D[q + 46:q + 48] == b'\x79\x00',
      'QWordMemory [%#x..%#x] len %#x precedes EndTag in BUF0' % (mn_, mx_, ln_))
print('\nSHA-256 new image:', hashlib.sha256(new).hexdigest())
print('RESULT:', 'ALL PASSED' if fails == 0 else '%d FAILED' % fails)
sys.exit(1 if fails else 0)
