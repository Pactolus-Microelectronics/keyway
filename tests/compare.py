"""Does the firmware on the emulated chip answer exactly like the page's practice board?
Needs QEMU and Node.js. Run: python tests/compare.py"""
import json, pathlib, random, socket, subprocess, sys, tempfile, time
ROOT=pathlib.Path(__file__).resolve().parent.parent; folder=tempfile.TemporaryDirectory(); TMP=pathlib.Path(folder.name)  # goes away at the end: the answers hold whole cards
with socket.socket() as s, socket.socket() as m: s.bind(('127.0.0.1',0)); m.bind(('127.0.0.1',0)); port,ask=s.getsockname()[1],m.getsockname()[1]
q=subprocess.Popen(['qemu-system-arm','-M','netduinoplus2','-kernel',str(ROOT/'firmware'/'keyway-emu.elf'),'-nographic','-monitor',f'tcp:127.0.0.1:{ask},server=on,wait=off','-serial','null','-serial',f'tcp:127.0.0.1:{port},server=on,wait=on,nodelay=on'],stderr=subprocess.PIPE)

for _ in range(60):
    try: s=socket.create_connection(('127.0.0.1',port)); break
    except OSError: time.sleep(.25)
else: q.kill(); sys.exit(f"QEMU doesn't answer: {q.communicate()[1].decode()}")
f=s.makefile('rb')
assert b'boot' in f.readline()
BOX=open(ROOT/'cards'/'teamgroup-6000.ofp.toml').read(); src=lambda t:['src']+['src '+l for l in t.splitlines() if l]
R=random.Random(1); cmds=['hello','map','read','check','dump 8','heal']
pk=lambda lo=640,hi=959: f'poke {R.randint(lo,hi)} {R.randrange(256):02X}'
for r in range(60):
    cmds+= [f'plug {R.randint(1,6)}','read','check']+[pk(*R.choice([(832,959),(704,767),(768,831),(640,703),(640,959)])) for _ in range(R.randint(1,6))]+['check','read','heal','check','dump 8']
    cmds+=['file']
    if r%4==0: cmds+=src(BOX)+['write','file','check','dump 8']
    if r%5==0: cmds+=src(BOX.replace('speed = 6000',f'speed = {R.choice([5600,6000,8000,600])}',1).replace('cl = 38',f'cl = {R.choice([36,38,37,40])}',1).replace('1250',str(R.choice([1250,1230,1400])),1).replace('TG-6000',f'HOCAM {r}',1))+['make','dump 7','dump 8','map','file']
cmds+=['test','poke 5 00','poke 639 00','poke 640 00','poke 959 00','poke 960 00','poke 991 00','poke 992 00','poke 1023 00','nonsense','src','make','write','src hello','write']+['src '+'x'*400]*7+['write','src','dump 0','dump 9','dump 13','dump 14']
out=[]
t=time.time()
for c in cmds:
    line=c.encode()+b'\n'
    for i in range(0,len(line),100):  # QEMU has no baud rate, so a long line would overrun the 256 bytes in uart.c. A real cable needs 9 ms for 100 bytes
        if i: time.sleep(.009)
        s.sendall(line[i:i+100])
    while True:
        l=f.readline().decode().strip(); out.append(l)
        if l.startswith('~irq'): break
print(len(cmds),'commands',round(time.time()-t,1),'s',out[0])
# QEMU doesn't care about the baud rate, but a real cable does. So QEMU's monitor reads the register: 16 MHz / 115,200 = 139.
said=''
with socket.create_connection(('127.0.0.1',ask),5) as m:
    m.sendall(b'xp /1dw 0x40004408\n')
    while '40004408: ' not in said or not said.endswith('(qemu) '): said+=m.recv(4096).decode() or sys.exit('QEMU has stopped')
q.kill()
if '139' not in said.split('40004408: ')[1].split(): sys.exit(f"USART2 doesn't run at 115,200 baud: BRR must be 139. QEMU says: {said}")
(TMP/'cmds.json').write_text(json.dumps(cmds))
(TMP/'arm.txt').write_bytes('\n'.join(out).encode())  # bytes, so that Windows keeps the line ends
sys.exit(subprocess.run(['node',str(ROOT/'tests'/'compare.js'),str(ROOT/'console'),str(TMP)]).returncode)
