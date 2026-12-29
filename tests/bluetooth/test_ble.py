# The table and the reports of nrf52840.py and lib/bluetooth/ble.py with made-up packets and a made-up device
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [os.path.join(ROOT, "tools", "apps", "bluetooth"), os.path.join(ROOT, "tools")]
import random
sys.dont_write_bytecode = True
import nrf52840 as n
from lib.bluetooth import ble
for _k in dir(ble):
    if not hasattr(n,_k): setattr(n,_k,getattr(ble,_k))
sys.stdout.reconfigure(encoding='utf-8')
k=0
def ok(c,t):
    global k; k+=1
    if not c: print('FAILED',t); sys.exit(1)
def ad(*r): return b''.join(bytes([len(v)+1,t])+v for t,v in r)
def pdu(kind,a,data=b'',rnd=0): d=bytes.fromhex(a)[::-1]+data; return bytes([kind|(64 if rnd else 0),len(d)])+d
def P(p): # address, random, name, hint, takes connections
    f=n.parse(p)
    return f and (f[0],f[1],f[3].get('name') or f[3].get('short',''),ble.recognize(f[3]),f[2])
A='c0a1b2c3d4e5'; S='c0:a1:b2:c3:d4:e5'
ok(P(pdu(0,A,ad((1,b'\6'),(9,b'My Watch')),1))==(S,True,'My Watch','',True),'name')
ok(P(pdu(4,A,ad((8,b'Wat'))))==(S,False,'Wat','',False),'short')
ok(P(pdu(2,A,ad((255,b'\x4c\0\7\x15'))))[3]=='Apple','apple')
ok(P(pdu(2,A,ad((255,b'\x34\x12'))))[3]=='maker 0x1234','maker')
ok(P(pdu(2,A,ad((3,b'\xaa\xfe'),(0x16,b'\xaa\xfe\0'))))[3]=='Eddystone beacon','service')
ok(P(pdu(1,A,bytes(6)))==(S,False,'','',True),'directed')
for x in (3,5,7,9): ok(n.parse(pdu(x,A,bytes(6))) is None,'skip %d'%x)
ok(P(pdu(0,A,ad((9,b'\x1b[2J\x1b]0;x\x07evil\n\r\x9b1m'))))[2].isprintable(),'control'); ok('\x1b' not in P(pdu(0,A,ad((9,b'\x1b[31mred'))))[2],'escape')
ok(P(pdu(0,A,ad((9,b'ab'))+b'\x20\x09x'))[2]=='ab','broken field'); ok(P(pdu(0,A,b'\0\0\0'))[2]=='','zero')
r=random.Random(1)
for _ in range(20000): n.parse(r.randbytes(r.randrange(0,45))); P(r.randbytes(r.randrange(0,45))); k+=1
for t in ('abc','\u0427\u0430\u0441\u044b \u0422\u0435\u0441\u0442\u0430','\u65e5\u672c\u8a9e\u65e5\u672c\u8a9e','e\u0301'*9,''):
    for w in range(2,20): ok(n.width(n.fit(t,w))==w,(t,w))
t=n.Table(); t.start=0
for i in range(30):
    for j in range(i+1): t.add(pdu(0,'c0a1b2c3d4%02x'%i,ad((9,('Device %d \u65e5\u672c with a long name'%i).encode())) if i%3 else b'',1),-90+i,now=100)
t.add(pdu(0,A,ad((9,b'Gone'))),-20,now=5); t.add(b'\0',-1)
for c in (36,44,53,80,120):
    for rows in (10,24,50):
        l=t.lines(c,rows,now=101); ok(len(l)+1<=rows or len(l)<=33,'rows'); ok(all(n.width(x)<=c for x in l),('width',c,[x for x in l if n.width(x)>c][:1])); ok(not any('Gone' in x for x in l),'gone')
