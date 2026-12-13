---
name: flash-h67-bios
description: Flash a built GA-H67MA-USB3-B3 BIOS image (from inside Linux with flashrom internal, or with a CH341A programmer) and verify it by read-back. Use when the user asks to flash, reflash, roll back or check what is on the BIOS chip.
---

# Flash and verify the BIOS chip

Flashing is hard to reverse and touches real hardware. Confirm with the user which image will be written before every
write. The chip is a Macronix `MX25L3206E/MX25L3208E` (4 MiB), and the board has DualBIOS (M_BIOS is written).

## From inside Linux (preferred)
Needs root. If you cannot run `sudo`, give the user the exact commands and ask for their output.

1. Probe: `sudo flashrom -p internal -c "MX25L3206E/MX25L3208E"`. It must print `Found Macronix flash chip`.
   `/dev/mem mmap failed` lines for other (large) chip definitions are harmless. If the Macronix chip itself is not
   found, the kernel needs `iomem=relaxed`.
2. Write only the awardext module range. This is valid only when the chip already holds F8, stock or patched:
   ```
   printf '00213000:0021cfff awardext\n' > awardext.layout
   sudo flashrom -p internal -c "MX25L3206E/MX25L3208E" -l awardext.layout -i awardext -N -w <image.f8>
   ```
   It must end with `VERIFIED`. First check that the image differs from the chip's current F8 only inside that
   range. In this project, ACPITBL (`0x21C8EA..`) is the same in every variant after the first; if it changed, widen
   the range to `0x213000:0x21EFFF`.
3. Read back: `sudo flashrom -p internal -c "MX25L3206E/MX25L3208E" -r reads/after.bin`, then `chown` the file to the
   user.
4. Compare `after.bin[0x200000:0x3EC000]` and `after.bin[0x3EF000:]` with the image: they must be identical.
   Differences in `0x1000-0x180FFF` (ME), `0x1FF000` (`$MTR`) and `0x3EC000-0x3EEFFF` (CMOS profiles) are normal
   runtime writes.

## With a CH341A programmer (whole chip)
- `flashrom -p ch341a_spi -c "MX25L3206E/MX25L3208E" -w <image.f8>`, then read back and compare SHA-256.
- If you see `No EEPROM/flash device found`, the clip is loose or the chip is unpowered. Ask the user to reseat the
  clip and briefly switch the PSU on and off without starting the PC, then retry. Do not write while reads are
  inconsistent: take two reads and compare them first.

## Rollback
- Keep a known-good image, for example the one-card P5 build or stock F8. Reflashing it uses the same commands.
- If M_BIOS does not start, DualBIOS restores it from the backup chip (stock F8). The V100s then fail to boot until
  the patch is reflashed.
- A BIOS change only takes effect after a reboot. Remind the user not to reboot into a configuration the chip cannot
  handle, for example two cards with a one-card image on the chip.
