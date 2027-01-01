# bt-audit.py with an imitation of an LE device, a classic device and BlueZ
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [os.path.join(ROOT, "tools", "apps", "bluetooth"), os.path.join(ROOT, "tools")]
import types,socket,struct,random,io,contextlib,tempfile,os,signal
sys.dont_write_bytecode=True; sys.stdout.reconfigure(encoding='utf-8')
for n,v in dict(BDADDR_BREDR=0,BDADDR_LE_PUBLIC=1,BDADDR_LE_RANDOM=2,BDADDR_ANY='00:00:00:00:00:00',AF_BLUETOOTH=31,BTPROTO_L2CAP=0,SOCK_SEQPACKET=5).items():
    if not hasattr(socket,n): setattr(socket,n,v)
import importlib.util
spec = importlib.util.spec_from_file_location('b_app', os.path.join(ROOT, 'tools', 'apps', 'bluetooth', 'bt-audit.py'))
b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
from lib.bluetooth import att, ble, classic
from lib.bluetooth.bluez_backend import BusError
k=0
def ok(c,t):
    global k; k+=1
    if not c: print('FAILED',t); sys.exit(1)
class Sock:
    """answers with server(question) -> list of packets"""
    def __init__(s,server): s.server=server; s.q=[]; s.sent=[]; s.closed=False
    def send(s,d): s.sent.append(d); s.q+=s.server(d)
    def settimeout(s,t): ok(t>0,'timeout')
    def recv(s,n):
        if not s.q: raise TimeoutError
        x=s.q.pop(0)
        if isinstance(x,Exception): raise x
        return x
    def close(s): s.closed=True
def link(cls,server): l=cls.__new__(cls); l.socket=Sock(server); l.news=[]; return l
# --- GATT server: handle -> (type, value or error code)
def u(n): return struct.pack('<H',n)
own=bytes.fromhex('6e400001b5a3f393e0a9e50e24dcca9e')[::-1]
long=bytes(range(100)); L44=bytes(44)
DB={1:(0x2800,u(0x1800)),2:(0x2803,bytes([2])+u(3)+u(0x2A00)),3:(0x2A00,b'Demo1'),4:(0x2803,bytes([0x22])+u(5)+u(0x2B88)),5:(0x2B88,5),6:(0x2902,b'\0\0'),
 10:(0x2800,own),11:(0x2803,bytes([2])+u(12)+own),12:('own',long),13:(0x2901,b'Speed'),14:(0x2803,bytes([12])+u(15)+u(0x2A39)),15:(0x2A39,2),16:(0x2803,bytes([2])+u(17)+u(0x2A38)),17:(0x2A38,L44),
 0xfffe:(0x2800,u(0x180F)),0xffff:(0x2803,bytes([2])+u(0xffff)+u(0x2A19))}
def end(h): n=[x for x in sorted(DB) if x>h and DB[x][0]==0x2800]; return (n[0]-1) if n else 0xffff
def gatt(d,noise=True):
    op=d[0]; err=lambda c,h=0:[bytes([1,op])+u(h)+bytes([c])]
    pre=[b'\x1b\x05\0hi',b'\x1d\x05\0hi',b'\x02\x05\x02',b'\x10\1\0\xff\xff\0\x28',b'\x0a\3\0',b'\x52\1\0x',b'\x01\x99\0\0\x0a'] if noise else []
    if op in(0x1e,3,1): return []
    ok(op in(4,8,10,12,16),'only questions: %02x'%op)
    if op in(8,16):
        a,z=struct.unpack_from('<HH',d,1); t=struct.unpack('<H',d[5:])[0]; out=b''; size=0
        for h in sorted(DB):
            if a<=h<=z and DB[h][0]==t:
                e=u(h)+(u(end(h)) if op==16 else b'')+DB[h][1]
                if size and len(e)!=size: break
                if len(out)+len(e)>21: break
                size=len(e); out+=e
        return pre+([bytes([op+1,size])+out] if out else err(0x0a))
    if op==4:
        a,z=struct.unpack_from('<HH',d,1); out=b''; f=0
        for h in sorted(DB):
            if a<=h<=z:
                t=DB[h][0]; e=u(h)+(own if t=='own' else u(t)); g=2 if t=='own' else 1
                if f and g!=f or len(out)+len(e)>21: break
                f=g; out+=e
        return pre+([bytes([5,f])+out] if out else err(0x0a))
    h=struct.unpack_from('<H',d,1)[0]; v=DB[h][1]
    if isinstance(v,int): return pre+err(v,h)
    o=struct.unpack_from('<H',d,3)[0] if op==12 else 0
    if op==12 and len(v)<=22: return pre+err(0x0b,h)
    return pre+[bytes([op+1])+v[o:o+22]]
