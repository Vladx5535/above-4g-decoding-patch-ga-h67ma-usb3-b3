---
name: debug-pci-allocation
description: Diagnose where the Award BIOS of the GA-H67MA-USB3-B3 placed PCI bridge windows and BARs (V100 not booting, black screen, DISK BOOT FAILURE, "no space" in dmesg). Covers live checks from Linux sysfs, the on-screen diag build, the allocator model and the awardext code map.
---

# Debug PCI resource allocation

Measure first, patch second. Every fix in this project came from real register values, not from guesses.

## 1. If Linux boots: read sysfs (no root needed)
- Bridge windows: `od -An -tx4 -j 0x20 -N 16 /sys/bus/pci/devices/0000:00:01.0/config` gives
  20h MEM, 24h PREF low, 28h PREF base upper, 2Ch PREF limit upper. Do the same for `00:1c.*`.
  - 24h low nibble `1` means the bridge supports 64-bit windows.
  - Address = `(upper << 32) | ((24h & 0xFFF0) << 16)` for the base and `| 0xFFFFF` on the limit.
- BARs: `head -6 /sys/bus/pci/devices/<dev>/resource`. Lists everything: `lspci -tv`, `nvidia-smi`.
- Good state: V100 BAR1 at `0xC00000000` or `0x800000000`, BAR3 below 4 GiB, no `no space for` in `dmesg`.
- Config space above 0x40 (for example TOLUD at `00:00.0` 0xBC) needs root.

## 2. If it does not boot: on-screen diag build
- `python build_patch.py <stock> out/diag.f8 diag`, then flash it (see the `flash-h67-bios` skill).
- With SATA in IDE mode, 20 hex dwords appear at "Loading Operating System" and the BIOS waits for a key. Order:
  `D0:54 A8 AC BC | D1:04 18 1C 20 24 28 2C 3C | B1D0:00 04 10 14 18 1C 20 30`.
- To dump other devices (for example the second card behind `00:1C.0` on bus 2), edit the table in `lib/diag.s`:
  entries are `(devfn << 8) | reg | busflag`, where bit0 of the reg selects bus 1, terminated by `0xFFFF`. Rebuild
  `diag.bin` with `as --32` and `objcopy -O binary -j .text`. The code must stay within 130 bytes.
- If the screen goes black before any output (no beep, reboot), the dump is never reached. Use the model (step 3) to
  predict the layout instead.

## 3. Allocator model
`lib/alloc_model.py` reproduces PRE-class placement: top-down, ascending size, window = multiple of the largest child
alignment `G` clipped to the cap, base aligned to `G`. Add a scenario with the devices in question. A window below
the top of RAM (≈16.5 GiB with 16 GB installed) or above 64 GiB is a bug.

## 4. awardext code map (decompressed offsets)
| Offset | What |
|---|---|
| `0x19B9..0x1A05` | per-bus cursor setup (root: `0x19CD..0x19E8`) |
| `0x1BF8`, `0x1C7D/0x1D4C` | bridge recursion; `[bp+2A7h]` push/pop |
| `0x2216..0x22E4` | BAR sizing and class decision (`dl`: bit3 pref, bit2 64-bit; `eax` = size in pages) |
| `0x21F4` | per-class demand sum (`[+24h]` MEM, `[+28h]` PREF, `[+2Ch]` I/O) |
| `0x25F3/0x261C` | postorder; root takes PREF only if `[+4Ch]` bit0 |
| `0x2699` | window quantisation table (cap at +8) |
| `0x278B..0x27C6` | 64-bit bridge probe (P5 makes it run) |
| `0x2A6D`, `0x2B2D`, `0x2B59` | placement, alignment, reserved-range check (root only) |
| `0x2C9C`, `0x2CB9` | bridge window writer (24h/28h/2Ch) |
| `0x351A` | "is this the root bus" |
| `0xC9B1` | "Loading Operating System" routine (diag hook at `0xC9B3`) |

Disassemble with `python tools/dis.py <awardext.rom> <hex off> <hex len>`. Byte-search for `[bp+XXXh]` references
before assuming a flag is set somewhere: the 64-bit probe bug was a flag that nothing ever set.
