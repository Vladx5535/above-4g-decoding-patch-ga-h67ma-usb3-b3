# Above 4G Decoding patch for Gigabyte GA-H67MA-USB3-B3 (Award BIOS F8)

The stock BIOS of this 2011 board has no "Above 4G Decoding" option. This patch adds the behaviour: the BIOS places
large 64-bit PCI BARs above 4 GiB (inside the CPU's 36-bit, 64 GiB address space) and declares that window to the OS
in ACPI `_CRS`. There is no setup toggle; it is always on.

It was made for **NVIDIA Tesla V100 16 GB** cards (SXM2 on PCIe adapters, or PCIe), which need a 16 GiB BAR. With the
patch the board boots with one or two of them. With the stock BIOS it cannot boot with even one.

Result on real hardware (i7-3770, 16 GB DDR3, CachyOS):

```
$ nvidia-smi --query-gpu=index,name,memory.total,pci.bus_id --format=csv
0, Tesla V100-SXM2-16GB, 16384 MiB, 00000000:01:00.0
1, Tesla V100-SXM2-16GB, 16384 MiB, 00000000:02:00.0
```

Patch bytes and root causes are in [PATCH_DETAILS.md](PATCH_DETAILS.md).

---

## The story

I had an old H67 board and two Tesla V100 SXM2 cards on PCIe adapters. Without the cards everything worked.
With a single V100 the stock BIOS printed `DISK BOOT FAILURE` and could not boot from either the disk or a USB stick.

A V100 needs a 16 GiB window for BAR1. That does not fit in the 32-bit address space (all of it is 4 GiB), and this
board's BIOS has no "Above 4G Decoding". The usual forum answer is "buy another board". I took the other road and
started taking the BIOS apart.

**Reverse engineering.** First came about a hundred iterations of picking apart the Award container: the LH5 modules,
the `awardext.rom` module that holds the PCI allocator, and the ACPI tables. It turned out the allocator is designed to
handle 64-bit windows, but:
- its cursor for them starts at zero, which means 16 TiB, far outside a 36-bit CPU;
- the bridge window is capped at 3.25 GiB;
- the DSDT declares no window above 4 GiB.

The first four changes (P1–P4) fixed those.

**Building the image.** Modules cannot move, because code refers to their absolute offsets. So each new compressed
stream must take **exactly** as many bytes as the old one and keep the image's 8-bit checksum. That required a custom
LH5 encoder:
- optimal parsing;
- package-merge Huffman;
- exact length fitting;
- checksum fitting by swapping equivalent match distances.

Every image is checked by two independent decompressors (`lhafile` and 7-Zip in strict mode).

**First flash: a miss.** I flashed the main chip (M_BIOS) with a CH341A programmer; DualBIOS was the safety net.
Without a V100 the board booted. With one it hung right after `Loading Operating System ...`.

**Debugging.** Rather than keep guessing, I built a debug BIOS. 130 bytes put in place of the DMI pool update print
20 PCI config registers just before the OS loads (`lib/diag.s`). One photo of the screen told the whole story:
the bridge window and BAR1 sat at `0xFF8_0000_0000`, about 16 TiB. P1 had not taken effect at all.

The cause was in the code. The "does this bridge support 64-bit" probe only runs if a flag is already set, and only the
probe itself sets that flag. In the stock BIOS this is **dead code**. Without the flag, the root bus puts the bridge's
prefetchable demand into the 32-bit class, and with 16 GiB the address wraps around. In the stock BIOS the same thing
produced a window at `[0, 3.25 GiB)` on top of RAM, which is why it said `DISK BOOT FAILURE`. Two bytes (P5) brought
the probe back to life. Linux booted and `nvidia-smi` saw the card.

**The second card.** With two V100s the board showed a black screen with no beep and rebooted. The allocator model
showed the problem:
- each window was 24 GiB, aligned to 16 GiB, and the second one did not fit below 64 GiB;
- in the model it landed at `[0, 24 GiB)`, on top of all of RAM;
- the cause was the small 32 MiB BAR3, which lived in the same window as the big BAR.

P6 (28 bytes) moves 64-bit prefetchable BARs smaller than 256 MiB below 4 GiB. Each card's window became exactly
16 GiB, and both cards landed at `[48, 64)` and `[32, 48)` GiB. The register dump on hardware matched the model
exactly.

The last flashes were done from inside Linux (`flashrom -p internal`), rewriting only the 40 KiB of the module.

This was done together with the AI agent [Claude Code](https://claude.com/claude-code). The `.claude/skills/`
directory contains skills an agent can use to repeat the build, the checks, the flashing and the debugging.

---

## Requirements

- A **GA-H67MA-USB3-B3 rev 1.0** board and the **stock F8 BIOS** (`h7mausb3.f8`, SHA-256 `b683524c…a500e7`) from
  Gigabyte. The builder refuses any other file.
- A Sandy Bridge or Ivy Bridge CPU (36-bit addressing, 64 GiB).
- **No more than 24 GB of RAM.** The V100 windows start at 32 GiB, and RAM must end below them.
- A 64-bit OS. Tested on Linux with the NVIDIA **580** driver branch, the last one that supports Volta.
- Python 3, `pip install -r requirements.txt`, and `7z` (p7zip) for verification.

## Build and verify

```
python build_patch.py  h7mausb3.f8 out/h7mausb3_v100.f8          # P1–P6
python verify_patch.py h7mausb3.f8 out/h7mausb3_v100.f8          # must end with RESULT: ALL PASSED
python lib/alloc_model.py                                        # model of the window layout
```

The repository ships no ready-made images, because they contain Gigabyte's code. The build from the stock file is
deterministic. Expected SHA-256 of the result:
`7640f05c165c276b055b556650ee8b7279d33705a82d3cd8d3b6ad59929aac91`.

`python build_patch.py h7mausb3.f8 out/diag.f8 diag` builds the debug variant. Before the OS loads it prints 20 config
dwords and waits for a key; the register order is listed in `lib/diag.s`. `verify_patch.py` reports one expected
FAIL on it (the awardext diff list).

## Flashing

**From inside Linux.** The flash chip on this board is not write-protected. Only the awardext range is written:

```
printf '00213000:0021cfff awardext\n' > awardext.layout
sudo flashrom -p internal -c "MX25L3206E/MX25L3208E" -l awardext.layout -i awardext -N -w out/h7mausb3_v100.f8
```

This partial write only works if the chip already holds F8, stock or patched: outside that range the image is
identical to stock. If the board runs a different BIOS version, flash the **whole** image (no `-l/-i/-N`) or use a
programmer.

Kernels built with `CONFIG_IO_STRICT_DEVMEM` print `/dev/mem mmap failed` while flashrom probes large chip
definitions. That is harmless as long as the MX25L3206E itself is found. If it is not found, add the kernel parameter
`iomem=relaxed`.

**With a CH341A programmer** on M_BIOS:
```
flashrom -p ch341a_spi -c "MX25L3206E/MX25L3208E" -w out/h7mausb3_v100.f8
```
If the chip is not detected, briefly switch the PSU on and off (without powering on the PC).

**Rollback.** DualBIOS restores M_BIOS from the backup chip (stock F8) if the main one fails to start. After such a
recovery the V100s will not boot again until the patch is reflashed.

## Checking from Linux (no root needed)

```
for d in /sys/bus/pci/devices/*; do grep -q 0x10de $d/vendor && { echo $d; head -4 $d/resource; }; done
```

Expected:
- the first card's BAR1 is `0x0000000c00000000-0x0000000fffffffff`;
- the second card's BAR1 is `0x0000000800000000-0x0000000bffffffff`;
- both BAR3s are below `0x100000000`;
- `dmesg` has no `no space for` messages.

## Limitations

- RAM ≤ 24 GB.
- At most two devices with a 64-bit BAR ≥ 256 MiB. A third GPU would push the windows down into RAM.
- Tested only on rev 1.0 with F8. The builder rejects other revisions and BIOS versions.
- No Secure Boot or UEFI: this is a legacy Award BIOS. Install Linux in BIOS mode with GRUB.

## Layout

| File | Purpose |
|---|---|
| `build_patch.py` | builds the image: patches awardext and the DSDT, recompresses modules exactly into their slots |
| `verify_patch.py` | independent check of the image against stock |
| `lib/award.py` | Award container parsing, decompression, CRC16 |
| `lib/lh5enc.py`, `lib/lh5fit.py` | LH5 encoder, exact length and checksum fitting |
| `lib/dsdt_patch.py` | inserts a `QWordMemory` window into `\_SB.PCI0._CRS` |
| `lib/alloc_model.py` | model of how 64-bit windows are placed |
| `lib/diag.s`, `lib/diag.bin` | debug register dump (GNU as, 16-bit) |
| `tools/dis.py` | 16-bit disassembler (capstone) |
| `PATCH_DETAILS.md` | every change: offsets, bytes, rationale |
| `.claude/skills/` | skills for AI agents |

## License

Scripts: MIT (see `LICENSE`). Gigabyte/Award firmware is not included and not covered by it.

## Warning

Flashing a BIOS can leave the board unbootable. You do this at your own risk. Keep a programmer at hand or make sure
DualBIOS works.
