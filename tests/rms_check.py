#!/usr/bin/env python3
"""Host-only fake CUSE acceptance. Python is an independent test oracle, not backend."""
import argparse, hashlib, os, random, socket, struct, subprocess, tempfile
from pathlib import Path
import rme_check as base
from rms_fixture import fixture
ROOT=base.ROOT
class Server(base.Server):
    def ioctl(self,fh,nr,header,params=b'',nested=b'',error=0,raw=False):
        cmd=nr if raw else 0xc0004600|(len(header)<<16)|nr
        out=self.raw(fh,cmd);stages=[header,header+params,header+params+nested]
        for stage in stages:
            if not (len(out)>=16 and struct.unpack_from('<I',out,4)[0]==4):break
            count=struct.unpack_from('<I',out,8)[0]
            assert count in (1,2,3)
            payload=stages[count-1]
            out=self.raw(fh,cmd,payload,error=error if len(payload)==len(stages[-1]) else 0)
            if error and len(payload)==len(stages[-1]):return b''
        assert out[:16]==bytes(16),(nr,out.hex())
        return out[16:]
    def ctrlx(self,fh,cli,obj,cmd,params,nested=b''):
        h=struct.pack('<IIIIQII',cli,obj,cmd,0,0x200000 if params else 0,len(params),0)
        out=self.ioctl(fh,42,h,params,nested)
        return struct.unpack_from('<I',out,28)[0],out[32:32+len(params)],out[32+len(params):]

def wire(n,fields):
    b=bytearray(n)
    for off,fmt,value in fields:struct.pack_into('<'+fmt,b,off,value)
    return bytes(b)
def allocmem(s,fh,cli,dev,obj,size=4096,owner=None,cls=62):
    p=wire(128,[(0,'I',cli if owner is None else owner),(64,'Q',size),(72,'Q',4096),(88,'Q',max(size-1,0))])
    h=struct.pack('<IIIIQII',cli,dev,obj,cls,0x200000,128,0)
    out=s.ioctl(fh,43,h,p);return struct.unpack_from('<I',out,28)[0]
def dma(s,fh,cli,dev,virt,obj,va,n=4096,off=0):
    h=wire(64,[(0,'I',cli),(4,'I',dev),(8,'I',virt),(12,'I',obj),(16,'Q',off),(24,'Q',n),(48,'Q',va)])
    return struct.unpack_from('<I',s.ioctl(fh,87,h),56)[0]
def unmap(s,fh,cli,dev,virt,obj,va,n=4096):
    h=wire(48,[(0,'I',cli),(4,'I',dev),(8,'I',virt),(12,'I',obj),(24,'Q',va),(32,'Q',n)])
    return struct.unpack_from('<I',s.ioctl(fh,88,h),40)[0]
def heap(s,fh,cli,dev):
    out=s.ioctl(fh,74,wire(184,[(0,'I',cli),(4,'I',dev),(8,'I',5)]))
    return struct.unpack_from('<IQQ',out,20)
class Memory:
    def __init__(self):self.objects={};self.dead=set();self.maps={}
    def alloc(self,obj,size,owner):
        if obj in self.dead:return 52
        if owner!=1:return 54
        if not size or size%4096 or size>4194304:return 31
        if sum(self.objects.values())+size>4194304:return 81
        self.objects[obj]=size;self.dead.add(obj);return 0
    def map(self,obj,va,n,off=0):
        if obj not in self.objects:return 51
        if off>self.objects[obj] or n>self.objects[obj]-off or not n or n%4096 or va%4096:return 31
        if any(va<v+length and v<va+n for v,length in self.maps.values()):return 52
        self.maps[obj]=(va,n);return 0
    def free(self,obj):
        if obj not in self.objects:return 51
        self.objects.pop(obj);self.maps.pop(obj,None);return 0

