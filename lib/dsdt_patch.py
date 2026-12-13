"""Insert a QWordMemory producer window [WIN_MIN, WIN_MAX] into \\_SB.PCI0._CRS BUF0 of the F8 DSDT."""
import struct

DSDT_OFF = 0x2BF          # DSDT offset inside ACPITBL.BIN
WIN_MIN = 0x0000000800000000   # 32 GiB
WIN_MAX = 0x0000000FFFFFFFFF   # 64 GiB - 1 (Sandy Bridge MAXPHYADDR = 36)

# offsets relative to DSDT start (verified against the F8 bytes below)
SCOPE_SB = 0x5C8          # 10 8E 3B 04 '\_SB_'
DEV_PCI0 = 0x5EC          # 5B 82 85 FB 03 'PCI0'
MTH_CRS = 0x678           # 14 45 0E '_CRS'
BUF0 = 0x685              # 11 46 0A 0A A2 ...
ENDTAG = 0x72A            # 79 00


def pkglen_decode(b, off):
    lead = b[off]
    nbytes = lead >> 6
    if nbytes == 0:
        return lead & 0x3F, 1
    v = lead & 0x0F
    for i in range(nbytes):
        v |= b[off + 1 + i] << (4 + 8 * i)
    return v, nbytes + 1


def pkglen_encode(v, nbytes):
    if nbytes == 1:
        assert v < 0x40
        return bytes([v])
    assert v < (1 << (4 + 8 * (nbytes - 1)))
    out = [((nbytes - 1) << 6) | (v & 0x0F)]
    v >>= 4
    for _ in range(nbytes - 1):
        out.append(v & 0xFF); v >>= 8
    return bytes(out)


def qword_mem(mn, mx):
    ln = mx - mn + 1
    body = bytes([0x00,   # resource type: memory
                  0x0C,   # general flags: MinFixed, MaxFixed, PosDecode, Producer
                  0x03])  # type flags: Cacheable, ReadWrite  (same as the existing DWordMemory items)
    body += struct.pack('<QQQQQ', 0, mn, mx, 0, ln)
    d = bytes([0x8A]) + struct.pack('<H', len(body)) + body
    assert len(d) == 46
    return d


def patch(acpitbl: bytes) -> bytes:
    a = bytearray(acpitbl)
    assert a[DSDT_OFF:DSDT_OFF + 4] == b'DSDT'
    dlen = struct.unpack_from('<I', a, DSDT_OFF + 4)[0]
    assert DSDT_OFF + dlen == len(a), "DSDT must be the last table"
    D = bytearray(a[DSDT_OFF:DSDT_OFF + dlen])
    assert sum(D) & 0xFF == 0
    # sanity: expected opcodes/names at the anchor points
    assert D[SCOPE_SB] == 0x10 and D[SCOPE_SB + 4:SCOPE_SB + 9] == b'\\_SB_'
    assert D[DEV_PCI0:DEV_PCI0 + 2] == b'\x5b\x82' and D[DEV_PCI0 + 5:DEV_PCI0 + 9] == b'PCI0'
    assert D[MTH_CRS] == 0x14 and D[MTH_CRS + 3:MTH_CRS + 7] == b'_CRS'
    assert D[BUF0] == 0x11 and D[BUF0 + 3:BUF0 + 5] == b'\x0a\xa2'
    assert D[ENDTAG:ENDTAG + 2] == b'\x79\x00'
    # containers must enclose the insertion point
    for op_off, plo in [(SCOPE_SB, 1), (DEV_PCI0, 2), (MTH_CRS, 1), (BUF0, 1)]:
        v, n = pkglen_decode(D, op_off + plo)
        assert op_off + plo <= ENDTAG < op_off + plo + v, hex(op_off)
    # no existing QWord already
    buf_data = D[BUF0 + 5:BUF0 + 5 + 0xA2]
    assert b'\x8a\x2b\x00' not in buf_data
    ins = qword_mem(WIN_MIN, WIN_MAX)
    k = len(ins)
    # grow each enclosing PkgLength by k, keeping the same encoding width
    for op_off, plo in [(SCOPE_SB, 1), (DEV_PCI0, 2), (MTH_CRS, 1), (BUF0, 1)]:
        v, n = pkglen_decode(D, op_off + plo)
        D[op_off + plo:op_off + plo + n] = pkglen_encode(v + k, n)
    # buffer size byte (BytePrefix 0A A2)
    assert D[BUF0 + 4] + k <= 0xFF
    D[BUF0 + 4] += k
    D[ENDTAG:ENDTAG] = ins
    # header length + checksum
    struct.pack_into('<I', D, 4, len(D))
    D[9] = 0
    D[9] = (-sum(D)) & 0xFF
    assert sum(D) & 0xFF == 0
    return bytes(a[:DSDT_OFF]) + bytes(D)
