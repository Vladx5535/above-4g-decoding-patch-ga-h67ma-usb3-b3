# Patch details

All awardext offsets are in the **decompressed** `awardext.rom` (stock SHA-256 `7389dc8d…`, 0xD840 bytes).
The module runs from segment E000, with allocator state in a `bp`-based structure and per-bus nodes (0x57 bytes each)
at 5000:0000. Sizes and cursors are in 4 KiB pages.

## Allocator in brief

- Three classes, each with its own root cursor, placed top-down (`base = (cursor - size) & -align`), with items sorted
  by ascending size:

  | Class | Cursor | Stock root value |
  |---|---|---|
  | PRE (64-bit prefetchable) | `[bp+288h]` | `0` |
  | MEM (32-bit) | `[bp+28Ch]` | `0xFC000` |
  | I/O | `[bp+290h]` | `0x10000` |

- The root cursors are set at `0x19CD..0x19E8`. Placement is done at `0x2A6D`, BARs are written at `0x2AA2`, bridge
  windows at `0x2C9C/0x2CB9` (24h, 28h, 2Ch).
- BAR class is decided at `0x2216..0x22E4`. `dl` holds the BAR type: bit3 = prefetchable, bit2 = 64-bit, `1` = I/O.
  Demand is summed per class at `0x21F4`.
- Bridge window size comes from the table at `0x2699` (15-byte entries, cap at +8). For the PREF entry the window is
  rounded up in steps of the largest child alignment `G` and clipped to the cap.
- The postorder pass `0x25F3/0x261C` adds a child bus's demand to its parent. On the root bus, PREF demand goes to the
  PRE class **only if the root node's `[+4Ch]` bit0 is set** (`0x263B..0x2647`); otherwise it is added to MEM.

## Root causes

| # | Where | Defect |
|---|---|---|
| 1 | `0x19D6` `mov dword [bp+288h], 0` | Root PRE cursor = 0, i.e. 2^32 pages = 16 TiB. Sandy and Ivy Bridge have MAXPHYADDR = 36 (64 GiB). |
| 2 | `0x26B0` (PREF entry of `0x2699`) | Bridge PREF window capped at `0xD0000` pages = 3.25 GiB. A V100 needs 16 GiB. |
| 3 | `0x2C9C` | Type `ACh` (64-bit pref) windows are written only when `[bp+2A7h]&1`. That flag is push/popped around each bridge (`0x1C7D/0x1D4C`), so it is always 0 at write time. |
| 4 | DSDT `\_SB.PCI0._CRS` | Only the 32-bit window `TLUD..FEBFFFFF` is declared. Linux rejects BIOS assignments above 4 GiB. |
| 5 | `0x2795/0x279A` | The 64-bit bridge probe (`0x27A1..0x27C6`: write `FFFFFFFF` to 24h, compare type nibbles, then set parent `[+4Ch]` bit0 and `[bp+2A7h]` bit0) only runs if `[bp+2A7h]&1` is already set. Nothing else sets that bit, and the root init clears it (`0x18FA`), so the probe is **dead code**. Root `[+4Ch]` stays clear, and V100 PREF demand lands in the 32-bit MEM class (cursor `0xFC000`). Stock: window `[0, 3.25G)` over RAM, giving `DISK BOOT FAILURE`. P1–P4 only: wrap to `0xFF8_0000_0000`, giving a hang after "Loading Operating System". Confirmed with the diag dump. |
| 6 | `0x22B4` (after P5) | Behind a 64-bit bridge every 64-bit pref BAR stays PRE, so a V100 window is BAR1 16G + BAR3 32M. Rounded with `G` = 16G that is 32G, capped to 24G. Two such windows do not fit in `[RAM top, 64G)`; in the model the second one lands at `[0, 24G)`. |

## Changes