def exercise(binary,red=False):
    s=Server(binary)
    try:
        a=s.open();b=s.open();root=s.alloc(a,0,0,0,65)[1];assert root==1
        dev=s.alloc(a,root,root,100,128)[1];sub=s.alloc(a,root,dev,101,8320)[1]
        assert s.alloc(a,root,dev,102,112,bytes(24))[0]==0
        # Exercise local pages and both USERMODE classes without doorbells.
        assert allocmem(s,a,root,dev,150,cls=64)==0
        for obj,cls in ((151,50017),(152,50785)):
            assert s.alloc(a,root,sub,obj,cls)[0]==0
            h=wire(56,[(0,'I',root),(4,'I',dev),(8,'I',obj),(24,'Q',65536),(48,'I',a)])
            out=s.ioctl(a,78,h);assert struct.unpack_from('<I',out,40)[0]==0
            addr=struct.unpack_from('<Q',out,32)[0]
            assert struct.unpack_from('<I',s.ioctl(a,78,h),40)[0]==52
            u=wire(32,[(0,'I',root),(4,'I',dev),(8,'I',obj),(16,'Q',addr)])
            assert struct.unpack_from('<I',s.ioctl(a,79,u),24)[0]==0
            assert struct.unpack_from('<I',s.ioctl(a,79,u),24)[0]==51
            assert s.free(a,root,sub,obj)==0
        assert s.free(a,root,dev,150)==0
        m=Memory()
        def alloc(obj,size=4096,owner=1):
            expected=m.alloc(obj,size,owner);observed=allocmem(s,a,root,dev,obj,size,owner)
            assert observed==(31 if red else expected),('alloc',obj,size,owner,observed,expected)
        def mapping(obj,va,n=4096,off=0):
            expected=m.map(obj,va,n,off);got=dma(s,a,root,dev,102,obj,va,n,off)
            assert got==expected,('map',obj,va,n,off,got,expected)
        def free(obj):
            expected=m.free(obj);observed=s.free(a,root,dev,obj)
            assert observed==expected,('free',obj,observed,expected)
        alloc(200);alloc(201,8192);alloc(202,4096,2)
        mapping(200,0x100000);mapping(201,0x100000);mapping(201,0x102000,8192)
        assert dma(s,a,root+1,dev,102,200,0x104000)==51
        assert unmap(s,a,root,dev,102,201,0x102000,4096)==31
        assert unmap(s,a,root,dev,102,201,0x102000,8192)==0;m.maps.pop(201)
        assert unmap(s,a,root,dev,102,201,0x102000,8192)==51
        mapping(201,0x102000,8192);free(200);free(200);alloc(200)
        # Cross-open access is refused before a capability import and shared after it.
        assert dma(s,b,root,dev,102,201,0x110000)==51
        s.ioctl(b,201,struct.pack('<I',a),error=-16)
        s.release(b);b=s.open()
        s.ioctl(b,201,struct.pack('<I',0x7ffffffe),error=-9)
        s.ioctl(b,201,struct.pack('<I',a))
        assert dma(s,b,root,dev,102,201,0x110000)==0
        assert unmap(s,a,root,dev,102,201,0x110000)==0
        c=s.open();s.release(c);d=s.open();s.ioctl(d,201,struct.pack('<I',c),error=-9);s.release(d)
        # Local-in-vendor inventory is fixture-derived; GR is a validated static GSP reply.
        card=s.ioctl(a,200,bytes(4608));assert struct.unpack_from('<I',card)[0]==1
        assert s.ctrlx(a,root,root,517,struct.pack('<I',1)+bytes(28))[0]==0
        st,p,n=s.ctrlx(a,root,dev,0x800201,bytes(16));assert st==0 and struct.unpack_from('<I',p)[0]==3
        st,p,n=s.ctrlx(a,root,dev,0x800201,struct.pack('<IIQ',3,0,0x300000),bytes(12));assert st==0 and n==struct.pack('<III',0xcec0,0xc96f,0xc661)
        st,p,n=s.ctrlx(a,root,sub,0x20801201,struct.pack('<IIQQQ',1,0,0x300000,0,0),struct.pack('<II',12,0));assert st==0 and struct.unpack_from('<I',n,4)[0]==0xc01
        gid=wire(268,[(4,'I',2),(8,'I',16)]);st,p,n=s.ctrlx(a,root,sub,0x2080014a,gid);assert st==0 and p[12:28]==b'HOST_MODEL_UUID1'
        ver=s.ioctl(a,210,bytes(72));assert ver[8:].split(b'\0')[0]==b'ogd HOST_MODEL/1'
        for nr in (206,207):assert struct.unpack_from('<I',s.ioctl(a,nr,bytes(16)),12)[0]==86
        # Randomized oracle comparison includes allocation exhaustion and out-of-range maps.
        rng=random.Random(8025)
        for obj in range(210,235):
            size=rng.choice([4096,8192,16384,0,4097,4194304]);alloc(obj,size)
            if obj in m.objects:mapping(obj,0x200000+(obj-210)*0x10000,rng.choice([4096,8192]))
        expected_free=4194304-sum(m.objects.values())
        status,total,left=heap(s,a,root,dev);assert (status,total,left)==(0,4194304,expected_free)
        assert s.free(a,root,root,dev)==0
        assert s.free(a,root,dev,201)==51
        # Cascade reclaims pages and maps, so an exact-full pool allocation succeeds.
        dev2=s.alloc(a,root,root,400,128)[1]
        assert allocmem(s,a,root,dev2,401,4194304)==0
        assert heap(s,a,root,dev2)==(0,4194304,0)
        assert allocmem(s,a,root,dev2,402)==81
        s.release(a)
        assert s.free(b,root,dev2,401)==0 # imported open retains the shared namespace
        s.close()
    except BaseException:s.abort();raise

