/* Are the page's words true? About the place where the cards are: "in the F-RAM" is only right when the board has just said so.
   And after Heal: "healthy again" is only right when the card has its old numbers.
   The real console/app.js runs here with a small stand-in for the browser. The practice board answers, and each case changes
   the answers the way a real board would. No browser needed. Run: node tests/test_words.js */
const fs = require('fs'), vm = require('vm'), assert = require('assert'), site = __dirname + '/../console/';
const source = Object.fromEntries(['core.js', 'cards.js', 'sim.js', 'app.js'].map(f => [f, fs.readFileSync(site + f, 'utf8')]));

/* Anything that this test doesn't need: it can be called, read and written, and nothing happens. */
const nothing = new Proxy(function () {}, { get: (_, k) => k === Symbol.toPrimitive ? () => 0 : k === Symbol.iterator ? [][Symbol.iterator] : k === 'then' ? undefined : nothing,
  set: () => true, apply: () => nothing, construct: () => nothing });
class Tag {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ''; this.own = ''; this.value = ''; this.disabled = false; }
  get textContent() { return this.own + this.children.map(c => c.textContent ?? c).join(''); }
  set textContent(t) { this.own = String(t); this.children = []; }
  get lastElementChild() { return this.children.at(-1); }
  append(...c) { this.children.push(...c); for (const x of c) if (x instanceof Tag) x.parent = this; }
  prepend(...c) { this.append(...c); this.children.unshift(...this.children.splice(-c.length)); }
  remove() { this.parent.children = this.parent.children.filter(c => c.children !== this.children); }   // each tag has its own list
  replaceChildren(...c) { this.own = ''; this.children = []; this.append(...c); }
  querySelectorAll(what) { return this.children.filter(c => c instanceof Tag).flatMap(c => [...(c.tag === what || '.' + c.className === what ? [c] : []), ...c.querySelectorAll(what)]); }
  querySelector(what) { return this.querySelectorAll(what)[0] ?? null; }
}
const tag = name => new Proxy(new Tag(name), { get: (t, k, me) => k in t ? Reflect.get(t, k, me) : nothing });

/* Opens the page. change(line, answers) gets every command and the practice board's answers, and returns what the board says.
   card: these bytes are on the stick, and not the stage card. */
