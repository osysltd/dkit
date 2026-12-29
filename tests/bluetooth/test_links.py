# Who connects to whom: nrf52840.py --links with made-up packets
import os, sys
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path[:0] = [os.path.join(ROOT, "tools", "apps", "bluetooth"), os.path.join(ROOT, "tools")]
sys.dont_write_bytecode=True; import nrf52840 as n
k=0
def ok(c,t):
    global k;k+=1
    if not c: print('FAIL',t); sys.exit(1)
def ci(client,host,cr=0,hr=0,ll=b'\0'*22):
    h=bytes.fromhex(client)[::-1]+bytes.fromhex(host)[::-1]+ll
    return bytes([5|(0x40 if cr else 0)|(0x80 if hr else 0),len(h)])+h
A='aabbccddeeff'; B='112233445566'; C='997788665544'
p=n.connect_parse(ci(A,B,1,0)); ok(p==('aa:bb:cc:dd:ee:ff',True,'11:22:33:44:55:66',False),p)
ok(n.connect_parse(bytes([0,6])+bytes(6)) is None,'not connect'); ok(n.connect_parse(ci(A,B)[:10]) is None,'short')
t=n.HostTable(); t.start=0
# name from an adv packet
def adv(a,name): return n.__dict__  # placeholder
import nrf52840
def advpkt(addr,name):
    d=bytes.fromhex(addr)[::-1]+bytes([len(name)+1,9])+name.encode()
    return bytes([0,len(d)])+d
t.add(advpkt(B,'Watch'),0,now=1); t.add(advpkt(A,'Phone'),0,now=1)
t.add(ci(A,B),0,now=2); t.add(ci(A,B),0,now=3); t.add(ci(C,B,1,0),0,now=4)  # B has two clients A,C
t.add(ci(B,A),0,now=5)  # A is also a host, client B
L=t.lines(80,now=6)
print('\n'.join(L))
ok(L[0].startswith('2 hosts, 3 links, 6 packets'),L[0])
# B host line then its clients A and C
j=[i for i,l in enumerate(L) if l.startswith('11:22:33:44:55:66')][0]
ok('Watch' in L[j] and '<- 99:77' in L[j+1] and '<- aa:bb' in L[j+2],L[j:j+3])
ok(any('99:77:88:66:55:44 random' in l for l in L),'client random')
ok(any(l.startswith('aa:bb:cc:dd:ee:ff') and 'Phone' in l for l in L),'A as host')
import random
R=random.Random(3)
for _ in range(20000):
    t.add(R.randbytes(R.randrange(0,40)),R.randint(-90,-30),now=R.random()*100); k+=1
for c in (30,40,60,100):
    for rows in (6,12,24): 
        q=t.lines(c,rows,now=200); ok(all(len(x)<=c for x in q) and len(q)<=max(6,rows),('fit',c,rows,len(q)))
print(k,'checks passed')