def report(f):
    r=ble.Report(tempfile.mkdtemp(),'t','bt'); o=io.StringIO()
    with contextlib.redirect_stdout(o):
        f(r); r.save()
    n=os.listdir(r.folder); ok(len(n)==1 and n[0].startswith('bt-'),'file'); return o.getvalue(),open(os.path.join(r.folder,n[0]),encoding='utf-8').read()
l=link(b.LowEnergy,gatt); o,f=report(lambda r: ble.read_all(l,r,{}))
for x in ('Generic Access (0x1800)','Device Name (0x2A00): read','Demo1','0x2B88: read, indicate','(only after pairing)','6e400001-b5a3-f393-e0a9-e50e24dcca9e','description: Speed','... 100 bytes','Heart Rate Control Point (0x2A39): write','Battery (0x180F)','44 bytes'): ok(x in o,(x,o))
ok(long.hex(' ') in f and L44.hex(' ') in f and '...' not in f,'long value')
S=l.socket.sent; ok({x[0] for x in S}<={4,8,10,12,16,0x1e,3,1} and b'\x1e' in S and b'\x03\x17\0' in S,'sent'); ok(not any(x[0]==10 and x[1:3]==u(15) for x in S),'write only is not read')
ok(b'\x01\x10\1\0\x0a' in S and b'\x01\x0a\3\0\x06' in S,'refuses questions')
# notifications
sub=[]
def nsrv(d):
    if d[0]!=0x12: return gatt(d,False)
    h,v=struct.unpack('<HH',d[1:]); sub.append((h,v))
    if h==21: return [bytes([1,0x12])+u(h)+b'\5']
    return [b'\x13']+([b'\x1b'+u(30)+b'\0\x48',b'\x1b'+u(30)+b'\1\x2c\1',b'\x1d'+u(32)+b'hello',b'\x1b'+u(99)+b'x',b'\x1b\x01'] if h==33 and v else [])
I=att.Item; F=[(I(uuid='2A37',name='Heart Rate Measurement (0x2A37)',properties=0x10,value_handle=30),31),(I(uuid='2A19',name='Bat',properties=0x12,value_handle=20),21),(I(uuid=str(9),name='Own',properties=0x20,value_handle=32),33),(I(uuid='2A05',name='no',properties=2,value_handle=40),41)]
l=link(b.LowEnergy,nsrv); o,f=report(lambda r:ble.notifications(l,F,30,r))
ok(sub==[(31,1),(21,1),(33,2),(31,0),(33,0)],sub); ok('72 per minute  00 48' in f and '300 per minute' in f and '"hello"' in f and 'Bat: only after pairing' in f and 'Received: 3' in f and b'\x1e' in l.socket.sent,f)
stt={}; l=link(b.LowEnergy,lambda d:gatt(d,False)); report(lambda r: ble.read_all(l,r,stt)); ok([(c.value_handle,h) for c,h in stt['news']]==[(5,6)],stt)
# lost, silent, circles
for bad,name in ((ConnectionResetError(),'ConnectionLost'),(b'','ConnectionLost'),(TimeoutError(),'AnswerLost'),(TimeoutError(110,'x'),'ConnectionLost')):
    n=[0]
    def srv(d):
        n[0]+=1; return gatt(d,False) if n[0]<9 else [bad]
    l=link(b.LowEnergy,srv)
    def f1(r):
        try: ble.read_all(l,r,{}); ok(False,'no error')
        except Exception as e: ok(type(e).__name__==name,(name,e))
    report(f1); ok(n[0]==9,'stops at once')