| ID | Where | Stock | Patched |
|---|---|---|---|
| P1 | aw `0x19DB` | `00000000` | `01000000`: root PRE cursor = 64 GiB |
| P2 | aw `0x26B0` | `000D0000` | `00600000`: PREF window cap = 24 GiB |
| P3 | aw `0x2CA1` | `74 0C` | `90 90`: AC/A8/B0 windows always go through the 24h/28h/2Ch writer |
| P4 | ACPITBL, DSDT | — | `QWordMemory 0x8_0000_0000–0xF_FFFF_FFFF` added to BUF0 (+46 bytes; PkgLengths of `\_SB`, `PCI0`, `_CRS`, `BUF0` and the DSDT length/checksum updated) |
| P5 | aw `0x279A` | `74 2F` | `90 90`: the 64-bit bridge probe always runs |
| P6 | aw `0x22B4..0x22CF` | see below | 64-bit pref BARs < 256 MiB go to the 32-bit MEM class |

P6, stock:
```
22B4 test byte [bp+2A7h],1 / jz 22C3 / test dl,4 / jnz 22D0 / and dl,F7
22C3 test dl,8 / jz 22D0 / call 351A / jnz 22D0 / and dl,F7
```
P6, patched:
```
22B4 test byte [bp+2A7h],1 / jz 22C6
22BB test dl,4 / jz 22CB            ; 32-bit pref behind 64-bit bridge -> MEM (as stock)
22C0 test ax,ax / jnz 22CB          ; eax = size in pages (power of two): ax != 0  <=>  size < 256 MiB
22C4 jmp 22D7                       ; >= 256 MiB 64-bit pref: stays PRE
22C6 call 351A / jnz 22D7           ; flag clear: non-root keeps its type, root bus is demoted (as stock)
22CB and dl,F7 / nop / nop
```
Bit2 (64-bit) stays set on demoted BARs, so the scanner still skips the upper dword (`0x21E4`) and the writer still
writes it, as 0 (`0x2AA7`).

## Resulting layout (measured)

| | Bridge PREF window | BAR1 16G | BAR3 32M | BAR0 16M |
|---|---|---|---|---|
| V100 #1, PEG `00:01.0` -> `01:00.0` | `0xC_0000_0000-0xF_FFFF_FFFF` | `0xC_0000_0000` | `0xF6000000` | `0xF9000000` |
| V100 #2, PCH `00:1C.0` -> `02:00.0` | `0x8_0000_0000-0xB_FFFF_FFFF` | `0x8_0000_0000` | `0xF2000000` | `0xF5000000` |

The 6-series PCH root ports report 64-bit prefetchable support (type nibble 1), so the second card behind `00:1C.0`
gets a real 64-bit window.

## Image integrity

- Only the awardext and ACPITBL slots change. Offsets and compressed sizes are unchanged; the new LH5 streams fill each
  slot exactly (no padding), and the 8-bit slot sum is kept, so the whole-image sum stays `00h`.
- Descriptor, ME, boot block and reset vector are byte-identical to stock. The other 24 modules are untouched.
- Both changed modules decode with `lhafile` and with 7-Zip (`7z t`), with correct CRC16 and header sums.
- The boot-block decoder (ROM `0x3EB404` fillbuf, `0x3EB527` make_table) is classic LHA. The encoder emits complete
  canonical codes of length ≤ 16.
- ggroup copies ACPI tables by signature and header length (`0x4641/0x4710`), so the larger DSDT is safe.

## Debug variant

`build_patch.py ... diag` replaces aw `0xC9B3..0xCA34`, the DMI pool part of the "Loading Operating System" routine
`0xC9B1`, with `lib/diag.s`. That code prints, via INT 10h, then waits for a key:

```
D0:F0  54 A8 AC BC                    (DEVEN, TOUUD lo/hi, TOLUD)
D1:F0  04 18 1C 20 24 28 2C 3C        (PEG root port)
B1D0   00 04 10 14 18 1C 20 30        (device on bus 1)
```

The table is two bytes per entry: `(devfn << 8) | reg | bus`, terminated by `FFFF`. It only shows up with SATA in IDE
mode, because in AHCI mode the routine is not reached.

## Things found along the way that do not matter

- After every boot the flash differs from the written image in the ME region, at `0x1FF000` (`$MTR` memory training
  cache) and at `0x3EC000` (CMOS setup profiles). These are normal runtime writes.
- aw `0x4087` resets via `CF9h` after an unrelated check of `F000:FEDF`.
