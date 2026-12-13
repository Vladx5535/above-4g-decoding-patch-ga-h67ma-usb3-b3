#!/usr/bin/env python3
"""Build the V100 image from the stock GA-H67MA-USB3-B3 F8 image.

Usage: build_patch.py <stock h7mausb3.f8> <out.f8> [full|diag]

Changes (all other bytes of the 4 MiB image are left identical):
  awardext.rom (Award PCI allocator, decoded offsets)
    P1  0x19DB  dd 00000000 -> 01000000   root PRE (64-bit prefetchable) cursor = 64 GiB (2^36, Sandy/Ivy MAXPHYADDR)
    P2  0x26B0  dd 000D0000 -> 00600000   prefetchable bridge-window cap 3.25 GiB -> 24 GiB
    P3  0x2CA1  74 0C       -> 90 90      program type-ACh (64-bit pref) windows via 24h/28h/2Ch writer
    P5  0x279A  74 2F       -> 90 90      run the 64-bit bridge probe (dead code in stock)
    P6  0x22B4  28 bytes                  64-bit pref BARs < 256 MiB -> 32-bit MEM class (fits two V100)
  ACPITBL.BIN / DSDT
    P4  \\_SB.PCI0._CRS BUF0 += QWordMemory [0x8_0000_0000 .. 0xF_FFFF_FFFF] (32..64 GiB)

Module slots keep their exact offsets and compressed sizes; the new LH5 streams fill each slot exactly (no
padding) and keep the stock 8-bit slot sum, so the whole-image byte sum stays 00h.
"""
import hashlib, struct, sys, os

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'lib'))
from award import parse, walk, decode, crc16          # noqa: E402
from lh5fit import fit                                 # noqa: E402
import dsdt_patch                                     # noqa: E402

STOCK_SHA = 'b683524cc3727b5d12712c5b63b55a348853640397d0acdae6e15a65b9a500e7'
AW_SHA = '7389dc8df47f3b108c4436a6636abd6d9f588127eda1c150de47f568f1ead2bf'

AW_PATCHES = [  # (offset, expected stock bytes, new bytes, description)
    (0x19D6, bytes.fromhex('66c7868802' '00000000'), bytes.fromhex('66c7868802' '00000001'),
     'mov dword [bp+288h], 01000000h  ; root PRE cursor = 64 GiB'),
    (0x26A8, bytes.fromhex('2800' '4800' '00010000' '00000d00' '24a8b0'),
             bytes.fromhex('2800' '4800' '00010000' '00006000' '24a8b0'),
     'PREF window table: cap 000D0000h -> 00600000h pages (24 GiB)'),
    (0x2C9C, bytes.fromhex('f686a70201' '740c' 'f6c30f'), bytes.fromhex('f686a70201' '9090' 'f6c30f'),
     'window writer: always take the type-nibble path (AC/A8/B0 -> 24h/28h/2Ch)'),
    (0x2795, bytes.fromhex('f686a70201' '742f' '80a6a702fe'), bytes.fromhex('f686a70201' '9090' '80a6a702fe'),
     'P5 run the 64-bit bridge probe (gate flag is never set otherwise); sets parent [+4C] bit0 so the root '
     'takes child PREF demand into the PRE class (cursor P1) instead of the 32-bit MEM class'),
    # P6 BAR class decision (aw 0x22B4..0x22CF, eax = BAR size in 4K pages, power of two; dl bit3 = pref,
    # bit2 = 64-bit). Behind a 64-bit bridge, a 64-bit pref BAR stays in the PRE class only if it is >= 256 MiB
    # (ax == 0); smaller ones (V100 BAR3 32M, NIC MSI-X BARs) go to the 32-bit MEM class, bit2 kept so the
    # upper dword is still skipped on scan and written as 0. Bridge PREF windows become exactly 16G per V100,
    # so two cards fit at [48G,64G) and [32G,48G). The flag==0 path (root bus demotion) is unchanged.
    #   22B4 test [bp+2A7],1 / jz 22C6 / test dl,4 / jz 22CB / test ax,ax / jnz 22CB / jmp 22D7
    #   22C6 call 351A / jnz 22D7 / 22CB and dl,F7 / nop nop / (22D0 jmp 22D7)
    (0x22B4, bytes.fromhex('f686a70201' '7408' 'f6c204' '7510' '80e2f7' 'f6c208' '7408' 'e84f12' '7503' '80e2f7'),
             bytes.fromhex('f686a70201' '740b' 'f6c204' '740b' '85c0' '7507' 'eb11' 'e85112' '750c' '80e2f7' '9090'),
     'P6 keep only >=256M 64-bit pref BARs in the PRE class'),
]


