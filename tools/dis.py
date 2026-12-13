import sys, capstone
f=sys.argv[1]; a=int(sys.argv[2],16); n=int(sys.argv[3],16)
d=open(f,'rb').read()
md=capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_16); md.skipdata=True
for i in md.disasm(d[a:a+n], a):
    print(f"{i.address:05X}: {i.bytes.hex():<20} {i.mnemonic} {i.op_str}")
