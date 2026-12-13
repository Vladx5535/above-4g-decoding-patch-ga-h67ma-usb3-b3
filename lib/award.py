import io, struct, lzhlib
from lhafile.lhafile import LhaInfo
def crc16(data, crc=0):
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc
def parse(d, s):
    hs=d[s]; hsum=d[s+1]; meth=d[s+2:s+7].decode('latin1')
    cs,us=struct.unpack_from('<II',d,s+7)
    nl=d[s+21]; name=d[s+22:s+22+nl].decode('latin1')
    crc=struct.unpack_from('<H',d,s+22+nl)[0]
    return dict(off=s,hs=hs,hsum=hsum,meth=meth,cs=cs,us=us,name=name,crc=crc,total=hs+2+cs,
                data_off=s+hs+2, ext=d[s+24+nl:s+hs+2])
def decode(d,h):
    data=d[h['data_off']:h['data_off']+h['cs']]
    if h['meth']=='-lh0-': return data[:h['us']]
    info=LhaInfo(); info.file_size=h['us']; info.compress_type=h['meth'].encode('latin1'); info.CRC=h['crc']
    fout=io.BytesIO(); sess=lzhlib.LZHDecodeSession(io.BytesIO(data),fout,info)
    while not sess.do_next(): pass
    return fout.getvalue()
def walk(d, s=0x200000):
    out=[]
    while s < len(d) and d[s+2:s+5]==b'-lh':
        h=parse(d,s); out.append(h); s+=h['total']
    return out, s