function open(change = (_, answers) => answers, card) {
  const ids = {}, body = tag('body'), find = id => ids[id] ??= tag(id);
  find('wk').append(tag('p')); find('link').append(tag('i'), tag('span')); find('acts').append(tag('button'));
  const box = { atob, AbortController, Uint8Array, Uint16Array, String, setTimeout, clearTimeout, performance, console, location: { hostname: 'test' }, devicePixelRatio: 1, innerWidth: 1280,
    matchMedia: () => ({ matches: true, addEventListener() {} }), addEventListener() {}, requestAnimationFrame() {}, getComputedStyle: () => ({ color: '' }), ResizeObserver: nothing, AudioContext: nothing,
    document: { hidden: true, body, getElementById: find, createElement: tag, createElementNS: (_, t) => tag(t), querySelector: q => find('view').querySelector(q) ?? (q === 'header' ? body : null), querySelectorAll: q => find('view').querySelectorAll(q) } };
  vm.createContext(box);
  for (const f of ['core.js', 'cards.js', 'sim.js']) vm.runInContext(source[f], box);
  let fram;
  box.change = change;
  box.first = board => { if (!fram) { fram = board.fram; if (card) fram.set(card, 8192); } };
  vm.runInContext('{ const run = PracticeBoard.prototype.exec; PracticeBoard.prototype.exec = function (line) { first(this); return change(line, run.call(this, line)); }; }', box);
  vm.runInContext(source['app.js'], box);
  const titles = []; // all that was said, also what stood there for a moment only
  Object.defineProperty(find('say'), 'textContent', { get: () => titles.at(-1) ?? '', set: t => titles.push(t) });
  const busy = () => find('acts').children[0].disabled, pause = ms => new Promise(r => setTimeout(r, ms));
  return {
    /* Presses a button, and waits until the page has nothing more to do. */
    async press(text, act) {
      await pause(20);
      if (act) find('acts').onclick({ target: { closest: () => ({ dataset: { a: act } }) } });
      const button = [...find('tools').querySelectorAll('button'), ...find('view').querySelectorAll('button')].find(b => b.textContent === text);
      assert(button && !button.disabled, `no button "${text}"`);
      button.onclick();
      for (const end = Date.now() + 9000; busy(); await pause(20)) assert(Date.now() < end, `"${text}" doesn't end`);
      for (let old; old !== (old = find('log').textContent); ) await pause(150);   // the log is written line by line
    },
    get stick() { return fram.subarray(8192, 9216); }, // the bytes themselves, so a test can also damage them
    titles,
    get words() { return this.title + ' | ' + this.text; },
    get title() { return find('say').textContent; }, get text() { return find('sub').textContent; }, get log() { return find('log').children.map(l => l.textContent); }, get chip() { return find('bus').textContent; }, get shelf() { return find('view').querySelector('.lib').textContent; },
  };
}
/* A board with the F-RAM (or without it), and what goes wrong with it. lostAt: the F-RAM is gone at this command's first access. */
function board({ fram = true, anew = 0, lostAt = '' }) {
  let there = fram;
  return (line, answers) => {
    const lost = there && lostAt && line.startsWith(lostAt) && answers.some(l => l.startsWith('~fram'));
    if (lost) { there = false; answers = ['~fram lost', ...answers]; }
    return answers.map(l => {
      if (l.startsWith('{"r":"hello"')) { const h = JSON.parse(l); for (const k of ['real', 'mv', 'typed', 'new']) assert(k in h, `hello has no ${k}`); return JSON.stringify({ ...h, real: there ? [3, 4, 5, 6, 7] : [3, 4, 5, 7], mv: 1800, ...'max' in h && { max: 1800 }, typed: 1800, new: anew }); }
      return l.replace('"stays":0', `"stays":${+there}`);
    });
  };
}
/* Real cards differ in the number of their profiles, and the two makers' numbers needn't be the same. */
const CARD = fs.readFileSync(__dirname + '/../cards/teamgroup-6000.spd'), BLOCKS = [['XMP header', 640, 64], ['Profile 1', 704, 64], ['Profile 2', 768, 64], ['EXPO', 832, 128]];
const crc = (c, at, len) => { let k = 0; for (let j = at; j < at + len; j++) { k ^= c[j] << 8; for (let b = 0; b < 8; b++) k = (k & 0x8000 ? k << 1 ^ 0x1021 : k << 1) & 0xffff; } return k; };
const two = (c, at) => c[at] | c[at + 1] << 8, fits = (c, [, at, len]) => crc(c, at, len - 2) === two(c, at + len - 2);
/* A card with so many of Intel's and of AMD's profiles. edit(card) changes numbers, and then all keys are made new. */
function kind(intel, amd, edit = () => {}) {
  const c = Buffer.from(CARD);
  if (intel < 2) { c[643] = 1; c.fill(0, 768, 832); }
  if (!intel) c.fill(0, 640, 768);
  if (amd < 2) { c[837] = 3; c[838] = 1; c.fill(0, 882, 922); }
  if (!amd) c.fill(0, 832, 960);
  edit(c);
  for (const [, at, len] of BLOCKS) if (c.subarray(at, at + len).some(Boolean)) c.writeUInt16LE(crc(c, at, len - 2), at + len - 2);
  return c;
}
/* What a person reads: the numbers in the four places. A place in a broken block, or without a clock, has none. */
function numbers(c) {
  const mv = b => ((b >> 5) * 1000 + (b & 31) * 50).toLocaleString('en-US') + ' mV', out = {};
  for (const [maker, no, at, block, clock, times, volts] of [['Intel', 1, 704, 1, 5, 13, { VDD: 1, VDDQ: 2, VPP: 0, controller: 4 }], ['Intel', 2, 768, 2, 5, 13, { VDD: 1, VDDQ: 2, VPP: 0, controller: 4 }],
    ['AMD', 1, 842, 3, 4, 6, { VDD: 0, VDDQ: 1, VPP: 2 }], ['AMD', 2, 882, 3, 4, 6, { VDD: 0, VDDQ: 1, VPP: 2 }]]) {
    const ps = two(c, at + clock); if (!fits(c, BLOCKS[block]) || !ps) continue;
    const put = (what, v) => out[`${maker} ${no} ${what}`] = String(v);
    put('speed', (Math.round(2e4 / ps) * 100).toLocaleString('en-US') + ' MT/s');
    ['CL', 'tRCD', 'tRP', 'tRAS', 'tRC', 'tWR'].forEach((t, i) => put(t, Math.round(two(c, at + times + 2 * i) / ps)));
    ['tRFC1', 'tRFC2', 'tRFCsb'].forEach((t, i) => put(t, two(c, at + times + 12 + 2 * i) + ' ns'));
    for (const v in volts) put(v, mv(c[at + volts[v]]));
  }
  return out;
}
const DAMAGE = [655, 719, 783, 852], KINDS = Object.fromEntries([2, 1, 0].flatMap(i => [2, 1, 0].map(a => [`${i} of Intel's and ${a} of AMD's`, kind(i, a)])));
const time = (c, at, ticks) => c.writeUInt16LE(ticks * two(c, 846), at); // for AMD's Profile 1
Object.assign(KINDS, {
  'another CL': kind(2, 2, c => time(c, 848, 36)), 'another tRCD': kind(2, 2, c => time(c, 850, 40)), 'another tRC': kind(2, 2, c => time(c, 856, 120)), 'another tRFC1': kind(2, 2, c => c.writeUInt16LE(310, 860)),
  'another VDD': kind(2, 2, c => { c[842] = 1 << 5 | 7; }), 'another VDDQ': kind(2, 2, c => { c[843] = 1 << 5 | 8; }), 'another VPP': kind(2, 2, c => { c[844] = 1 << 5 | 17; }),
  'another speed': kind(2, 2, c => c.writeUInt16LE(357, 846)), 'another controller voltage': kind(2, 2, c => { c[708] = 1 << 5 | 5; }), 'another CL, and one profile of AMD\'s': kind(2, 1, c => time(c, 848, 36)),
  'another CL in Profile 2': kind(2, 2, c => c.writeUInt16LE(36 * two(c, 886), 888)) });