def uvm_cascade(binary):
    s=Server(binary)
    try:
        a=s.open();u=s.open();cli=s.alloc(a,0,0,0,65)[1]
        dev=s.alloc(a,cli,cli,100,128)[1]
        assert s.alloc(a,cli,dev,102,112,bytes(24))[0]==0
        assert s.alloc(a,cli,dev,103,37105,bytes(56))[0]==0
        uuid=b'HOST_MODEL_UUID1'
        def call(cmd,p,off=16):
            return struct.unpack_from('<I',s.ioctl(u,cmd,p,raw=True),off)[0]
        assert call(805306369,bytes(16),8)==0
        assert call(37,wire(40,[(0,'16s',uuid),(24,'I',0xffffffff)]),36)==0
        assert call(25,wire(32,[(0,'16s',uuid),(16,'I',a),(20,'I',cli),(24,'I',103)]),28)==0
        area=wire(24,[(0,'Q',0x100000),(8,'Q',4096)])
        assert call(73,area)==0
        assert allocmem(s,a,cli,dev,200)==0
        assert dma(s,a,cli,dev,102,200,0x100000)==0
        p=wire(9264,[(0,'Q',0x100000),(8,'Q',4096),(24,'16s',uuid),(9240,'Q',1),(9248,'I',a),(9252,'I',cli),(9256,'I',200)])
        assert call(33,p,9260)==0
        assert s.free(a,cli,dev,200)==0
        got=call(73,area)
        assert got==0,('UVM mapping survived backing free',got)
        assert call(34,area)==0
        assert s.free(a,cli,dev,103)==0
        assert call(73,area)==54
        assert call(38,wire(20,[(0,'16s',uuid)]))==0
        s.close()
    except BaseException:s.abort();raise

