"""TEST ORACLE / HOST_MODEL fixture, never a capture or device identity.
Vendor layout: OGKM 580.173.02 ctrl2080internal.h:408-426, rpc.c GSP_RM_CONTROL.
SM/class/UUID/PCI fields are deliberately modeled inputs, not measured hardware.
WolframLanguageEvaluator: {8*58*8,40+8*58*8,80+40+12*8+4,1024*4096}
 -> {3712,3752,220,4194304}.
"""
import struct
from pathlib import Path

def fixture():
    b=bytearray(4352);b[:11]=b'HOST_MODEL\n'
    struct.pack_into('<I',b,16,1) # card.valid
    struct.pack_into('<HHI',b,28,0x10de,0x2e12,1)
    struct.pack_into('<IIIIIIII',b,88,1,0,0,0,0,1,0,0xffffffff)
    struct.pack_into('<IIII',b,120,3,0xcec0,0xc96f,0xc661)
    b[136:152]=b'HOST_MODEL_UUID1'
    f=bytearray(4096)
    struct.pack_into('<IIIIIIIIIII',f,36,0,1,0,50331648,1129337430,3784,76,0,0,0,0)
    struct.pack_into('<IIIIII',f,80,0,0,0x20800a2a,0,3712,0)
    for engine in range(8):
        for index in range(58):
            struct.pack_into('<II',f,120+(engine*58+index)*8,index,0xc01 if index==12 else 0)
    words=struct.unpack('<958I',f[:3832])
    check=0
    for word in words:check^=word
    struct.pack_into('<I',f,32,check)
    b[256:]=f
    return bytes(b)

if __name__=='__main__':
    import sys
    Path(sys.argv[1]).write_bytes(fixture())