l=link(b.LowEnergy,lambda d:[bytes([17,6])+u(1)+u(2)+u(0x1800)]); ok(len(list(l.entries(16,1,0xffff,b'\0\x28')))<=2,'circle')
R=random.Random(5)
class Stop(Exception): pass
for i in range(3000): # nonsense from the device
    n=[0]
    def srv(d):
        n[0]+=1
        if n[0]>60: raise Stop
        if d[0] in(1,3,0x1e): return []
        return [bytes([R.choice([d[0]+1]*9+[1,2,0x1d,0x1b])])+(bytes([R.choice([4,6,7,20,21])]) if R.random()<.6 else b'')+R.randbytes(R.randrange(0,30)) for _ in range(R.randrange(1,3))]
    l=link(b.LowEnergy,srv)
    with contextlib.redirect_stdout(io.StringIO()):
        try: ble.read_all(l,ble.Report('x','t'),{})
        except (Stop,b.ConnectionLost,b.AnswerLost,b.Refused): pass
    k+=1
# --- SDP
def el(v):
    if isinstance(v,tuple): raw=bytes.fromhex(v[1]); return bytes([3<<3|{2:1,4:2,16:4}[len(raw)]])+raw
    if isinstance(v,bool): return bytes([0x28,v])
    if isinstance(v,int): return b'\x09'+struct.pack('>H',v) if v<65536 else b'\x0a'+struct.pack('>I',v)
    if isinstance(v,bytes): return bytes([0x25,len(v)])+v
    d=b''.join(map(el,v)); return b'\x36'+struct.pack('>H',len(d))+d
U=lambda n:('uuid','%04x'%n)
REC=[[0,0x10001,1,[U(0x1112),U(0x1203)],4,[[U(0x100)],[U(3),2]],9,[[U(0x1108),0x0102]],0x100,b'Head\x1b[31mset\0'],
     [0,0x10002,1,[U(0x112F)],4,[[U(0x100),0x1003],[U(8)]]],[0,0x10003,1,[U(0x1200)],0x201,0x1d,0x202,0x1200,0x203,0x1436,0x205,1],
     [0,0x10004,1,[('uuid','00001101'),('uuid','6e400001b5a3f393e0a9e50e24dcca9e')],0x100,b'Own']]
full=el(REC)
def sdp(d):
    ok(d[0]==6,'only questions'); tid,n=struct.unpack_from('>HH',d,1); ok(n==len(d)-5,'length'); c=d[5+5+2+7:]; at=int.from_bytes(c[1:],'big') if c[0] else 0
    part=full[at:at+50]; m=at+50<len(full); body=struct.pack('>H',len(part))+part+(b'\x02'+struct.pack('>H',at+50) if m else b'\0')
    return [b'\x07'+struct.pack('>HH',tid+9,3)+b'old',b'\x07'+struct.pack('>HH',tid,len(body))+body]
l=link(b.Classic,sdp); o,f=report(lambda r:b.list_records(l.records(),r))
for x in ('Headset Gateway (0x1112), Generic Audio (0x1203)','name: Head[31mset','over: RFCOMM channel 2','profile: Headset (0x1108), version 1.2','L2CAP port 0x1003','Bluetooth maker 0x001d, product 0x1200, version 0x1436','Serial Port (0x1101)','Services: 4'): ok(x in o,(x,o))
ok('\x1b' not in o+f,'escape')
for i in range(20000):
    d=bytearray(full)
    for _ in range(R.randrange(1,6)): d[R.randrange(len(d))]=R.randrange(256)
    try: recs=classic.element(bytes(d))[0]
    except ValueError: k+=1; continue
    recs=[dict(zip(r[::2],r[1::2])) for r in recs if isinstance(r,list) and len(r)%2==0 and all(isinstance(q,int) for q in r[::2])] if isinstance(recs,list) else []
    with contextlib.redirect_stdout(io.StringIO()): b.list_records(recs,ble.Report('x','t'))
    k+=1
for i in range(5000):
    try: classic.element(R.randbytes(R.randrange(0,40)))
    except ValueError: pass
    k+=1