/* Every damage on every kind of card: Connect, damage, Check, Heal, Check, and Check in act 3. judge gets the words and the bytes. */
let results;
async function everyDamage(judge) {
  const wrong = []; results ||= await playAll();
  for (const r of results) try { judge(r); } catch (e) { wrong.push(`${r.name}, damage ${r.mask}: ${e.message.split('\n')[0]} | ${r.heal} || ${r.check}`); }
  assert(!wrong.length, `${wrong.length} wrong:\n   ` + wrong.slice(0, +process.env.KW_ALL || 4).join('\n   ') + '\n');
}
async function playAll() {
  const jobs = Object.entries(KINDS).flatMap(([name, was]) => [...Array(15)].map((_, i) => [name, was, i + 1])), all = [];
  const one = async () => {
    for (let job; (job = jobs.pop()); ) {
      const [name, was, mask] = job, p = open(undefined, was); assert(BLOCKS.every(b => fits(was, b)), name);
      await p.press('Connect'); DAMAGE.forEach((at, i) => { if (mask >> i & 1) p.stick[at] ^= 0x55; });
      await p.press('Check', 'heal'); p.titles.length = 0; await p.press('Heal'); const heal = p.words, titles = p.titles.join(' / '), now = Buffer.from(p.stick);
      await p.press('Check'); const check = p.words; await p.press('Check the card', 'break'); const again = p.words;
      all.push({ name, was, now, mask, heal, titles, check, again, broken: BLOCKS.filter(b => !fits(now, b)).map(b => b[0]) });
    }
  };
  await Promise.all([...Array(40)].map(one));
  assert.strictEqual(all.length, 15 * Object.keys(KINDS).length); return all;
}
const STAYS = 'It is in the F-RAM now, and it stays there without power.';