l=t.lines(53,None,now=101); ok(any('Gone' in x for x in l) and len(l)==33,'all'); ok(l[0].startswith('31 devices, 30 now, 466 packets, 1:41'),l[0])
q=n.Table(); 
for v in (-60,-80,-60,-60): q.add(pdu(0,A),v,now=1)
ok(-66<list(q.devices.values())[0]['rssi']<-60 and list(q.devices.values())[0]['count']==4,'smooth')
ok([x[:2] for x in l[2:5]]==[' 1',' 2',' 3'],'numbers')
S=n.show
ok(S(b'Model X\0\0','text')=='Model X' and S(b'\x57','percent')=='87 %' and S(b'\xc1\0','kind')=='watch (0x00c1)' and S(b'\0\0','kind')=='not given (0x0000)','show')
ok(S(b'\1\2')=='01 02  = 513' and S(b'\1\2','hex')=='01 02' and S(b'')=='(empty)' and S(b'abc\0')=='"abc"  61 62 63 00' and S(b'abc','hex')=='61 62 63','show raw')
ok(S(bytes(40),'',32)==' '.join(['00']*32)+' ... 40 bytes' and S(bytes(40))==' '.join(['00']*40),'limit')
ok(S(bytes.fromhex('026b1d46025805'),'pnp')=='USB maker 0x1d6b, product 0x0246, version 0x0558','pnp')
ok('\x1b' not in S(b'\x1b[2J','text')+S(b'\x1b[2J')+S(b'\xff\x1b\x9b','text'),'escape')
import random as _r
for _ in range(3000):
    v=_r.randbytes(_r.randrange(0,60))
    for h in ('','hex','text','kind','pnp','percent'): ok(all(ord(c)>31 and not 127<=ord(c)<160 for c in S(v,h,32)),'printable')
# reading with a made-up device
class E(Exception): pass
mk=lambda name: type(name,(Exception,),{})()
class O:
    def __init__(s,**k): s.__dict__.update(k)
class Peer:
    def __init__(s,vals): s.v=vals; s.reads=[]
    def read(s,h,long=False):
        s.reads.append((h,long)); x=s.v[h]
        if isinstance(x,Exception): raise x
        return x if long else x[:22]
    def services(s):
        ch=lambda u,name,pr,h,ds=(): O(uuid=u,name=name,properties=pr,value_handle=h,descriptors=lambda:iter(ds))
        yield O(name='Generic Access (0x1800)',characteristics=lambda:iter([ch('2A00','Device Name (0x2A00)',2,1),ch('2A50','PnP',2,2)]))
        yield O(name='Own \x1b[31m',characteristics=lambda:iter([ch('6e400001-b5a3-f393-e0a9-e50e24dcca9e','x',0x0c,3),ch('6e400002-b5a3-f393-e0a9-e50e24dcca9e','y',2,4,[O(type_uuid='2901',handle=5),O(type_uuid='2902',handle=6)])]))
import io,contextlib,tempfile,os
def run(v):
    r=n.Report(tempfile.mkdtemp(),'t'); st={}; o=io.StringIO(); e=None; p=Peer(v)
    with contextlib.redirect_stdout(o):
        try: n.read_all(p,r,st)
        except Exception as x: e=type(x).__name__
        r.save()
    f=os.listdir(r.folder); return o.getvalue(),open(os.path.join(r.folder,f[0]),encoding='utf-8').read(),e,p,st
o,f,e,p,st=run({1:b'Demo1',2:mk('InsufficientAuthenticationError'),4:bytes(range(100)),5:b'Speed'})
ok(e is None and 'Name           Demo1' in o and '(only after pairing)' in o and 'description: Speed' in o and '... 100 bytes' in o and bytes(range(100)).hex(' ') in f and '... 100' not in f and 'read: 2, not given: 1' in o and '\x1b' not in o+f,'read all')
ok(3 not in [h for h,_ in p.reads] and 6 not in [h for h,_ in p.reads],'reads only what may be read')
o,f,e,p,st=run({1:b'a',2:mk('ConnectionLostException'),4:b'',5:b''}); ok(e=='ConnectionLostException' and st['found'] and 'Generic Access' in f,'lost')
T=mk('GattTimeoutException'); o,f,e,p,st=run({1:T,2:T,4:T,5:T}); ok(e=='GattTimeoutException' and len(p.reads)==3,'silent')
ok(n.short('2A00')==0x2a00 and n.short('0000180a-0000-1000-8000-00805f9b34fb')==0x180a and n.short('6e400001-b5a3-f393-e0a9-e50e24dcca9e') is None,'uuid')
ok(n.problem(type('InsufficientAuthenticationError',(Exception,),{})())=='only after pairing','problem')
print('\n'.join(t.lines(46,12,now=101))); print(k,'checks passed')