MUTANTS=[
 ('ownership','rm/memory.om','if ne rmget b 104 4 get a 0','if false'),
 ('map-overlap','rm/memory.om','if rmmover t k va get a 2','if false'),
 ('range-limit','rm/memory.om','if or gt get a 1 size gt get a 2 sub size get a 1','if false'),
 ('stale-handle','rm/handles.om','if rmseen t cli obj','if false'),
 ('double-free','rm/handles.om','if eq s 64\nret 2','if eq s 64\nret 0'),
 ('cascade-pages','rm/memory.om','put t add add 1024 get t add k 1 p 0','put t add add 1024 get t add k 1 p 1'),
 ('token-forgery','rm/import.om','src = rmclient c rmget b 72 4','src = ulong 0'),
 ('cross-client','rm/handles.om','if eq get t add k 2 cli\nret j','if true\nret j'),
 ('partial-unmap','rm/memory.om','if and ne get a 2 0 ne get a 2 get t add k 4','if false'),
 ('uvm-cascade','rm/memory.om','\nrmmuvgc t\n','\nnote UVM collection removed\n'),
]
def client(tmp,binary,checkout):
    pin='16f11c47fa9587349b607d5ed174113b6fc9b504'
    actual=subprocess.check_output(['git','-C',str(checkout),'rev-parse','HEAD'],text=True).strip()
    assert actual==pin,('unmodified CUDApp source pin',actual,pin)
    subprocess.run(['git','-C',str(checkout),'diff','--quiet','HEAD','--'],check=True)
    print('UNMODIFIED CUDApp source pin',pin,'tracked tree clean PASS',flush=True)
    inc=[checkout/'nvrm',checkout/'src',base.OGKM/'src/common/sdk/nvidia/inc',base.OGKM/'kernel-open/common/inc',base.OGKM/'src/nvidia/arch/nvalloc/unix/include',base.OGKM/'src/common/inc',base.OGKM/'kernel-open/nvidia-uvm']
    names=['cudapp_om_amp_runtime.c','omega_ampere_qmd.c','cudapp_om_nvrm_wire_pack.c','cudapp_om_nvrm_wire_reply.c','cudapp_om_nvrm_heap_wire.c','cudapp_om_nvrm_uvm_wire.c','cudapp_om_nvrm_uvm_map_wire.c']
    cmd=['cc','-std=gnu11','-O1','-ffunction-sections','-fdata-sections','-DCUDAPP_NVRM_TEST_TRANSPORT=1',*[f'-I{p}' for p in inc],str(ROOT/'tests/rms_client.c'),*[str(checkout/'src'/n) for n in names],'-Wl,--gc-sections','-o',str(tmp/'client')]
    subprocess.run(cmd,check=True)
    subprocess.run([str(tmp/'client'),str(binary),str(ROOT/'rm/host-model.fixture')],check=True,timeout=45)
def main():
    p=argparse.ArgumentParser();p.add_argument('--mutants',action='store_true');p.add_argument('--client',type=Path);args=p.parse_args()
    assert os.environ.get('AIEN_TEST_CPUS')=='10-14'
    assert not Path('/dev/nvidiactl').exists() and not Path('/dev/cuse').exists()
    assert (ROOT/'rm/host-model.fixture').read_bytes()==fixture()
    with tempfile.TemporaryDirectory(prefix='ogd-rms-') as d:
        tmp=Path(d);binary=base.build(tmp)
        print('RM serving compiler SHA256',base.SHA,flush=True)
        print('RM serving source SHA256',hashlib.sha256((tmp/'rme.om').read_bytes()).hexdigest(),flush=True)
        print('RM serving ELF SHA256',hashlib.sha256(binary.read_bytes()).hexdigest(),flush=True)
        for name,off in (('provenance',0),('checksum',288)):
            bad=bytearray(fixture());bad[off]^=1;path=tmp/name;path.write_bytes(bad)
            p=subprocess.run([str(binary),'--fake','--host-model',str(path)],input=b'',capture_output=True,timeout=10)
            assert p.returncode==65,(name,p.returncode)
        p=subprocess.run([str(binary),'--fake'],input=b'',capture_output=True,timeout=10);assert p.returncode==64
        print('RM fixture provenance/checksum and explicit-mode negative controls PASS',flush=True)
        exercise(binary);print('RM serving Python differential HOST_MODEL PASS',flush=True)
        uvm_cascade(binary);print('RM/UVM mapped-range and VAS cascading free PASS',flush=True)
        try:exercise(binary,red=True)
        except AssertionError:print('RM serving red control KILLED',flush=True)
        else:raise AssertionError('red control survived')
        if args.client:client(tmp,binary,args.client)
        if args.mutants:
            for name,unit,old,new in MUTANTS:
                with tempfile.TemporaryDirectory(dir=tmp) as folder:
                    mutant=base.build(Path(folder),(unit,old,new))
                    try:exercise(mutant);uvm_cascade(mutant)
                    except (AssertionError,ConnectionError,socket.timeout):print('RM serving mutant',name,'KILLED',flush=True)
                    else:raise AssertionError('surviving mutant '+name)
        print('RM serving HOST_MODEL PASS; GPU_BACKING/DOORBELLS/CHIP NOT_RUN',flush=True)
if __name__=='__main__':main()