const tests = {
  async 'the F-RAM works'() {
    const p = open(board({}));
    await p.press('Connect');
    assert.match(p.title, /^\d+ of 2,048 places are in use$/);
    assert.match(p.text, /^The F-RAM holds 1 real RAM card, /);
    assert.doesNotMatch(p.text, /[Oo]rdinary memory|anew/);
    await p.press('Make it', 'make');
    assert(p.text.startsWith(STAYS), p.text);
  },
  async 'a board without the F-RAM'() {
    for (const change of [board({ fram: false, anew: 1 }), (_, a) => a]) {   // a real board, and the practice board of the page
      const p = open(change);
      await p.press('Connect');
      assert.match(p.title, /^\d+ places are in use$/);                      // 2,048 is the size of the F-RAM
      assert.match(p.text, /^The board holds 1 real RAM card, .* Ordinary memory stands in for the F-RAM here/);
      assert.doesNotMatch(p.text, /The F-RAM holds|anew/);
      await p.press('Make it', 'make');
      assert(!p.text.includes(STAYS) && /ordinary memory/.test(p.text), p.text);
    }
  },
  async 'the supply goes bad before make'() {
    const p = open(board({ lostAt: 'make' }));
    await p.press('Connect');
    await p.press('Make it', 'make');
    assert(!p.text.includes(STAYS) && /ordinary memory/.test(p.text), p.text);
    const at = p.log.findIndex(l => l.includes('F-RAM is out of use'));      // the newest line is the first
    assert(at > 0, 'the log says nothing about it');
    assert(p.log.slice(0, at).filter(l => /^(Read|Wrote)/.test(l)).every(l => /^(Read|Wrote) [\d,]+ bytes? (from|to) ordinary memoryweek 6It stands in for the F-RAM\./.test(l)), 'the log goes on with the F-RAM');
    assert(p.chip.includes('stand-in'));
  },
  async 'the supply goes bad while the page fetches the cards'() {
    const p = open(board({ lostAt: 'dump' }));
    await p.press('Connect');
    assert.match(p.text, /^The board holds 1 real RAM card, /);
    assert.match(p.shelf, /^Real cards\. Pick one/);                         // it was drawn before the first card came
  },
  async 'the supply goes bad and nobody has told the page yet'() {           // only the answer to make says it
    const p = open((line, a) => board({})(line, a).map(l => l.replace('"stays":1', '"stays":0')));
    await p.press('Connect');
    await p.press('Make it', 'make');
    assert(!p.text.includes(STAYS), p.text);
  },
  async 'an old firmware that says nothing about it'() {
    const p = open((line, a) => board({})(line, a).map(l => l.replace(/"stays":\d,/, '')));
    await p.press('Connect');
    await p.press('Make it', 'make');
    assert(!p.text.includes(STAYS), p.text);
  },
  async 'this start wrote the F-RAM anew'() {
    const p = open(board({ anew: 1 }));
    await p.press('Connect');
    assert.match(p.text, /At this start the board wrote all of it anew\./);
  },
  async 'after Heal: healthy is only a card with its old numbers'() {
    await everyDamage(({ was, now, heal, broken }) => {
      const a = numbers(was), b = numbers(now), changed = Object.keys(b).filter(k => k in a && a[k] !== b[k]), fresh = Object.keys(b).filter(k => !(k in a)), gone = broken.length ? [] : Object.keys(a).filter(k => !(k in b));
      assert.strictEqual(/healthy again|finer values/.test(heal), !broken.length && !changed.length && !fresh.length && !gone.length, 'healthy, or not');
      for (const k of changed) {
        const [maker, no, what] = k.split(' '); assert(heal.includes(`${maker}\u2019s Profile ${no}: `) && heal.includes(`${what === 'controller' ? 'controller voltage' : what} ${a[k]} is ${b[k]} now`), `it doesn't say: ${k} ${a[k]} is ${b[k]}`);
        if (what !== 'controller') assert(new RegExp(`in ${maker}\u2019s part comes? from ${maker === 'Intel' ? 'AMD' : 'Intel'}\u2019s copy`).test(heal), 'where the number comes from'); else assert(/AMD\u2019s copy does not hold the controller voltage/.test(heal), 'where 1,100 mV come from');
      }
      if (gone.length) assert(/profile is missing/.test(heal), 'a profile is gone');
      const makers = new Set(fresh.map(k => k.split(' ').slice(0, 2).join(' '))); // for example Intel 1 and Intel 2
      if (fresh.length) assert((makers.size > 1 ? /new profiles/ : /new profile(?!s)/).test(heal) && heal.includes(`The board made ${fresh[0].split(' ')[0]}\u2019s new profile`), 'a profile is new');
    });
  },
  async 'after Heal, Check remembers what is not as before'() {
    await everyDamage(({ was, now, heal, check, again, broken }) => {
      if (broken.length) return assert(/damaged/.test(check) && check === again, 'damaged');
      const a = numbers(was), b = numbers(now), other = [...Object.keys(a), ...Object.keys(b)].filter(k => a[k] !== b[k]);
      assert.strictEqual(check, again, 'the same in act 3 and act 4'); assert(check.startsWith('All four keys fit | '), 'the keys');
      assert.strictEqual(/This card is healthy/.test(check), !other.length, 'healthy, or not');
      for (const k of other) if (a[k] && b[k]) assert(check.includes(`${a[k]} is ${b[k]} now`), `it forgets ${k}`); else assert(/profile is missing|new profile/.test(check) && /Before: .*Now: /.test(check), `it forgets ${k}`);
    });
  },
  async 'after Heal: what is broken, why the board stops, and what the text file can do'() {
    await everyDamage(({ was, now, mask, heal, titles, broken }) => {
      const has = (at, no) => fits(now, BLOCKS[no]) && two(now, at) > 0, amd = has(846, 3), intel = fits(now, BLOCKS[0]) && has(709, 1) && fits(now, BLOCKS[2]), file = JSON.stringify(numbers(was)) === JSON.stringify(numbers(CARD));
      assert(!/No complete copy/.test(heal) || !amd && !intel, 'a whole copy is left');
      assert.strictEqual(/AMD\u2019s copy is whole/.test(heal), broken.length > 0 && amd, 'is AMD\u2019s copy whole?');
      assert.strictEqual(/ text file /.test(heal), broken.length > 0 && file, 'the text file has the numbers of the stage card only');
      assert(!/ box /.test(heal), 'the maker prints only the first profile on the box');
      if (broken.join() === 'XMP header') assert(/Intel\u2019s Profile 1 is empty/.test(heal), 'why only the header stays');
      if (/second profile/.test(heal)) assert(broken.includes('Profile 2'), 'the second profile');
      if (/copy repairs/.test(titles)) assert(Object.keys(numbers(now)).some(k => mask >> (k.startsWith('AMD') ? 3 : +k.split(' ')[1]) & 1), `nothing was copied: ${titles}`);
      if (/names were lost/.test(heal)) assert(was.subarray(640, 704).some(Boolean), 'an empty header had no names');
    });
  },
  async 'two healings, and each number comes from another copy'() {
    const p = open(undefined, KINDS["another CL, and one profile of AMD's"]); await p.press('Connect');
    p.stick[719] ^= 0x55; await p.press('Check', 'heal'); await p.press('Heal'); assert.match(p.words, /CL 38 is 36 now\. The new number in Intel\u2019s part comes from AMD\u2019s copy/);
    p.stick[852] ^= 0x55; await p.press('Check', 'heal'); await p.press('Heal'); assert.match(p.words, /there is a new profile \| .*CL 38 is 36 now/);
    assert.match(p.words, /The new number in Intel\u2019s part comes from AMD\u2019s copy/); assert.match(p.words, /The board made AMD\u2019s new profile from Intel\u2019s copy/); assert.doesNotMatch(p.words, /in AMD\u2019s part|Intel\u2019s new profile/);
  },
  async 'the same card again, and then another one'() {
    const was = KINDS["1 of Intel's and 2 of AMD's"], p = open(undefined, was); await p.press('Connect'); p.stick[900] ^= 0x55;
    await p.press('Check', 'heal'); await p.press('Heal'); assert.match(p.title, /^A profile is missing now/);
    await p.press('Connect', 'connect'); await p.press('Check', 'heal'); assert.match(p.words, /^All four keys fit \| But a profile is missing\. Before: /);
    await p.press('1UD5-6000', 'connect'); await p.press('Check', 'heal'); assert.strictEqual(p.words, 'All four keys fit | This card is healthy.');
  },
};
(async () => {
  let bad = 0;
  for (const [name, test] of Object.entries(tests).filter(([n]) => n.includes(process.argv[2] || ''))) try { await test(); console.log(`ok   ${name}`); } catch (e) { bad++; console.log(`BAD  ${name}: ${e.message.split('\n').slice(0, 6).join('\n')}`); }
  console.log(`page: ${Object.keys(tests).length} cases, ${bad} failed`);
  process.exit(bad ? 1 : 0);
})();
