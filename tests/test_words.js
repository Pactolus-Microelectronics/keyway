/* What does the page say about the place where the cards are? "In the F-RAM" is only right when the board has just said so.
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

/* Opens the page. change(line, answers) gets every command and the practice board's answers, and returns what the board says. */
function open(change) {
  const ids = {}, body = tag('body'), find = id => ids[id] ??= tag(id);
  find('wk').append(tag('p')); find('link').append(tag('i'), tag('span')); find('acts').append(tag('button'));
  const box = { atob, Uint8Array, Uint16Array, String, setTimeout, clearTimeout, performance, console, location: { hostname: 'test' }, devicePixelRatio: 1,
    matchMedia: () => ({ matches: true, addEventListener() {} }), addEventListener() {}, requestAnimationFrame() {}, getComputedStyle: () => ({ color: '' }), ResizeObserver: nothing, AudioContext: nothing,
    document: { hidden: true, body, getElementById: find, createElement: tag, createElementNS: (_, t) => tag(t), querySelector: q => find('view').querySelector(q) ?? (q === 'header' ? body : null), querySelectorAll: q => find('view').querySelectorAll(q) } };
  vm.createContext(box);
  for (const f of ['core.js', 'cards.js', 'sim.js']) vm.runInContext(source[f], box);
  box.change = change;
  vm.runInContext('{ const run = PracticeBoard.prototype.exec; PracticeBoard.prototype.exec = function (line) { return change(line, run.call(this, line)); }; }', box);
  vm.runInContext(source['app.js'], box);
  const busy = () => find('acts').children[0].disabled, pause = ms => new Promise(r => setTimeout(r, ms));
  return {
    /* Presses a button, and waits until the page has nothing more to do. */
    async press(text, act) {
      await pause(20);
      if (act) find('acts').onclick({ target: { closest: () => ({ dataset: { a: act } }) } });
      const button = find('tools').querySelectorAll('button').find(b => b.textContent === text);
      assert(button && !button.disabled, `no button "${text}"`);
      button.onclick();
      for (const end = Date.now() + 9000; busy(); await pause(20)) assert(Date.now() < end, `"${text}" doesn't end`);
      for (let old; old !== (old = find('log').textContent); ) await pause(150);   // the log is written line by line
    },
    get title() { return find('say').textContent; }, get text() { return find('sub').textContent; }, get log() { return find('log').children.map(l => l.textContent); }, get chip() { return find('bus').textContent; }, get shelf() { return find('view').querySelector('.lib').textContent; },
  };
}
/* A board with the F-RAM (or without it), and what goes wrong with it. lostAt: the F-RAM is gone at this command's first access. */
function board({ fram = true, anew = 0, lostAt = '' }) {
  let there = fram;
  return (line, answers) => {
    const lost = there && lostAt && line.startsWith(lostAt) && answers.some(l => l.startsWith('~fram'));
    if (lost) { there = false; answers = ['~fram lost', ...answers]; }
    return answers.map(l => l.replace('"real":[]', `"real":${there ? '[3,4,5,6,7]' : '[3,4,5,7]'}`).replace('"mv":0,"typed":0', '"mv":1800,"typed":1800').replace(/"new":\d/, `"new":${anew}`).replace('"stays":0', `"stays":${+there}`));
  };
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
};
(async () => {
  let bad = 0;
  for (const [name, test] of Object.entries(tests)) try { await test(); console.log(`ok   ${name}`); } catch (e) { bad++; console.log(`BAD  ${name}: ${e.message.split('\n').slice(0, 6).join(' ')}`); }
  console.log(`page: ${Object.keys(tests).length} cases, ${bad} failed`);
  process.exit(bad ? 1 : 0);
})();