try: classic.element(b'\x35\x02'*5000);
except ValueError: ok(True,'')
# --- table
D=b.Devices.__new__(b.Devices); D.table=ble.Table('type',b.GONE); D.found={}; D.adapter='/a'; D.unit=types.SimpleNamespace(address='00:00:5E:00:53:01'); D.settings={'Powered':True}
DV=b.DEVICE; le={'org.bluez.Bearer.LE1':{}}; br={'org.bluez.Bearer.BREDR1':{}}
D.added('/a/1',{DV:{'Address':'02:11:22:00:00:01','AddressType':'public','Name':'Demo1','Class':0x5a020c,'RSSI':-50,'UUIDs':['00001105-0000-1000-8000-00805f9b34fb']},**br})
D.added('/a/2',{DV:{'Address':'7E:D8:66:00:00:02','AddressType':'random','RSSI':-60,'Connectable':False,'ManufacturerData':{0x4c:b'\2\x15'},'UUIDs':[]},**le})
D.added('/a/3',{DV:{'Address':'AA:D8:66:00:00:03','AddressType':'public','Name':'Paired, not here'}})
D.added('/a/4',{DV:{'Address':'AA:D8:66:00:00:04','AddressType':'public','Class':0x240404,'RSSI':-40,'Appearance':0},**br}); D.added('/a/4',le); D.heard('/a/4',{'RSSI':-41})
D.heard('/a/9',{'RSSI':-1})
for c in(36,53,100):
    q=D.table.lines(c,24); ok(all(ble.width(x)<=c for x in q),('width',c,q))
q=D.table.lines(60); print('\n'.join(q)); ok(q[0].startswith('3 devices, 3 now, 0:0') and 'headset' in q[2] and q[2].endswith(' both') and q[3].endswith('class') and '(Apple)' in q[4] and q[4].endswith('   LE'),q)
ble.ask_seconds=lambda who:0; calls=[]; b.connect=lambda kind,*a: calls.append((kind.__name__,a)) or link(kind,gatt if kind is b.LowEnergy else sdp); b.LowEnergy.encrypted=lambda s:False
def lk(key):
    t=tempfile.mkdtemp(); o=io.StringIO(); calls.clear()
    with contextlib.redirect_stdout(o): b.look(D,key,t)
    return o.getvalue()
o=lk(('02:11:22:00:00:01',False)); ok(calls==[('Classic',('02:11:22:00:00:01','00:00:5E:00:53:01'))] and 'phone (0x5a020c)' in o and 'Object Push (0x1105)' in o and 'Services: 4' in o,o)
o=lk(('7e:d8:66:00:00:02',True)); ok(not calls and 'takes no connections' in o and 'Apple: 02 15' in o,o)
o=lk(('aa:d8:66:00:00:04',False)); ok([c[0] for c in calls]==['Classic','LowEnergy'] and 'Services: 4' in o and 'Values read' in o,o)
def fail(kind,*a): raise OSError(112,'Host is down')
b.connect=fail; o=lk(('02:11:22:00:00:01',False)); ok('No connection (Host is down)' in o and 'Saved' in o,o)
# --- the search: which kind, started again for the ones that need every signal, always stopped
D.bus=types.SimpleNamespace(variant=lambda s,v:(s,v)); ble.draw=lambda t:None
def search(table,waits,error=None):
    c=[]; n=[0]; D.settings={'Powered':True}
    def call(path,i,name,sig=None,*v):
        c.append(name if name!='SetDiscoveryFilter' else v[0]['Transport'][1])
        if error and name=='StartDiscovery' and c.count(name)==3: raise BusError('x')
    def wait(s):
        n[0]+=1
        if n[0]>waits:
            if error=='off': D.settings['Powered']=False; return
            raise KeyboardInterrupt
    D.call,D.wait=call,wait; return D.search(table,True),c
S1,S0='StartDiscovery','StopDiscovery'
ok(search(ble.Table('type'),3)==(True,['auto',S1,S0]),'table'); ok(search(ble.Trackers(),2)==(True,['le',S1,S0,S1,S0,S1,S0]),'trackers')
ok(search(ble.Finder(('7e:d8:66:00:00:02',True),'x'),1)==(True,['le',S1,S0,S1,S0]),'find LE'); ok(search(ble.Finder(('02:11:22:00:00:01',False),'x'),2)==(True,['bredr',S1,S0]),'find classic')
r=search(ble.Trackers(),2,'off'); ok(r[0] is False and r[1][-1]==S0,r)
try: search(ble.Trackers(),9,'broken'); ok(False,'error is lost')
except BusError: ok(True,'')
print(k,'checks passed')
