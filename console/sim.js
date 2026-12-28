/* The practice board. It speaks the same text protocol as firmware/main.c and
   uses the same Rust core, so the page can't tell the difference. */
class PracticeBoard {
  constructor(core, cards) {
    this.k = core;
    this.mem = new Uint8Array(core.memory.buffer);
    this.fram = new Uint8Array(16 * 1024);
    cards.forEach((c, i) => this.fram.set(Uint8Array.from(atob(c.data), x => x.charCodeAt(0)), 1024 * (i + 1)));
    this.fram.copyWithin(8 * 1024, 1024, 2048);
    for (const s of [0, 13]) this.fram.set([...'KEYWAY1'].map(c => c.charCodeAt(0)).concat(cards.length), 1024 * s); // the two marks that all cards are there
    this.fram.set(Array.from({ length: 256 }, (_, i) => i), 1024 * 14); // what main.c writes there to test the line
    this.repairs = 0;
    this.file = '';
    this.img = +core.IMG.value;
  }
  exec(line) {
    const out = [], say = s => out.push(s), hx = (v, n) => v.toString(16).toUpperCase().padStart(n, '0');
    const { k, fram, img } = this, card = this.mem.subarray(img, img + 1024), STICK = 8192, tail = '\n';
    const load = (at, n) => { card.set(fram.subarray(at, at + n)); say(`~fram r ${hx(at, 6)} ${n}`); };
    const save = (at, from, n) => { fram.set(card.subarray(from, from + n), at); say(`~fram w ${hx(at, 6)} ${n}`); };
    const seals = () => Array.from({ length: 4 }, (_, i) => {
      const [at, n] = [[640, 64], [704, 64], [768, 64], [832, 128]][i];
      let c = 0; for (let j = at; j < at + n - 2; j++) { c ^= card[j] << 8; for (let b = 0; b < 8; b++) c = c & 0x8000 ? (c << 1 ^ 0x1021) & 0xffff : c << 1 & 0xffff; }
      return [c, card[at + n - 2] | card[at + n - 1] << 8];
    });
    const [cmd, ...rest] = line.split(' '), arg = +rest[0] & 15;
    if (cmd === 'hello') say('{"r":"hello","fw":"keyway 0.1","cpu":"00000000","fram":"00000000","mv":0,"max":0,"typed":0,"new":1,"real":[]}');
    else if (cmd === 'map') {
      const s = [];
      for (let i = 1; i <= 8; i++) { const n = String.fromCharCode(...fram.subarray(i * 1024 + 521, i * 1024 + 551)).split('\0')[0]; if (n) s.push(`[${i},"${n.replace(/ +$/, "").replace(/[^ !#-\[\]-~]/g, "?")}"]`); }
      say(`{"r":"map","slots":[${s}]}`);
    } else if (cmd === 'dump') { load(arg * 1024, 1024); say(`{"r":"dump","s":${arg},"hex":"${Array.from(card, b => hx(b, 2)).join('')}"}`); }
    else if (cmd === 'plug') { load(arg * 1024, 1024); save(STICK, 0, 1024); say(`{"r":"plug","s":${arg}}`); }
    else if (cmd === 'read') {
      load(STICK, 1024);
      const o = +k.OUT.value, n = k.kw_read(img, o, 1400);
      const t = String.fromCharCode(...this.mem.subarray(o, o + n)).replace(/["\\\x00-\x09\x0b-\x1f\x7f-\xff]/g, '?').replaceAll(tail, '\\n');
      say(`{"r":"read","text":"${t}"}`);
    } else if (cmd === 'check') {
      load(STICK, 1024);
      const s = seals(), note = [523, 659, 784, 1047];
      let ok = 0;
      s.forEach(([c, l], i) => { const g = c === l; ok |= g << i; say(`~crc ${i} ${hx(c, 4)} ${hx(l, 4)}`); say(`~light ${i} ${+g}`); say(`~tone ${g ? note[i] : 110}`); });
      say(`{"r":"check","ok":${ok},"calc":[${s.map(x => `"${hx(x[0], 4)}"`)}],"kept":[${s.map(x => `"${hx(x[1], 4)}"`)}]}`);
    } else if (cmd === 'heal') {
      load(STICK, 1024);
      const r = k.kw_heal(img);
      if (r >> 4 & 15) {
        save(STICK + 640, 640, 320);
        fram.set([r & 15, r >> 4 & 15, r >> 8 & 15, 1], 9216 + this.repairs % 256 * 4);
        say(`~fram w ${hx(9216 + this.repairs % 256 * 4, 6)} 4`);
        this.repairs++;
      }
      say(`{"r":"heal","broken":${r & 15},"healed":${r >> 4 & 15},"left":${r >> 8 & 15},"names":${r >> 12 & 1},"repairs":${this.repairs}}`);
    } else if (cmd === 'src') {
      const more = line.slice(4), next = more ? this.file + more + tail : '';
      if (next.length > 2048) say('{"r":"err","m":"the file is too long for the board"}');
      else { this.file = next; say(`{"r":"src","n":${next.length}}`); }
    } else if (cmd === 'write' || cmd === 'make') {
      const fresh = cmd === 'make', o = +k.OUT.value, from = +k.FROM.value, put = t => { [...t].forEach((c, i) => this.mem[o + i] = c.charCodeAt(0)); return t.length; };
      load(fresh ? 1024 : STICK, 1024);
      const err = fresh && k.kw_unbrand(img, o, put('KEYWAY-DEMO')) || k.kw_write(img, o, put(this.file), from);
      if (!err) save(STICK, 0, 1024);
      if (!err && fresh) { // the first letter of the name is 1 until the whole card is there, see main.c
        const first = card[521];
        card[521] = 1; save(7168 + 521, 521, 1); save(7168, 0, 1024);
        card[521] = first; save(7168 + 521, 521, 1);
      }
      say(`{"r":"${cmd}","err":${err & 255},"line":${err >> 8},"stays":0,"from":"${err ? '' : this.mem.subarray(from, from + 320).join('')}"}`);
    } else if (cmd === 'file') {
      load(STICK, 1024);
      const o = +k.OUT.value, n = k.kw_file(img, o, 2048);
      say(`{"r":"file","text":"${String.fromCharCode(...this.mem.subarray(o, o + n)).replaceAll('"', '\\"').replaceAll(tail, '\\n')}"}`);
    } else if (cmd === 'poke') {
      const a = +rest[0], v = parseInt(rest[1], 16) & 255;
      if (!(a >= 640 && a <= 959)) say('{"r":"err","m":"poke works on bytes 640 to 959"}');
      else { const was = fram[STICK + a]; fram[STICK + a] = v; say(`~fram w ${hx(STICK + a, 6)} 1`); say(`{"r":"poke","a":${a},"was":"${hx(was, 2)}","now":"${hx(v, 2)}"}`); }
    } else if (cmd === 'test') say('{"r":"test","seconds":20}');
    else say('{"r":"err","m":"unknown command"}');
    say(`~irq ${line.length + 1}`);
    return out;
  }
}
if (typeof module !== 'undefined') module.exports = PracticeBoard;