# Variant 'diag' = full + debug dump. Replaces the DMI-pool part of the 'Loading Operating System' routine
# (aw 0xC9B3..0xCA34, 130 bytes, lib/diag.s) with code that prints 20 PCI config dwords via INT 10h and waits
# for a key:  D0:54 A8 AC BC | D1:04 18 1C 20 24 28 2C 3C | B1D0:00 04 10 14 18 1C 20 30
def _diag_patch(aw):
    new = open(os.path.join(HERE, 'lib', 'diag.bin'), 'rb').read()
    assert len(new) == 130
    return (0xC9B3, aw[0xC9B3:0xC9B3 + 130], new, 'diag dump')


def patch_awardext(aw, variant='full'):
    assert hashlib.sha256(aw).hexdigest() == AW_SHA
    a = bytearray(aw)
    patches = {'full': AW_PATCHES, 'diag': AW_PATCHES + [_diag_patch(aw)]}[variant]
    for off, old, new, _ in patches:
        assert len(old) == len(new)
        assert a[off:off + len(old)] == old, 'stock bytes mismatch at %#x' % off
        a[off:off + len(new)] = new
    return bytes(a)


def rebuild_slot(img, h, new_raw):
    """Re-encode new_raw into the slot of module header h: same offset, same compressed size, no padding,
    and the same 8-bit sum over the whole slot (header + stream)."""
    cs = h['cs']
    s, hs = h['off'], h['hs']
    old_block = img[s:s + 2 + hs + cs]
    hdr = bytearray(old_block[:2 + hs])
    nl = hdr[21]
    struct.pack_into('<I', hdr, 11, len(new_raw))          # original size
    struct.pack_into('<H', hdr, 22 + nl, crc16(new_raw))   # CRC-16 of decoded data
    hdr[1] = sum(hdr[2:2 + hs]) & 0xFF                     # header checksum
    target = (sum(old_block) - sum(hdr)) & 0xFF
    stream = fit(new_raw, cs, target, log=lambda m: print(h['name'] + m))
    blk = bytes(hdr) + stream
    assert len(blk) == len(old_block) and sum(blk) & 0xFF == sum(old_block) & 0xFF
    return blk, len(stream)


def main(src, dst, variant='full'):
    img = open(src, 'rb').read()
    assert hashlib.sha256(img).hexdigest() == STOCK_SHA, 'not the stock F8 image'
    out = bytearray(img)
    by_name = {}
    s = 0x200000
    while True:
        h = parse(img, s); by_name[h['name']] = h
        e = s + h['total']; n = e
        while n < e + 16 and img[n + 2:n + 5] != b'-lh':
            n += 1
        if img[n + 2:n + 5] != b'-lh':
            break
        s = n
    ha, hd = by_name['awardext.rom'], by_name['ACPITBL.BIN']
    aw_new = patch_awardext(decode(img, ha), variant)
    acpi_new = dsdt_patch.patch(decode(img, hd))
    for h, raw in [(ha, aw_new), (hd, acpi_new)]:
        blk, clen = rebuild_slot(img, h, raw)
        out[h['off']:h['off'] + len(blk)] = blk
        print('%-13s slot %#08x cs %#06x  stream %#06x (exact)  raw %#x' % (h['name'], h['off'], h['cs'], clen, len(raw)))
    assert len(out) == len(img) and sum(out) & 0xFF == 0
    open(dst, 'wb').write(out)
    open(dst + '.awardext.rom', 'wb').write(aw_new)
    open(dst + '.ACPITBL.BIN', 'wb').write(acpi_new)
    print('written', dst, hashlib.sha256(out).hexdigest())


if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else 'full')
