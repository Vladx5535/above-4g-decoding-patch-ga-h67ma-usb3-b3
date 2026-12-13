---
name: build-v100-bios
description: Build and verify the patched GA-H67MA-USB3-B3 Award F8 BIOS image for Tesla V100 (64-bit BARs above 4 GiB). Use when asked to build, rebuild, change or verify the patch, or to add a new byte patch to awardext.rom or the DSDT.
---

# Build and verify the V100 BIOS image

## Inputs
- Stock image `h7mausb3.f8`, SHA-256 `b683524cc3727b5d12712c5b63b55a348853640397d0acdae6e15a65b9a500e7`.
  `build_patch.py` asserts this hash. Never patch any other file.
- Python with `lhafile` and `capstone` (`pip install -r requirements.txt`), plus `7z` on PATH.

## Steps
1. `python build_patch.py <stock.f8> out/h7mausb3_v100.f8 full`
   - Expected output: two lines `... exact length ..., sum ... via N distance swaps` (awardext slot 0x9400, ACPITBL
     slot 0x1cde) and `written ... 7640f05c165c276b055b556650ee8b7279d33705a82d3cd8d3b6ad59929aac91`.
   - Fitting takes a few minutes. Run it in the background if your harness allows.
2. `python verify_patch.py <stock.f8> out/h7mausb3_v100.f8` must end with `RESULT: ALL PASSED`.
3. `python lib/alloc_model.py`: check that the P6 scenarios print `OK`.

## Adding or changing a patch
- Patches are `(offset, expected_stock_bytes, new_bytes, description)` in `AW_PATCHES` (`build_patch.py`), with
  offsets in the **decompressed** awardext.rom. Old and new must be the same length; module size must not change.
- Disassemble with `python tools/dis.py <awardext.rom> <hex offset> <hex length>` (16-bit). `build_patch.py` writes
  the patched module next to the image as `<out>.awardext.rom`.
- When the diff changes, update the expected diff list and the byte checks in `verify_patch.py`.
- If `lh5fit` reports `could not fit stream into slot`, the new module compresses worse than the slot allows. Make the
  change more compressible: keep bytes identical where possible and prefer NOPs.
- Never move modules or change their compressed size: code refers to absolute module offsets.

## Variants
- `full`: P1–P6, the production image.
- `diag`: full plus a register dump at "Loading Operating System" (see the `debug-pci-allocation` skill). For this
  variant `verify_patch.py` reports one expected FAIL (the awardext diff list).
