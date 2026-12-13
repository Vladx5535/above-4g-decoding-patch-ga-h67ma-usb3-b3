.code16
.intel_syntax noprefix
.org 0
start:                       # placed at awardext 0xC9B3 (after push es / pushaw)
    push ds
    push cs
    pop ds
    pushad
    mov si, offset tbl + 0xC9B3
nxt:
    lodsw
    cmp ax, 0xFFFF
    je done
    movzx eax, ax
    test al, 1
    jz b0
    and al, 0xFC
    or eax, 0x10000
b0:
    or eax, 0x80000000
    mov dx, 0xCF8
    out dx, eax
    mov dl, 0xFC
    in eax, dx
    mov cx, 8
hx:
    rol eax, 4
    push eax
    and al, 0x0F
    cmp al, 10
    sbb al, 0x69
    das
    mov ah, 0x0E
    mov bx, 7
    int 0x10
    pop eax
    loop hx
    mov ax, 0x0E20
    int 0x10
    jmp nxt
done:
    xor ax, ax
    int 0x16
    popad
    pop ds
    jmp start + (0xCA36 - 0xC9B3)
tbl:
    # (devfn<<8)|reg|bus
    .word 0x0054, 0x00A8, 0x00AC, 0x00BC
    .word 0x0804, 0x0818, 0x081C, 0x0820, 0x0824, 0x0828, 0x082C, 0x083C
    .word 0x0001, 0x0005, 0x0011, 0x0015, 0x0019, 0x001D, 0x0021, 0x0031
    .word 0xFFFF
end:
