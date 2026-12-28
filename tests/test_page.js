// Does the page tell the truth about the board? A real browser without a window plays the show, and a fake serial port
// does the harm. Needs Python, and Microsoft Edge or Chrome. Run: node tests/test_page.js [part of a name]
const assert = require('assert'), fs = require('fs'), net = require('net'), os = require('os'), path = require('path'), { spawn } = require('child_process'), { launch, sleep } = require('./fake/edge.js');
const ROOT = path.join(__dirname, '..'), CARD = fs.readFileSync(ROOT + '/cards/teamgroup-6000.spd'), BARE = '5,8,11,12', ALL = '3,5,6,7,8,9,10,11,12,13';
const python = process.platform === 'win32' ? 'python' : 'python3';
const SLOW = +process.env.KW_SLOW || 40; // how many ms a slow browser waits before each question, and again before it hears the answer
const until = async (true_, what, ms = 15000) => { for (const t = Date.now(); !await true_(); await sleep(30)) assert(Date.now() - t < ms, 'this never happened: ' + what); };
const freePort = () => new Promise(r => { const s = net.createServer().listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => r(port)); }); });

const BLOCKS = [['XMP header', 640, 64], ['Profile 1', 704, 64], ['Profile 2', 768, 64], ['EXPO', 832, 128]];
const crc = (c, at, len) => { let k = 0; for (let j = at; j < at + len; j++) { k ^= c[j] << 8; for (let b = 0; b < 8; b++) k = (k & 0x8000 ? k << 1 ^ 0x1021 : k << 1) & 0xffff; } return k; };
const broken = c => BLOCKS.filter(([, at, len]) => crc(c, at, len - 2) !== c.readUInt16LE(at + len - 2)).map(b => b[0]);
const speeds = c => [[709, 773], [846, 886]].map(places => places.map(at => c.readUInt16LE(at)).filter(Boolean).map(ps => Math.round(2e4 / ps) * 100)); // Intel's, and AMD's
/* The order, and what a person must do after it. The stick is set while the F-RAM is out, and nobody touches the F-RAM while USB is in. */
const NOW = 'Switch the 1.8 V off now: pull the board’s Mini-USB cable, or switch the stick off.';
const STEPS = ['Pull out the board’s Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.', 'Lift the F-RAM out.',
  'Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM’s empty place with the multimeter.', 'Pull USB out again, and put the F-RAM back.',
  'Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out.'];
const MEASURED = 'I measured at the F-RAM’s place, and it is between 1.71 and 1.89 V', NONE = 'No F-RAM belongs to this board', OFF = 'The 1.8 V is switched off';
const AFTER = 'After the steps at the top of this page, the button that ends this alarm appears here.';

/* One Keyway with a fake board, and a page in the browser. */
class Show {
  static async start(browser, { real = BARE, still = true, mv = '0 0' } = {}) {
    const s = new Show(); Show.all.push(s); s.browser = browser; s.port = await freePort(); s.alarm = path.join(os.tmpdir(), `keyway-alarm-${process.pid}-${s.port}.json`);
    await s.keyway(real, mv); await s.open(still);
    return s;
  }
  /* Starts keyway.py, also a second time while the page is open. ports: 'none' is a computer without the adapter. */
  async keyway(real, mv, ports = 'COM5=cp2102') {
    if (this.kw) { const gone = new Promise(r => this.kw.on('close', r)); this.kw.kill(); await gone; }
    this.said = ''; this.kw = spawn(python, ['-u', __dirname + '/fake/bench.py', 'start', '--quiet', '--http', this.port], { stdio: ['pipe', 'pipe', 'pipe'], env: { ...process.env, KW_PORTS: ports, KW_ALARM: this.alarm } });
    this.kw.stdout.on('data', d => this.said += d); this.kw.stderr.on('data', d => this.said += d);
    await this.hand('real ' + real); await this.hand('mv ' + mv);
    // The first start on a fresh computer is slow, and once 15 s weren't enough on GitHub. No test measures it: the limit only ends a hang.
    const begun = Date.now();
    try { await until(() => this.said.includes('Now try this'), 'keyway.py is ready', 60000); }
    catch (e) { throw new Error(`${e.message}. It said: ${this.said.trim() || 'nothing'}`); }
    if (Date.now() - begun > 10000) console.log(`      keyway.py needed ${Math.round((Date.now() - begun) / 1000)} s to start`);
  }
  async open(still = true) {
    this.page = await this.browser.open(`http://localhost:${this.port}/`, still);
    await until(() => this.page.eval(`document.readyState === 'complete' && !!document.querySelector('#tools button')`), 'the page'); await sleep(100); await this.idle();
  }
  hand(line) { this.kw.stdin.write(line + '\n'); return sleep(100); }
  async post(line) { return (await fetch(`http://127.0.0.1:${this.port}/api/cmd`, { method: 'POST', body: line })).json(); }
  async stick(place = 8) { return Buffer.from((await this.post('dump ' + place)).hex, 'hex'); }
  text(q) { return this.page.eval(`document.querySelector(${JSON.stringify(q)})?.textContent ?? ''`); }
  async words() { return await this.text('#say') + ' | ' + await this.text('#sub'); }
  red() { return this.page.eval(`document.querySelectorAll('.cells .x').length`); }
  idle() { return until(() => this.page.eval(`![...document.querySelectorAll('#acts button')].some(b => b.disabled)`), 'the page is done', 60000); }
  async act(n) { await this.page.eval(`document.querySelectorAll('#acts button')[${n - 1}].click()`); }
  async press(text) {
    assert(await this.page.eval(`(() => { const b = [...document.querySelectorAll('#tools button')].find(b => b.textContent.startsWith(${JSON.stringify(text)}) && !b.disabled); b?.click(); return !!b; })()`), `no button "${text}"`);
  }
  /* Waits until the page has heard everything up to now, and has played it. The board doesn't know the word "mark", so it does nothing, but
     the page writes it into its log, after all that came before. If the page has no stream just now, the mark is lost, and we send another one. */
  async heard() {
    await until(async () => {
      const mark = `mark ${this.marks = (this.marks || 0) + 1}`; await this.post(mark);
      for (const t = Date.now(); Date.now() - t < 5000; await sleep(30)) if (await this.page.eval(`[...document.querySelectorAll('#log code')].some(c => c.textContent === '> ${mark}')`)) return true;
    }, 'the page has heard everything', 40000);
    await this.idle();
  }
  /* As a person does it: a grey button is waited for. A page is grey for a moment when it looks at the card again, 0.3 s after another page has changed it. */
  async click(text) {
    for (const t = Date.now(); ; await sleep(30)) try { await this.press(text); break; } catch (e) { if (Date.now() - t > 5000) throw e; }
    await sleep(50); await this.idle();
  }
  /* Presses the main button also when it is grey. In one step: the page draws its buttons anew when it hears somebody's command, also the dump of stick(). */
  async anyway(text) {
    assert.strictEqual(await this.page.eval(`(b => { b.disabled = false; b.click(); return b.textContent; })(document.querySelector('#tools .go'))`), text); await sleep(50); await this.idle();
  }
  async back() { await until(async () => (await this.words()).startsWith('The board is back'), 'the page says that the board is back'); await this.idle(); }
  script(...args) { return new Promise(r => { let t = ''; const p = spawn(python, [ROOT + '/keyway.py', ...args, '--http', this.port]); p.stdout.on('data', d => t += d); p.stderr.on('data', d => t += d); p.on('close', code => r([code, t])); }); }
  /* What the page shows in act 3 must be what the board holds: a red square for each byte that isn't the factory's. */
  async honest(factory = CARD) {
    await this.act(3); await this.idle();
    const now = await this.stick(), right = [];
    for (let a = 640; a < 960; a++) right.push(`Byte ${a}: ${now[a].toString(16).toUpperCase().padStart(2, '0')}${now[a] !== factory[a] ? ' broken' : ''}`);
    assert.deepStrictEqual(await this.page.eval(`[...document.querySelectorAll('.cells i')].map(c => c.title + (c.classList.contains('x') ? ' broken' : ''))`), right);
    return right.filter(t => t.endsWith('broken')).length;
  }
  /* The ten small cards in the picture of the chip are as bright as on a page that connects just now. An empty place is dark. */
  async likeNew() {
    const cards = `(() => { const c = document.querySelector('#view canvas'), g = c.getContext('2d'), W = c.width / devicePixelRatio, H = c.height / devicePixelRatio, k = devicePixelRatio;
      const s = Math.min(W / 5 - 16, (H * .56 - 48) / 2), top = H - 2 * (s + 24), out = [];
      for (let i = 0; i < 10; i++) { const x = i % 5 * W / 5 + (W / 5 - s) / 2, y = top + (i / 5 | 0) * (s + 24), d = g.getImageData(x * k, y * k, s * k, s * k).data;
        out.push(d.reduce((n, v, j) => n + (j % 4 < 3 ? v : 0), 0) / d.length); }
      return out; })()`, old = this.page;
    await this.act(1); await this.idle(); const mine = await old.eval(cards);
    await this.open(); await this.click('Connect'); const other = await this.page.eval(cards); await this.page.close(); this.page = old;
    assert(other[1] > 1.2 * other[2], `the test looks at the wrong pixels: ${other}`); // here, place 1 has a card and place 2 hasn't
    assert(mine.every((v, i) => Math.abs(v - other[i]) < .1 * v), `an old picture of the chip: ${mine.map(Math.round)} is not ${other.map(Math.round)}`);
  }
  /* After Heal, the words must fit what is on the stick, whatever the core can heal. was: the card before the damage.
     tests/test_words.js does the same for more kinds of cards and for every number. */
  async truth(was, damaged, what) {
    const now = await this.stick(), bad = broken(now), words = await this.words(), and = l => l.length < 2 ? l[0] : l.slice(0, -1).join(', ') + ' and ' + l.at(-1);
    const say = (true_, why) => assert(true_, `${what}: ${why}: ${words}`), same = JSON.stringify(speeds(now)) === JSON.stringify(speeds(was)), but = (from, to) => now.subarray(from, to).equals(was.subarray(from, to));
    if (!damaged.length) return say(/^Nothing to repair/.test(words), 'nothing was broken');
    say(/healthy again/.test(words) === (!bad.length && same), 'healthy is only a card with all its keys and all its profiles');
    say(!/finer values/.test(words) || same && !bad.length && !but(704, 960), 'only the profiles can have finer values');
    say(/Every byte is the same/.test(words) === (!bad.length && but(640, 960)), 'every byte');
    say(!/both copies are broken/.test(words) && !/ has no | have no /.test(words), 'a healthy or a missing copy is not a broken one');
    if (bad.length) say(words.includes(`${and(bad)} ${bad.length > 1 ? 'are' : 'is'} still broken`), 'it names what is still broken');
    else if (speeds(now).flat().length < speeds(was).flat().length) say(/^A profile is missing now/.test(words) && speeds(was).flat().every(v => words.includes(v.toLocaleString('en-US'))), 'a profile is gone');
    else if (!same) say(new RegExp(`^Every key fits, but there ${speeds(now).flat().length - speeds(was).flat().length > 1 ? 'are new profiles' : 'is a new profile'} \\| Before: `).test(words), 'a profile is new');
  }
  async commands() { this.said = ''; await this.hand('commands'); await until(() => /^commands [^\n]*\n/m.test(this.said), 'the list of commands'); return JSON.parse(/^commands (.*)/m.exec(this.said)[1]); }
  async order() { return (await this.seen('#alarm')).replace(/\s+/g, ' ').trim(); }
  /* The steps under the red band, as far as a person can see them. */
  steps() { return this.page.eval(`[...document.querySelectorAll('.steps li')].filter(e => e.getClientRects().length).map(e => e.innerText)`); }
  /* What a person can see of a part of the page. text() also gives what is hidden. */
  seen(q) { return this.page.eval(`document.querySelector(${JSON.stringify(q)})?.innerText ?? ''`); }
  buttons() { return this.page.eval(`[...document.querySelectorAll('#alarm button')].filter(b => b.getClientRects().length).map(b => b.textContent)`); }
  /* A person presses a button in the red band. Returns if there was one. */
  confirm(text = '') { return this.page.eval(`(b => { b?.click(); return !!b; })([...document.querySelectorAll('#alarm button')].find(b => b.getClientRects().length && b.textContent.startsWith(${JSON.stringify(text)})))`); }
  /* Is the whole red band on the screen, line by line, above the title, and does it leave the buttons of the act free? Returns what is wrong. */
  async band(buttons = true) {
    return this.page.eval(`(e => { const r = e.getBoundingClientRect(), h = document.querySelector('h1').getBoundingClientRect(), out = [], walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
      if (r.height < 40 || r.width < innerWidth * .9 || r.top < -1 || r.bottom > innerHeight + 1) out.push('the band is at ' + [r.top, r.bottom, r.width].map(Math.round) + ' of ' + [innerHeight, innerWidth]);
      if (!scrollY && r.bottom > h.top + 1) out.push('the band is not above the title');
      if (r.height > innerHeight / 2) out.push('the band leaves no room to work: ' + Math.round(r.height) + ' of ' + innerHeight);
      if (parseFloat(getComputedStyle(e).fontSize) < 15) out.push('the letters are too small');
      while (walk.nextNode()) { const g = document.createRange(); g.selectNodeContents(walk.currentNode);
        for (const q of g.getClientRects()) if (q.width > 1) {
          if (q.top < r.top - 1 || q.bottom > r.bottom + 1 || q.left < r.left - 1 || q.right > r.right + 1) out.push('cut off: ' + walk.currentNode.data.slice(0, 40));
          else if (!e.contains(document.elementFromPoint((q.left + q.right) / 2, (q.top + q.bottom) / 2))) out.push('something covers: ' + walk.currentNode.data.slice(0, 40)); } }
      if (${buttons}) for (const b of document.querySelectorAll('#tools button')) { const q = b.getBoundingClientRect(); if (q.top < r.bottom && q.bottom > r.top) out.push('it covers the button ' + b.textContent); }
      return [...new Set(out)].join('; '); })(document.getElementById('alarm'))`);
  }
  /* Opens one tab more. The list has them all, the oldest one first. */
  async tab() { await this.open(); (this.tabs ??= []).push(this.page); await sleep(20); return this.page; }
  /* What a tab shows, only as far as a person can see it: "awake", or the words of the one that sleeps. */
  look(page) { return page.eval(`(s => s && s.getBoundingClientRect().height > 100 ? s.innerText.replace(/\\s+/g, ' ').trim() : 'awake')(document.getElementById('sleep'))`); }
  async asleep(...numbers) {
    const now = async () => (await Promise.all(this.tabs.map(async (p, i) => await this.look(p).catch(() => 'loading') === 'awake' ? 0 : i + 1))).filter(Boolean).join();
    await until(async () => await now() === numbers.join(), `only these tabs sleep: ${numbers}`);
  }
  /* The big lines of the log that speak of memory, without the small line below them. */
  memory() { return this.page.eval(`[...document.querySelectorAll('#log li')].map(l => l.firstChild.textContent).filter(t => /^(Read|Wrote) /.test(t))`); }
  dark() { return this.page.eval(`[...document.querySelectorAll('#weeks .real')].map(l => +l.dataset.w)`); }
  async end() { this.kw.kill(); fs.rmSync(this.alarm, { force: true }); await this.page.close(); }
}

Show.all = [];

const tests = {
  async 'after a restart, the page shows the card that the board holds now'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.click('Break 5');
    assert.strictEqual(await s.red(), 5);
    s.hand('restart'); await s.back();
    assert.match(await s.words(), /changed, and the page shows it now/);
    assert.strictEqual(await s.red(), 0); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'a card made here is gone after a restart, and the page knows it'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.click('Make it');
    assert.match(await s.text('.mk svg'), /WRITTEN/); assert.doesNotMatch(await s.text('.mk svg'), /NOT WRITTEN/);
    await s.hand('restart'); await s.back();
    assert.match(await s.text('.mk svg'), /NOT WRITTEN YET/);
    await s.act(4); assert.strictEqual(await s.page.eval(`[...document.querySelectorAll('#tools button')].find(b => b.textContent.startsWith('Rebuild')).disabled`), false);
    await s.likeNew(); assert.strictEqual(await s.text('.lib [aria-pressed=true]'), await s.text('.lib button'));
    return s;
  },
  async 'the same when another card was on the stick'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.click('Make it'); await s.act(1);
    await s.page.eval(`document.querySelector('.lib button').click()`); await sleep(50); await s.idle();
    await s.hand('restart'); await s.back(); await s.likeNew();
    return s;
  },
  async 'nothing old in the lists of numbers after a restart'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.click('Make it'); await s.act(2); await s.click('Decode');
    assert.match(await s.text('.facts'), /HOCAM/);
    await s.hand('restart'); await s.back(); assert.doesNotMatch(await s.text('.facts'), /HOCAM/);
    await s.act(5); await s.page.eval(`(t => { t.value = t.value.replace('cl = 38', 'cl = 36'); t.oninput(); })(document.getElementById('ofp'))`); await s.click('Write both');
    assert.match(await s.text('#match'), /\d+ of 320/);
    await s.hand('restart'); await s.back(); assert.strictEqual(await s.text('#match'), ''); assert.strictEqual(await s.text('.from b'), '\u2013');
    return s;
  },
  async 'only the adapter was out, and nothing changed'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.click('Break 5');
    await s.hand('pull'); await until(async () => (await s.words()).includes('cable is out'), 'the page says why'); await s.hand('plug'); await s.back();
    assert.match(await s.words(), /Do the last step again/); assert.strictEqual(await s.honest(), 5);
    await s.act(4); await s.click('Heal'); assert.strictEqual(await s.red(), 0);
    return s;
  },
  async 'the adapter goes out while the board writes a file'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.click('Break 5'); await s.act(4);
    await s.hand('plan {"r":"write"|pull'); await s.press('Rebuild'); await until(async () => await s.text('#link') === 'Connection lost', 'lost'); await s.hand('plug'); await s.back();
    assert.match(await s.words(), /changed, and the page shows it now/); assert.strictEqual(await s.red(), 0); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'the adapter goes out while the board makes a card'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6);
    await s.hand('plan {"r":"make"|pull'); await s.press('Make it'); await until(async () => await s.text('#link') === 'Connection lost', 'lost'); await s.hand('plug'); await s.back();
    assert.match(await s.words(), /changed, and the page shows it now/); assert.doesNotMatch(await s.text('.mk svg'), /NOT WRITTEN/); assert.match(await s.text('.mk svg'), /HOCAM-6000/);
    assert.strictEqual(await s.honest(await s.stick(7)), 0); await s.likeNew();
    return s;
  },
  async 'the adapter goes out while the file is still on its way'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.click('Break 5'); await s.act(4);
    await s.hand('plan {"r":"src","n":24|pull'); await s.press('Rebuild'); await until(async () => await s.text('#link') === 'Connection lost', 'lost'); await s.hand('plug'); await s.back();
    assert.match(await s.words(), /Do the last step again/); assert.strictEqual(await s.honest(), 5);
    await s.act(4); await s.click('Rebuild'); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'the blue button changes the card while the adapter is out'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.click('Make it'); const made = await s.stick(7);
    await s.act(1); await s.page.eval(`document.querySelector('.lib button').click()`); await sleep(50); await s.idle();
    await s.hand('pull'); await s.hand('alone plug 7'); await s.hand('alone poke 900 11'); await s.hand('plug'); await s.back();
    assert.match(await s.words(), /changed, and the page shows it now/); assert.strictEqual(await s.honest(made), 1);
    return s;
  },
  async 'somebody heals the card just when the page looks at it again'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.click('Break 5');
    await s.hand('pull'); await s.hand('alone poke 900 11'); await s.hand('after dump 8|heal'); await s.hand('plug');
    await until(async () => /healthy again/.test(await s.words()), 'the page shows the healing'); await s.idle();
    assert.match(await s.words(), /Every byte is the same as before the damage/); assert.strictEqual(await s.red(), 0); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'somebody breaks the card just when the page looks at it again'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.click('Make it'); await s.act(3);
    await s.hand('after dump 8|poke 900 11'); await s.hand('restart');
    await until(async () => /^Byte 900 is broken/.test(await s.words()), 'the page shows the broken byte'); await s.idle();
    assert.strictEqual(await s.red(), 1); assert.strictEqual(await s.honest(), 1);
    return s;
  },
  async 'the board comes back before anybody pressed Connect'(b) {
    const s = await Show.start(b); await s.hand('pull'); await until(async () => (await s.words()).startsWith('Connection lost'), 'lost'); await s.hand('plug'); await s.back();
    assert.strictEqual(await s.text('#link'), 'Real board'); await s.click('Connect'); assert.match(await s.words(), /places are in use/);
    return s;
  },
  async 'keyway.py starts again without the adapter, and later with it'(b) {
    const s = await Show.start(b, { real: ALL }), link = t => until(async () => (await s.text('#link')).includes(t), 'the page says: ' + t);
    await link('Real board'); await s.click('Connect'); await s.act(3); await s.post('poke 900 11'); await until(async () => await s.red() === 1, 'the red square'); assert((await s.dark()).includes(6));
    await s.keyway(BARE, '0 0', 'none'); await link('Practice board, script ready'); await s.idle();
    assert.match(await s.words(), /^The page plays the board itself now \| keyway\.py has started again without the adapter\. .*Press Connect\.$/); assert.deepStrictEqual(await s.dark(), []); assert.doesNotMatch(await s.text('#wk'), /Dark means real/);
    await s.act(3); await assert.rejects(s.press('Break 5')); await s.act(1); // nothing of the old board can be broken or healed any more
    await s.click('Connect'); assert.match(await s.words(), /^\d+ places are in use/); assert.strictEqual(await s.honest(), 0); // how many: the page can have more cards than the public one
    await s.keyway(BARE, '0 0'); await link('Real board'); await s.idle(); assert.match(await s.words(), /^The real board is there now \| .*Press Connect\.$/);
    await s.click('Connect'); assert.strictEqual(await s.honest(), 0); assert.deepStrictEqual(await s.dark(), [5, 8, 11, 12]);
    return s;
  },
  async 'two pages: each one shows what the other has done to the card'(b) {
    const s = await Show.start(b), one = s.page, use = p => { s.page = p; }; await s.click('Connect'); await s.act(4);
    await s.open(); const two = s.page; await s.click('Connect'); await s.act(4);
    const other = /^The card on the stick has changed \| Another page did that, and this page shows it now\.$/, seen = async (p, n) => { use(p); await until(async () => other.test(await s.words()) && await s.red() === n, `the other page shows ${n} red squares`); await s.idle(); };
    // 22 bytes in one message: they reach the page together, on a slow computer too. The page looks once for all of them, and not once for each.
    await one.eval(`window.looks = 0; { const real = window.fetch; window.fetch = (...a) => { looks += a[1]?.body === 'map'; return real(...a); }; } 0`);
    await two.eval(`fetch('/api/cmd', { method: 'POST', body: ${JSON.stringify([...Array(22)].map((_, i) => `poke ${704 + 11 * i} 55`).join('\n'))} }).then(r => r.json())`);
    await seen(one, 22); assert.strictEqual(await one.eval('looks'), 1); await seen(two, 22); await s.press('Rebuild'); await seen(one, 0); await s.click('Check'); assert.match(await s.words(), /This card is healthy/);
    await s.act(3); await s.click('Break 5'); await seen(two, 5); await s.click('Heal'); assert.match(await s.words(), /healthy again/); await seen(one, 0);
    // The other page's Check changes nothing, so these words stay. A page that shows no card yet says nothing either.
    await s.click('Check'); const words = await s.words(); use(two); await s.click('Check'); await sleep(600); use(one); assert.strictEqual(await s.words(), words);
    await s.act(6); await one.eval(`{ const n = document.getElementById('nm'); n.focus(); n.value = 'MERT'; } 0`); await s.open(); const three = s.page, hello = await s.words();
    use(two); await s.act(3); await s.click('Break 5'); await seen(one, 5); assert.strictEqual(await one.eval(`document.getElementById('nm').value`), 'MERT', 'the name that somebody types stays');
    use(three); assert.strictEqual(await s.words(), hello);
    await one.close(); await two.close(); return s;
  },
  async 'two pages: what happened before Connect doesn’t count'(b) {
    const s = await Show.start(b), one = s.page, use = p => { s.page = p; }; await s.open(); const two = s.page; await s.click('Connect'); await s.act(3);
    await two.eval(`fetch('/api/cmd', { method: 'POST', body: 'plug 1' }).then(r => r.json())`); use(one); await s.heard();
    await s.click('Connect'); await s.act(4); use(two); await s.click('Break 5'); use(one); await until(async () => await s.red() === 5, 'the damage'); await s.idle();
    await s.click('Heal'); assert.match(await s.words(), /^The card is healthy again/); await two.close(); return s;
  },
  async 'a restart while an act is still drawing'(b) {
    const s = await Show.start(b, { still: false }); await s.click('Connect'); await s.act(6); await s.press('Make it');
    await until(async () => (await s.words()).startsWith('Writing a card'), 'the act begins'); await s.hand('restart'); await s.back();
    assert.match(await s.words(), /changed, and the page shows it now/); assert.match(await s.text('.mk svg'), /NOT WRITTEN YET/); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'a script and the blue button while the page looks at the board again'(b) {
    const s = await Show.start(b, { still: false }); await s.click('Connect'); await s.act(3); await s.click('Break 5');
    for (let i = 0; i < 3; i++) {
      s.hand('restart'); s.hand('press plug 1'); s.hand('press check');
      await until(async () => (await s.script('break', '--seed', 7 + i))[0] === 0, 'the script'); await s.heard();
      assert.strictEqual(await s.honest(), 5);
    }
    return s;
  },
  async 'the page and a script send a file at the same time'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(5); await s.hand('slow 15');
    await s.page.eval(`(f => { const late = () => new Promise(r => setTimeout(r, ${SLOW})); window.fetch = async (...a) => { await late(); const r = await f(...a); await late(); return r; }; })(window.fetch);
      window.titles = []; new MutationObserver(() => titles.push(document.getElementById('say').textContent)).observe(document.getElementById('say'), { childList: true }); 0`); // a slow browser
    for (let i = 0; i < 4; i++) {
      const other = s.script('write', ROOT + '/cards/teamgroup-6000.ofp.toml'); await sleep(60 * i); await s.press('Write both');
      const [code, said] = await other; assert.strictEqual(code, 0, said); await sleep(100); await s.idle();
      assert.doesNotMatch(await s.page.eval('titles.join()'), /refused|said no|wrong/); assert.match(await s.words(), /One open file, both formats/); assert.strictEqual(await s.honest(), 0); await s.act(5);
    }
    return s;
  },
  async 'the page hears its answer when a script’s file has already begun'(b) {
    const s = await Show.start(b), box = () => s.page.eval(`document.getElementById('ofp').value`); await s.click('Connect'); await s.act(5);
    // The answer to the first write waits in the page until it has heard five lines of the script's file. On a slow computer, this happens by itself.
    await s.page.eval(`{ const parse = JSON.parse, real = window.fetch; let n = 0, go; const five = new Promise(r => go = r); window.wrote = false;
      JSON.parse = t => { const m = parse(t); if (m?.from === 'script' && m.cmd.startsWith('src ') && ++n === 5) go(); return m; };
      window.fetch = async (...a) => { const r = await real(...a); if (wrote || !a[1]?.body?.endsWith('\\nwrite')) return r; const j = await r.json(); window.wrote = true; await five; return { json: async () => j }; }; } 0`);
    await s.press('Write both'); await until(() => s.page.eval('wrote'), 'the board has written the file of the page');
    const [code, said] = await s.script('write', ROOT + '/cards/teamgroup-6000.ofp.toml'); assert.strictEqual(code, 0, said); await sleep(100); await s.idle();
    const file = fs.readFileSync(ROOT + '/cards/teamgroup-6000.ofp.toml', 'utf8').split(/\r?\n/).filter(l => l && l[0] !== '#').join('\n');
    assert.strictEqual((await box()).trim(), file); await s.click('Write both'); assert.match(await s.words(), /One open file, both formats/);
    return s;
  },
  async 'a script’s file that the board refuses stays away from the page'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(5); const before = await s.page.eval(`document.getElementById('ofp').value`), words = await s.words();
    const file = path.join(os.tmpdir(), `keyway-bad-${process.pid}.toml`); fs.writeFileSync(file, 'ofp = "0.1"\n[[profile]]\ncolour = 3\n');
    const [code, said] = await s.script('write', file); fs.rmSync(file); assert.strictEqual(code, 1); assert.match(said, /line 3/); await sleep(300); await s.idle();
    assert.strictEqual(await s.page.eval(`document.getElementById('ofp').value`), before); assert.strictEqual(await s.words(), words); assert.match(await s.text('#log'), /refused the script’s file/);
    await s.click('Write both'); assert.match(await s.words(), /One open file, both formats/);
    return s;
  },
  async 'the page hears only the end of a script’s file'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(5); await s.hand('slow 60');
    const other = s.script('write', ROOT + '/cards/teamgroup-6000.ofp.toml'); await until(async () => /src trcd/.test(await s.text('#log')), 'the file has begun');
    await s.hand('hang up');
    const [code, said] = await other; assert.strictEqual(code, 0, said); await sleep(200); await s.idle();
    assert.match(await s.page.eval(`document.getElementById('ofp').value`), /^ofp = "0.1"[^]*speed = 6000[^]*speed = 5600/); await s.click('Write both'); assert.doesNotMatch(await s.words(), /refused/); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  /* The box in act 5 shows what "Write both formats" sends. What a person has typed there goes only when that person wants it. */
  async 'nobody takes away what a person has typed'(b) {
    const s = await Show.start(b), box = () => s.page.eval(`document.getElementById('ofp').value`), other = 'The card on the board is another one now. The text that you typed stays.';
    const type = (from, to) => s.page.eval(`{ const t = document.getElementById('ofp'); t.focus(); t.value = t.value.replace(${JSON.stringify(from)}, ${JSON.stringify(to)}); t.setSelectionRange(5, 5); t.oninput(); } 0`);
    const cl = async () => { const c = await s.stick(); return Math.round(c.readUInt16LE(717) / c.readUInt16LE(709)); }, heard = async t => { await until(async () => (await s.words()).includes(t), t); await s.idle(); };
    const file = path.join(os.tmpdir(), `keyway-other-${process.pid}.toml`); fs.writeFileSync(file, fs.readFileSync(ROOT + '/cards/teamgroup-6000.ofp.toml', 'utf8').replace('cl = 38', 'cl = 44'));
    const write = async () => { const [code, said] = await s.script('write', file); assert.strictEqual(code, 0, said); };
    await s.click('Connect'); await s.act(5); await write(); await heard('all four keys fit'); assert.match(await box(), /^cl = 44/m); // nobody has typed, so the box follows the board
    await s.hand('press plug 1'); await heard('is on the stick'); assert.match(await box(), /^cl = 38/m); assert(!(await s.words()).includes('stays'));
    await type('cl = 38', 'cl = 40'); const mine = await box(); assert.match(mine, /^cl = 40/m);
    await s.hand('press plug 1'); await heard(other); assert.strictEqual(await box(), mine);
    await s.click('Write both'); assert.strictEqual(await box(), mine); assert.strictEqual(await cl(), 40); assert(!(await s.words()).includes('stays'));
    await s.page.eval(`document.getElementById('ofp').setSelectionRange(5, 5)`); await write(); await heard(other); assert.strictEqual(await box(), mine); assert.strictEqual(await cl(), 44);
    assert.deepStrictEqual(await s.page.eval(`(t => [document.activeElement === t, t.selectionStart, t.selectionEnd])(document.getElementById('ofp'))`), [true, 5, 5], 'the cursor stays, too');
    await s.post('file'); await sleep(300); await s.idle(); assert.strictEqual(await box(), mine);
    await s.act(6); await s.click('Make it'); assert((await s.words()).includes('The text that you typed in act 5 stays.')); await s.act(5); assert.strictEqual(await box(), mine);
    await s.press('Write both'); await sleep(200); await type('cl = 40', 'cl = 42'); await s.idle(); assert.match(await box(), /^cl = 42/m); assert.strictEqual(await cl(), 40); // typed while the page still shows the writing
    await s.click('Write both'); assert.strictEqual(await cl(), 42);
    await s.click('Read card'); assert.match(await box(), /^cl = 42/m); assert.notStrictEqual(await box(), mine); await s.click('Start over'); assert.match(await box(), /^cl = 38/m); // the person's own buttons
    fs.rmSync(file); return s;
  },
  async 'a file that the board refuses'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(5);
    const type = t => s.page.eval(`(t => { t.value = ${JSON.stringify(t)}; t.oninput(); })(document.getElementById('ofp'))`);
    await type('# mine\n\nofp = "0.1"\n[[profile]]\ncolour = 3\n'); await s.click('Write both'); assert.match(await s.words(), /^Line 5 was refused/);
    await type('x'.repeat(400) + '\n' + ('y'.repeat(400) + '\n').repeat(800)); await s.click('Write both'); assert.match(await s.words(), /too long for the board/);
    assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'without the F-RAM, the page says so'(b) {
    const s = await Show.start(b); assert.match(await s.words(), /^Connect to the board/); assert.match(await s.text('#wk'), /4 of 11 weeks run on the real chip/);
    assert.match(await s.text('#sub'), /^The F-RAM is one chip/); await s.click('Connect'); assert.match(await s.words(), /^6 places are in use \| The board holds 1 real RAM card, /); assert.doesNotMatch(await s.words(), /F-RAM holds/);
    await s.act(3); await s.post('poke 900 11'); await sleep(300); const said = await s.memory(); assert(said.includes('Wrote 1 byte to ordinary memory') && said.includes('Read 1,024 bytes from ordinary memory'), said.join(' | ')); assert.deepStrictEqual(said.filter(t => /F-RAM/.test(t)), []);
    assert.match(await s.text('#log'), /It stands in for the F-RAM/);
    await s.act(6); await s.click('Make it'); await sleep(300);
    assert.deepStrictEqual(await s.dark(), [5, 8, 11, 12]); assert.match(await s.text('#wk'), /4 of 11 weeks run on the real chip/);
    return s;
  },
  async 'the picture of the chip has the four lights, and nobody speaks of a note'(b) { // no piezo is connected. The sounds come from the laptop
    const s = await Show.start(b, { real: ALL }); await s.click('Connect'); await s.act(3); await s.post('check'); await s.post('test'); await s.heard();
    assert.match(await s.text('#log'), /EXPO light on.*TIM4 channel 4 on pin PD15/s); assert.strictEqual(/piezo|buzzer|TIM3|PC6|Note of|lights, sound/i.exec(await s.page.eval('document.body.textContent'))?.[0], undefined);
    const [words, out] = await s.page.eval(`(() => { const box = [...document.querySelectorAll('#bus rect')].map(e => e.getBBox()), words = [...document.querySelectorAll('#bus text')];
      return [words.map(e => e.textContent), words.filter(e => { const t = e.getBBox(), in_ = box.some(r => t.x >= r.x && t.x + t.width <= r.x + r.width && t.y >= r.y && t.y + t.height <= r.y + r.height), off = box.every(r => t.x + t.width <= r.x || t.x >= r.x + r.width || t.y + t.height <= r.y || t.y >= r.y + r.height); return !in_ && !off; }).map(e => e.textContent)]; })()`);
    assert.deepStrictEqual(words, ['Laptop', 'this page', 'STM32', 'C and Rust', 'F-RAM', '2 MB', 'Lights', 'TIM4', 'USART2', 'SPI2']); assert.deepStrictEqual(out, []); // and no word touches the edge of a box
    return s;
  },
  async 'with the F-RAM, and then it is gone'(b) {
    const s = await Show.start(b, { real: ALL }); await s.click('Connect'); assert.match(await s.words(), /^6 of 2,048 places are in use \| The F-RAM holds 1 real RAM card, /);
    await s.heard(); assert.match(await s.text('#wk'), /10 of 11 weeks run on the real chip/); assert((await s.dark()).includes(6));
    await s.post('poke 900 11'); await s.heard(); const said = await s.memory(); assert(said.includes('Wrote 1 byte to the F-RAM')); assert.deepStrictEqual(said.filter(t => !/F-RAM$/.test(t)), []); assert.doesNotMatch(await s.text('#log'), /stands in/);
    await s.hand('gone make'); await s.act(6); await s.click('Make it'); assert.match(await s.words(), /exists.*With the real F-RAM it would stay/);
    await s.post('poke 901 11'); await s.heard(); assert.match((await s.memory())[0], /ordinary memory$/); assert.match(await s.text('#wk'), /4 of 11 weeks run on the real chip/); assert.deepStrictEqual((await s.dark()).filter(w => ![5, 8, 11, 12].includes(w)), []);
    return s;
  },
  async 'a voltage that is too high stands above everything, and the first order is to switch the 1.8 V off'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 1800' });
    await until(async () => await s.order() === `${NOW} Now the board reads 2,600 mV. The highest was 2,600 mV, and above 2,400 mV the F-RAM can break. ${AFTER}`, 'the order, before anybody has pressed a button');
    assert.deepStrictEqual(await s.steps(), STEPS);
    assert.doesNotMatch(await s.order(), /unplug|black button|not help/i); // USB in starts the board again anyway, and pulling it helps
    assert.strictEqual(await s.page.eval(`document.getElementById('alarm').nextElementSibling.className`), 'steps'); // right under the band
    await s.click('Connect'); for (const n of [1, 2, 3, 4, 5, 6]) { await s.act(n); assert.match(await s.order(), /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\./); assert.strictEqual(await s.band(), '', 'act ' + n); }
    assert.strictEqual(await s.confirm(), false, 'nobody can end it while it is high');
    return s;
  },
  async 'the alarm begins above 1,890 mV'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1890 1800' }); await s.click('Connect'); assert.strictEqual(await s.order(), '');
    await s.hand('mv 1891 1800'); await s.post('hello'); await until(async () => /^Switch .* reads 1,891 mV/.test(await s.order()), 'the order at 1,891 mV'); return s;
  },
  async 'no reading ends the order, and a person does, on every page'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '0 0' }), one = s.page, says = async (r, what) => { await until(async () => r.test(await s.order()), what); assert.strictEqual(await s.band(), '', what); };
    const reads = now => new RegExp(`^${NOW.replaceAll('.', '\\.')} ${now} The highest was 2,600 mV\\. A loose contact can make a high voltage look low, so only the multimeter can tell\\. Press “I measured” only after the steps at the top of this page\\.`);
    await s.hand('old'); await s.hand('mv 2600 1800'); await s.hand('every 0.3'); await says(/^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. Now the board reads 2,600 mV/, 'the order');
    for (const mv of ['1,409', '0', '1,800']) { await s.hand(`mv ${mv.replace(',', '')} 1800`); await says(reads(mv !== '0' ? `Now the board reads ${mv} mV\\.` : 'Now it is not measured\\.'), 'nobody clicks here, and it reads ' + mv); assert.doesNotMatch(await s.order(), /\b0 mV/); }
    await s.open(); const two = s.page; await says(reads('Now the board reads 1,800 mV\\.'), 'a page that comes later');
    await s.hand('pull'); await says(/^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. There is no number from the board now\. The highest was 2,600 mV.* After the steps at the top of this page, the button that ends this alarm appears here\.$/, 'the cable is out'); assert.deepStrictEqual(await s.steps(), STEPS); assert.strictEqual(await s.confirm(), false, 'no number is not a good number');
    await two.close(); await s.open(); await says(/There is no number/, 'a page that is loaded while the cable is out');
    await s.hand('mv 1500 1800'); await s.hand('plug'); await says(reads('Now the board reads 1,500 mV\\.'), 'the board is back');
    assert.deepStrictEqual(await s.buttons(), [MEASURED]); assert.deepStrictEqual(await s.steps(), STEPS); assert(await s.confirm());
    for (const page of [s.page, one]) { s.page = page; await until(async () => await s.order() === '', 'a person has ended it, on both pages'); assert.strictEqual(await s.page.eval(`document.getElementById('alarm').getBoundingClientRect().height`), 0); assert.deepStrictEqual(await s.steps(), []); }
    await s.hand('mv 2500 1800'); await says(/^Switch .* reads 2,500 mV/, 'and it is high again');
    return s;
  },
  async 'high for a moment between two questions: the order stands until the black button and a person'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1800 1800' }); await s.click('Connect'); assert.strictEqual(await s.text('#alarm'), '', 'no word of it is in the page, not even a hidden one'); await s.hand('mute'); await s.hand('every 1'); const hellos = async () => (await s.commands()).filter(c => c === 'hello').length;
    await s.hand('mv 2600 1800'); await sleep(100); await s.hand('mv 1800 1800');
    await until(async () => /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. Now the board reads 1,800 mV\. The highest was 2,600 mV.* After the steps at the top of this page, the button that ends this alarm appears here\.$/.test(await s.order()), 'the board has measured it all by itself');
    const n = await hellos(); await until(async () => await hellos() > n + 2, 'more good answers'); assert.deepStrictEqual(await s.buttons(), []); assert.match(await s.order(), /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\./);
    await s.hand('restart'); await until(() => s.confirm('I measured'), 'the button is there after the black button'); await until(async () => await s.text('#alarm') === '', 'the end');
    const m = await hellos(); await until(async () => await hellos() > m + 2, 'more good answers'); assert.strictEqual(await s.order(), '', 'no later answer brings it back');
    return s;
  },
  async 'the five steps end at the button, with a stick that gets its power from the board'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 1800' }), says = (now, what) => until(async () => (await s.order()).startsWith(`${NOW} ${now} `), what), hellos = async () => (await s.commands()).filter(c => c === 'hello').length;
    const nothing = async what => { const n = await hellos(); await until(async () => await hellos() > n + 2, 'more answers'); assert.deepStrictEqual(await s.buttons(), [], what); assert.deepStrictEqual(await s.steps(), STEPS, what); };
    await s.hand('every 0.3'); await says('Now the board reads 2,600 mV.', 'the order');
    await s.hand('dark'); await says('There is no number from the board now.', 'step 1, USB is out. The CP2102 has a cable of its own'); assert.deepStrictEqual([await s.buttons(), await s.steps()], [[], STEPS]);
    await s.hand('restart'); await says('Now the board reads 2,600 mV.', 'step 3, USB is in, and the stick stands where it stood'); await nothing('it is still high');
    await s.hand('mv 1800 1800'); await says('Now the board reads 1,800 mV.', 'step 3, the stick is set'); await nothing('since this start it was high once');
    await s.hand('dark'); await says('There is no number from the board now.', 'step 4, USB is out again'); assert.deepStrictEqual(await s.buttons(), []);
    await s.hand('restart'); await until(async () => (await s.buttons()).length, 'step 5, USB is in, and the button is there without the black button'); assert.deepStrictEqual(await s.buttons(), [MEASURED]);
    assert(await s.confirm()); await until(async () => await s.order() === '', 'the end'); assert(!fs.existsSync(s.alarm));
    return s;
  },
  async 'without an F-RAM nobody has to claim a measurement'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 0' }); await until(async () => /^Switch/.test(await s.order()), 'the order, from a damp finger'); assert.deepStrictEqual(await s.buttons(), []);
    assert((await s.order()).endsWith(` ${AFTER} No F-RAM belongs to this board? Then just switch the stick off and press the black button, and a button for that appears here.`)); assert.deepStrictEqual(await s.steps(), STEPS); // perhaps there is one, and nobody has typed its voltage yet
    await s.hand('mv 0 0'); await s.hand('restart'); await until(async () => (await s.buttons()).length === 2, 'two buttons'); assert.deepStrictEqual(await s.buttons(), [MEASURED, NONE]); assert.match(await s.order(), /Now it is not measured\./); assert.strictEqual(await s.band(), '');
    assert(await s.confirm(NONE)); await until(async () => await s.order() === '', 'the end'); assert(!fs.existsSync(s.alarm));
    return s;
  },
  async 'while the order stands, nothing else says what to do with the F-RAM'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 0' }), ADVICE = /black button|flash\.sh|stays locked|too low|multimeter|locks are open/i, calm = async what => assert.doesNotMatch(await s.seen('main'), ADVICE, what);
    await s.hand('old'); await until(async () => /^Switch/.test(await s.order()), 'the order');
    for (const mv of ['2600 0', '2600 1800', '1500 1800', '1000 0', '1800 1800', '0 0']) { await s.hand('mv ' + mv); await s.act(1); await s.click('Connect'); assert.match(await s.words(), /places are in use/); assert.match(await s.order(), /^Switch/); await calm('Connect at ' + mv); }
    await s.hand('mv 1800 1800'); await s.hand('real ' + ALL); await s.click('Connect'); await s.hand('real 5,7,8,11,12'); await s.hand('plan |~fram lost\\n'); await s.post('hello');
    await until(async () => /The F-RAM is out of use now/.test(await s.words()), 'the page says it'); await s.idle(); await calm('the F-RAM is lost'); assert.match(await s.seen('#stage'), /ordinary memory stands in for it/);
    await until(() => s.confirm(), 'a person ends it'); await until(async () => await s.order() === '', 'the end'); assert.match(await s.seen('#stage'), /press the black button: the board starts again/); // and now it is good advice
    await s.hand('mv 1800 0'); await s.click('Connect'); assert.match(await s.seen('#sub'), /stays locked: nobody has typed/);
    return s;
  },
  async 'a number that is never quite still disturbs nobody'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1800 1800' }), focus = () => s.page.eval(`document.activeElement?.closest('#alarm') ? document.activeElement.textContent : ''`); await s.hand('old');
    await s.hand('mv 2600 1800'); await s.hand('every 0.3'); await until(async () => /^Switch/.test(await s.order()), 'the order');
    assert.strictEqual(await s.page.eval(`[...document.querySelectorAll('[role=alert]')].map(e => e.textContent).join()`), NOW, 'a screen reader reads the order, and not each new number');
    await s.page.eval(`window.read = 0; for (const e of document.querySelectorAll('[role=alert]')) new MutationObserver(l => read += l.length).observe(e, { subtree: true, childList: true, characterData: true, attributes: true }); 0`);
    await s.hand('mv 1800 1800'); await until(async () => (await s.buttons()).length, 'the button'); await s.page.eval(`document.querySelector('#alarm button').focus(); 0`); const mine = await focus(); assert.match(mine, /^I measured/);
    for (const mv of [1801, 1799, 1800]) { await s.hand(`mv ${mv} 1800`); await until(async () => (await s.order()).includes(`reads ${mv.toLocaleString('en-US')} mV`), 'the new number'); assert.strictEqual(await focus(), mine); }
    await s.hand('plan "mv":|x'); await sleep(1200); assert.strictEqual(await focus(), mine, 'one damaged answer does not take the button away'); assert.strictEqual(await s.page.eval('read'), 0);
    await s.hand('pull'); await until(async () => /There is no number/.test(await s.order()), 'the cable is out'); assert.deepStrictEqual(await s.buttons(), []); assert.strictEqual(await s.page.eval('read'), 0);
    return s;
  },
  async 'every word in the red band can be read'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 0' }); await s.hand('old'); await s.hand('mv 1800 0'); await s.post('hello'); await until(async () => (await s.buttons()).length === 2, 'both buttons');
    const weak = await s.page.eval(`(() => {
      const rgb = t => (t.match(/[\\d.]+/g) || []).map(Number), light = c => { const [r, g, b] = c.map(v => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); return .2126 * r + .7152 * g + .0722 * b; };
      const ground = e => { for (; e; e = e.parentElement) { const c = rgb(getComputedStyle(e).backgroundColor); if (c.length === 3 || c[3] === 1) return c; if (c[3]) throw Error('half transparent'); } return [255, 255, 255]; };
      const out = []; let n = 0;
      for (const part of document.querySelectorAll('#alarm, .steps')) for (const walk = document.createTreeWalker(part, NodeFilter.SHOW_TEXT); walk.nextNode();) { const e = walk.currentNode.parentElement; if (!walk.currentNode.data.trim() || !e.getClientRects().length) continue; n++;
        const a = light(rgb(getComputedStyle(e).color).slice(0, 3)), b = light(ground(e)), k = (Math.max(a, b) + .05) / (Math.min(a, b) + .05); if (k < 4.5) out.push(k.toFixed(1) + ': ' + walk.currentNode.data.slice(0, 30)); }
      return [n, ...out]; })()`);
    assert.deepStrictEqual(weak, [9]); // the order, the words below it, two buttons, and five steps. WCAG 2 asks for 4.5 to 1
    return s;
  },
  async 'keyway.py starts again during the order'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 1800' }); await until(async () => /^Switch/.test(await s.order()), 'the order'); await s.page.close(); // no page can tell the new one
    await s.keyway('5,7,8,11,12', '1800 1800'); await s.open(); await until(async () => /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. Now the board reads 1,800 mV\. The highest was 2,600 mV\./.test(await s.order()), 'the order stands');
    assert(await s.confirm()); await until(async () => await s.order() === '', 'the end'); await s.keyway('5,7,8,11,12', '1800 1800'); await sleep(1500); assert.strictEqual(await s.order(), '');
    return s;
  },
  async 'the practice board can put the order away, and the real board brings it back'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 1800' }), one = s.page, link = t => until(async () => (await s.text('#link')).includes(t), 'the page says: ' + t); await until(async () => /^Switch/.test(await s.order()), 'the order');
    await s.keyway(BARE, '0 0', 'none'); await link('Practice board'); await until(async () => (await s.buttons()).length, 'a button'); assert.deepStrictEqual(await s.buttons(), [OFF]);
    assert.match(await s.order(), /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. The highest was 2,600 mV, and above 2,400 mV the F-RAM can break\. This is not the real board, so the order comes back when that one is connected\. The 1\.8 V is switched off$/); assert.deepStrictEqual(await s.steps(), []); assert.strictEqual(await s.band(), '');
    await s.open(); const two = s.page; await until(() => s.confirm(), 'the button on another page'); for (const p of [one, two]) { s.page = p; await until(async () => await s.order() === '', 'it is gone on both'); }
    await s.click('Connect'); assert.match(await s.words(), /places are in use/); await s.act(3); await s.press('Check the card'); await s.idle(); assert.strictEqual(await s.order(), '', 'the show goes on, and it stays away'); assert(fs.existsSync(s.alarm)); await one.close();
    await s.keyway('5,7,8,11,12', '1800 1800'); await link('Real board'); await until(async () => /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\. Now the board reads 1,800 mV\. The highest was 2,600 mV\./.test(await s.order()), 'the order is back');
    assert(await s.confirm('I measured')); await until(async () => await s.order() === '', 'the end');
    return s;
  },
  async 'the order stays in sight when a person scrolls, also at 200 percent'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1800 0' }), wrong = []; await s.hand('old'); await s.click('Connect');
    for (const [w, h, scale] of [[1400, 900, 1], [1024, 768, 1], [1280, 590, 1], [1024, 640, 1], [390, 844, 1], [512, 384, 2], [768, 432, 2], [960, 540, 2]]) for (const act of [3, 4, 5, 6]) {
      const check = async (what, buttons) => { const bad = await s.band(buttons); if (bad) wrong.push(`${w}x${h}, act ${act}, ${what}: ${bad}`); };
      await s.page.size(w, h, scale); await s.act(act); // the person has scrolled just so far that the first button is on the screen
      await s.page.eval(`document.querySelector('#tools button').scrollIntoView({ block: 'nearest' }); 0`); await sleep(50);
      await s.hand('mv 2600 0'); await s.post('hello'); await until(async () => /^Switch/.test(await s.order()), 'the order'); await sleep(50); await check('it is high', true);
      for (const y of [0, 200, 99999]) { await s.page.eval(`scrollTo(0, ${y})`); await sleep(30); await check('scrolled to ' + y, y === 0); }
      await s.page.eval(`document.querySelector('#tools button').scrollIntoView({ block: 'nearest' }); 0`); await sleep(50);
      await s.hand('mv 1800 0'); await s.post('hello'); await until(async () => (await s.buttons()).length === 2, 'the other words, and both buttons'); await sleep(50); await check('it was high', true);
      const [tall, room] = await s.page.eval(`[document.getElementById('alarm').getBoundingClientRect().height, parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)]`); if (tall > room) wrong.push(`${w}x${h}: the Tab key can put something behind the band, ${Math.round(tall)} of ${room}`);
      assert(await s.confirm()); await until(async () => await s.order() === '', 'the end');
    }
    assert.deepStrictEqual(wrong, []); return s;
  },
  async 'the band comes and goes in the middle of an act, and the buttons of the act stay'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1800 1800' }), wrong = []; await s.hand('old'); await s.click('Connect');
    /* Can a person see all of these, and does nothing cover them? */
    const hidden = q => s.page.eval(`[...document.querySelectorAll('${q}')].filter(e => { const r = e.getBoundingClientRect(), y = [r.top + 2, r.bottom - 2]; return !r.width || y.some(y => !e.contains(document.elementFromPoint(r.left + r.width / 2, y))); }).map(e => e.textContent.slice(0, 40))`);
    for (const [w, h, scale] of [[1024, 768, 1], [1280, 720, 1], [390, 844, 1], [512, 384, 2]]) for (const act of [1, 2, 3, 4, 5, 6]) {
      const check = async (what, q) => { const bad = await hidden(q); if (bad.length) wrong.push(`${w}x${h}, act ${act}, ${what}: ${bad.join(', ')}`); };
      await s.page.size(w, h, scale); await s.act(act); await s.idle(); await s.page.eval(`scrollTo(0, 0); document.querySelector('#tools').scrollIntoView({ block: 'nearest' }); 0`); await sleep(50); await check('before', '#tools button');
      await s.hand('mv 2600 1800'); await s.post('hello'); await until(async () => /^Switch/.test(await s.order()), 'the order'); await sleep(100); await check('the band has come', '#tools button'); await check('the band has come', '#alarm b');
      if (w > 940 && h > 700) await check('without scrolling', '.steps li'); // all five steps, on every projector
      for (const y of [0, 150, 400, 99999]) { await s.page.eval(`scrollTo(0, ${y})`); await sleep(30); await check('scrolled to ' + y, '#alarm b'); }
      await s.page.eval(`document.querySelector('#tools').scrollIntoView({ block: 'nearest' }); [...document.querySelectorAll('#tools button')].find(b => b.textContent.startsWith('Next'))?.click(); 0`); await sleep(100); await s.idle(); await check('after Next', '#alarm b');
      await s.act(act); await s.idle(); await s.page.eval(`document.querySelector('#tools').scrollIntoView({ block: 'nearest' }); 0`); await sleep(50); await check('it stands', '#tools button');
      await s.hand('mv 1800 1800'); await s.post('hello'); await until(() => s.confirm(), 'a person ends it'); await until(async () => await s.order() === '', 'the end'); await sleep(100); await check('the band has gone', '#tools button');
    }
    assert.deepStrictEqual(wrong, []); return s;
  },
  async 'Act 2 stays readable on a small projector'(b) {
    const s = await Show.start(b), wrong = []; await s.click('Connect'); await s.click('Next'); await s.click('Decode');
    for (const name of [null, 'WM-8800 CL48 XMP']) for (const [w, h] of [[1024, 768], [1100, 768], [1240, 720], [1024, 640]]) {
      await s.page.size(w, h); await s.page.eval('scrollTo(0, 9999)'); if (name) await s.page.eval(`document.querySelector('.facts b').textContent = ${JSON.stringify(name)}`); await sleep(100);
      const bad = await s.page.eval(`(() => { const out = [], all = [...document.querySelectorAll('.facts > *')], at = all.map(e => e.getBoundingClientRect()); if (all.length < 8) out.push('only ' + all.length + ' lines');
        at.forEach((r, i) => { if (i && r.top < at[i - 1].bottom - 1) out.push('this covers the line above: ' + all[i].textContent); });
        for (const e of document.querySelectorAll('.facts button')) if (e.scrollHeight > e.clientHeight + 1) out.push('too high: ' + e.textContent);
        for (const e of document.querySelectorAll('.facts b')) if (e.scrollWidth > e.clientWidth + 1) out.push('cut off: ' + e.textContent);
        if (Math.max(...at.map(r => r.bottom)) > document.querySelector('#tools').getBoundingClientRect().top + 1) out.push('the list ends behind the buttons'); return out; })()`);
      if (bad.length) wrong.push(`${w}x${h}, ${name || 'the card'}: ${bad.join('; ')}`);
    }
    assert.deepStrictEqual(wrong, []); return s;
  },
  async 'in a low window nothing covers the buttons of an act'(b) { // a projector with 1280x720, and the bars of the browser take 130 of them
    const s = await Show.start(b), wrong = []; await s.click('Connect'); await s.act(2); await s.click('Decode');
    for (const act of [2, 1, 3, 4, 5, 6]) { await s.act(act); await s.idle(); if (act === 2) await s.click('Decode');
      for (const [w, h] of [[1280, 590], [1024, 640], [960, 540]]) {
        await s.page.size(w, h); await s.page.eval('scrollTo(0, 0)'); await sleep(100);
        const bad = await s.page.eval(`[...document.querySelectorAll('#tools button, #tools input, #tools select')].filter(e => { const r = e.getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return !(at && e.contains(at)) || r.bottom > innerHeight; }).map(e => e.textContent || e.tagName)`);
        if (bad.length) wrong.push(`act ${act}, ${w}x${h}: ${bad.join(', ')}`);
      }
    }
    assert.deepStrictEqual(wrong, []); return s;
  },
  async 'seven tabs: the newest four work, and the others sleep'(b) {
    const s = await Show.start(b); s.tabs = [s.page]; for (let i = 2; i <= 7; i++) await s.tab(); await s.asleep(1, 2, 3); await s.idle(); const others = async () => (await s.commands()).filter(c => c !== 'hello'), before = await others(); // keyway.py itself says hello every 4 s
    for (const p of s.tabs.slice(0, 3)) {
      assert.match(await s.look(p), /^This tab sleeps .*only four tabs.* Go to the newest .*nothing from the board.*no warning.* load it again .*F5/);
      assert.strictEqual(await p.eval(`[...document.querySelectorAll('button, input, select, textarea, [tabindex]')].filter(e => e.getClientRects().length).length`), 0, 'nothing to press');
      assert.match(await p.eval('document.title'), /^Asleep/);
      await p.eval(`for (const b of document.querySelectorAll('button')) { b.disabled = false; b.click(); } for (const key of '123456') document.body.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true })); 0`); // also not in another way
    }
    await sleep(600); assert.deepStrictEqual(await others(), before, 'nothing came from them');
    for (const p of s.tabs.slice(0, 3)) { assert.strictEqual(await p.eval(`performance.getEntriesByType('resource').filter(e => e.name.includes('/api/events')).length`), 1, 'its stream is closed for good'); assert.doesNotMatch(await p.eval(`document.body.textContent`), /went wrong|places are in use/); }
    for (const p of s.tabs.slice(3)) { s.page = p; await s.click('Connect'); assert.match(await s.words(), /places are in use/); await s.act(3); await s.press('Check the card'); await s.idle(); assert.match(await s.words(), /All four keys fit/); }
    await s.tabs[6].close(); await s.tabs[5].close(); s.tabs.length = 5; await sleep(3000); await s.asleep(1, 2, 3); // nobody wakes up by himself
    await s.hand('hang up'); await sleep(1500); await s.asleep(1, 2, 3); await s.keyway(BARE, '0 0'); await sleep(1500); await s.asleep(1, 2, 3);
    await s.tabs[0].reload(); await s.asleep(2, 3); s.page = s.tabs[0]; await until(async () => await s.text('#tools button') === 'Connect', 'the page'); await s.idle(); await s.click('Connect'); assert.match(await s.words(), /places are in use/);
    return s;
  },
  async 'seven tabs during the order: one that sleeps shows no alarm, and it can’t end one'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '2600 1800' }); s.tabs = [s.page]; await s.hand('old'); await until(async () => /^Switch/.test(await s.order()), 'the order'); await s.hand('mv 1800 1800'); await s.post('hello');
    for (let i = 2; i <= 7; i++) { await s.tab(); await until(async () => /^Switch.* Now the board reads 1,800 mV/.test(await s.order()), 'the band in tab ' + i); } await s.asleep(1, 2, 3);
    for (const p of s.tabs.slice(0, 3)) { s.page = p; assert.strictEqual(await s.order(), ''); assert.match(await s.look(p), /no warning/); await s.confirm(); await p.eval(`for (const b of document.querySelectorAll('button')) b.click(); 0`); }
    await sleep(500); for (const p of s.tabs.slice(3)) { s.page = p; assert.match(await s.order(), /^Switch.* Now the board reads 1,800 mV/); }
    await s.hand('mv 2600 1800'); await s.post('hello'); for (const p of s.tabs.slice(3)) { s.page = p; await until(async () => /^Switch.* reads 2,600 mV/.test(await s.order()), 'it is high again'); } s.page = s.tabs[0]; assert.strictEqual(await s.order(), '');
    await s.hand('mv 1800 1800'); await s.post('hello'); s.page = s.tabs[3]; await until(() => s.confirm(), 'a person presses the button'); for (const p of s.tabs.slice(3)) { s.page = p; await until(async () => await s.order() === '', 'the end, in all tabs that are awake'); }
    return s;
  },
  async 'a tab that the browser has frozen'(b) {
    const s = await Show.start(b); s.tabs = [s.page]; await s.click('Connect'); await s.page.freeze(true);
    for (let i = 2; i <= 7; i++) await s.tab(); await s.click('Connect'); assert.match(await s.words(), /places are in use/);
    await s.tabs[0].freeze(false); await s.asleep(1, 2, 3); return s;
  },
  async 'a tab that is loaded again puts nobody to sleep'(b) {
    const s = await Show.start(b); s.tabs = [s.page]; for (let i = 2; i <= 4; i++) await s.tab();
    for (let round = 0; round < 3; round++) for (const p of s.tabs) { await p.reload(); await sleep(round * 150); }
    await sleep(1500); await s.asleep(); for (const p of s.tabs) { s.page = p; await until(async () => await s.text('#tools button') === 'Connect', 'the page'); await s.idle(); await s.click('Connect'); assert.match(await s.words(), /places are in use/); }
    for (let i = 0; i < 3; i++) { await s.tabs.pop().close(); await s.tab(); } await sleep(500); await s.asleep(); return s; // nor one that is closed
  },
  async 'a voltage that is too low says nothing'(b) {
    const s = await Show.start(b, { real: '5,7,8,11,12', mv: '1000 1800' }); await s.click('Connect');
    assert.match(await s.words(), /Pin PC1 measures 1,000 mV, and that is too low\. A loose contact can also make a high voltage look low, so measure with the multimeter before you turn anything\./);
    assert.doesNotMatch(await s.words(), /not dangerous|set too low|off now/i); assert.strictEqual(await s.order(), '');
    return s;
  },
  async 'without a voltage the page says where to look'(b) {
    const WORDS = 'No steady voltage at PC1. Does this board have a 1.8 V stick? First pull USB out and lift the F-RAM out, then look at the 1.8 V stick’s own switch. A bad contact can also hide a high voltage, so only the multimeter can tell.';
    const s = await Show.start(b, { real: '3,4,5,8,9,10,11,12,13', mv: '0 0' }); await s.click('Connect');
    assert((await s.seen('#sub')).endsWith(` The F-RAM stays locked: nobody has typed its voltage of today (flash.sh --i-measured). ${WORDS}`), await s.seen('#sub')); assert.strictEqual(await s.order(), '');
    await s.hand('mv 0 1800'); await s.act(1); await s.click('Connect'); assert((await s.seen('#sub')).endsWith(` but the board measures none. ${WORDS}`), await s.seen('#sub'));
    await s.hand('real 3,4,5,7,8,9,10,11,12,13'); await s.hand('mv 1800 0'); await s.act(1); await s.click('Connect'); assert.doesNotMatch(await s.words(), /steady|own switch/);
    await s.hand('real '); await s.hand('mv 0 0'); await s.act(1); await s.click('Connect'); assert.doesNotMatch(await s.words(), /steady|own switch/, 'the emulator has no stick');
    return s;
  },
  async 'nobody notices the question for the voltage'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.heard();
    await until(() => s.page.eval(`!document.querySelector('.hot')`), 'the light of the last command is out');
    await s.page.eval(`window.changes = []; new MutationObserver(l => changes.push(...l.map(m => m.type + ' ' + (m.attributeName || '') + ' of ' + (m.target.id || m.target.className?.baseVal || m.target.className || m.target.nodeName)))).observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true }); 0`);
    const before = (await s.commands()).length; await s.hand('every 0.2'); await until(async () => (await s.commands()).length > before + 8, 'eight questions');
    for (const mv of [1800, 1803, 1798]) { await s.hand(`mv ${mv} 1800`); await sleep(400); } // a good supply is never quite still
    assert.deepStrictEqual([...new Set((await s.commands()).slice(before))], ['hello']); assert.deepStrictEqual(await s.page.eval('changes'), [], 'no log, no flash, no words');
    // The page writes a file and shows it for a long time. No question comes between the parts of that act.
    await s.open(false); await s.click('Connect'); await s.act(5); await s.press('Write both'); await sleep(300); await s.idle();
    const all = await s.commands(), from = all.findIndex(c => c.startsWith('src')), to = all.indexOf('check', all.lastIndexOf('write')); assert(from > 0 && to > from + 5); assert.deepStrictEqual(all.slice(from, to).filter(c => c === 'hello'), []);
    await until(async () => (await s.commands()).at(-1) === 'hello', 'and after the act the questions go on');
    return s;
  },
  async 'the black button during the question for the voltage'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(3); await s.post('poke 900 11'); await until(async () => await s.red() === 1, 'the red square'); await s.idle();
    await s.hand('plan "mv":|restart'); await s.hand('every 0.2'); // the board forgets the damage, and only keyway.py's own question has heard it
    await until(async () => /The board is back/.test(await s.words()), 'the page looks at the card again'); await s.idle(); assert.strictEqual(await s.red(), 0); assert.strictEqual(await s.honest(), 0);
    return s;
  },
  async 'the board gives the F-RAM up, and the page says how it comes back'(b) {
    const s = await Show.start(b, { real: ALL, mv: '1800 1800' }), LOST = /The F-RAM is out of use now.* multimeter\. If it is between 1\.71 and 1\.89 V there, press the black button: the board starts again, and the F-RAM is back/;
    await s.click('Connect'); await s.hand('real 5,7,8,11,12'); await s.hand('plan |~fram lost\\n'); await s.hand('every 0.2'); // the board says it in its answer to keyway.py's own question
    await until(async () => LOST.test(await s.words()), 'the page says it'); await s.idle();
    const words = await s.words(); assert.strictEqual(words.split('out of use').length, 2, words); await sleep(700); assert.strictEqual(await s.words(), words);
    await s.act(3); await s.click('Break 5'); assert.doesNotMatch(await s.words(), /out of use/); // once
    return s;
  },
  async 'the F-RAM goes in the middle of an act, and the words of the act stay'(b) {
    const s = await Show.start(b, { real: ALL, mv: '1800 1800' }); await s.click('Connect'); await s.act(3); await s.post('poke 900 11'); await s.heard(); await s.act(4);
    await s.hand('real 5,7,8,11,12'); await s.hand('plan |~fram lost\\n'); await s.press('Heal');
    await until(async () => /^The card is healthy again \| Every byte is the same as before the damage\. The F-RAM is out of use now\. /.test(await s.words()), 'both');
    return s;
  },
  async 'the voltage goes up in the middle of the show'(b) {
    const s = await Show.start(b, { real: ALL, mv: '1800 1800' }); await s.click('Connect'); await s.act(3);
    await s.hand('mv 2600 1800'); await s.hand('real 5,7,8,11,12'); await s.hand('plan |~fram lost\\n'); // main.c says it before the line of the access that showed it
    await s.post('poke 900 11');
    await until(async () => /^Switch the 1\.8 V off now: pull the board’s Mini-USB cable, or switch the stick off\./.test(await s.text('#alarm')), 'the board gives the F-RAM up, and keyway.py asks why');
    await s.idle(); await sleep(300); assert.match((await s.memory())[0], /ordinary memory$/);
    return s;
  },
  async 'the words after Heal, for every damage and four kinds of cards'(b) {
    const s = await Show.start(b), KINDS = { 'two and two': '2,2', 'two and one': '2,1', 'one and two': '1,2', 'one and one': '1,1' }, met = new Set(); await s.click('Connect'); // Intel's profiles and AMD's
    for (const kind in KINDS) {
      const was = Buffer.from(CARD), [intel, amd] = KINDS[kind].split(','), seal = (at, len) => was.writeUInt16LE(crc(was, at, len - 2), at + len - 2);
      if (intel < 2) { was[643] = 1; was.fill(0, 768, 832); seal(640, 64); }
      if (amd < 2) { was[837] = 3; was[838] = 1; was.fill(0, 882, 922); seal(832, 128); }
      assert.deepStrictEqual([broken(was), '' + speeds(was).map(l => l.length)], [[], KINDS[kind]]);
      const put = now => { for (let i = 640; i < 960; i++) if (now[i] !== was[i]) s.kw.stdin.write(`alone poke ${i} ${was[i].toString(16)}\n`); };
      if (kind !== 'two and two') { const now = await s.stick(); await s.hand('pull'); put(now); await s.hand('plug'); await s.back(); } // the page finds this card on the stick, and takes it for the original
      for (let mask = 1; mask < 16; mask++) {
        put(await s.stick()); await until(async () => (await s.stick()).equals(was), 'the old card is back'); for (const [i, at] of [655, 719, 783, 852].entries()) if (mask >> i & 1) await s.post(`poke ${at} ${(was[at] ^ 0x55).toString(16)}`);
        await until(async () => (await s.words()).startsWith(`Byte ${[655, 719, 783, 852][31 - Math.clz32(mask)]} is broken`), 'the page hears the last damage'); await s.idle(); await s.act(4);
        for (const press of ['first', 'second']) { const damaged = broken(await s.stick()); await s.anyway('Heal'); await s.truth(was, damaged, `${kind}, damage ${mask}, ${press} press`); met.add((await s.words()).split(' | ')[0].replace(/:.*/, '')); }
      }
    }
    assert.deepStrictEqual([...met].sort(), ['A profile is missing now', 'Every key fits, but there is a new profile', 'Nothing to repair', 'Repaired', 'The board can’t repair this', 'The card is healthy again']);
    return s;
  },
  async 'Heal, when the page never saw the healthy card'(b) {
    const s = await Show.start(b); await s.post('plug 1'); await s.hand('alone poke 900 11'); await s.click('Connect'); await s.act(4); await s.click('Check'); await s.click('Heal');
    assert.match(await s.words(), /^Every key fits again \| This page did not see the card before the damage/); assert.strictEqual(await s.red(), 0); assert.doesNotMatch(await s.text('#view'), /bytes (are back|match)/);
    await s.end();
    const t = await Show.start(b); await t.post('plug 1'); await t.hand('alone poke 900 11'); await t.click('Connect'); await t.act(4); await t.click('Check'); await t.click('Rebuild');
    assert.match(await t.words(), /^The card has the numbers from the text file now \| Every key fits\. This page did not see the card before the damage/); assert.strictEqual(await t.red(), 0); assert.doesNotMatch(await t.text('#view'), /bytes (are back|match)/);
    return t;
  },
  async 'somebody heals the card before this page has connected'(b) {
    const s = await Show.start(b); await s.hand('alone poke 900 11'); await s.post('heal'); await until(async () => /^Every key fits/.test(await s.words()), 'the page shows the healing');
    assert.match(await s.words(), /^Every key fits again \| This page did not see the card before the damage/); return s;
  },
  async 'somebody heals the card while the adapter is out, and a number has changed'(b) {
    const s = await Show.start(b), was = Buffer.from(CARD); was.writeUInt16LE(36 * 333, 848); was.writeUInt16LE(crc(was, 832, 126), 958); // AMD's copy says CL 36, and Intel's CL 38
    for (const heals of [0, 260]) { // the repair log has 256 places. Then the oldest ones are written over
      s.kw.stdin.write('alone poke 900 11\nalone heal\n'.repeat(heals) + 'alone plug 1\n'); for (let i = 832; i < 960; i++) if (was[i] !== CARD[i]) await s.hand(`alone poke ${i} ${was[i].toString(16)}`);
      await until(async () => (await s.stick()).equals(was), 'the card is ready'); await s.page.close(); await s.open();
      await s.click('Connect'); await s.post('poke 719 55'); await sleep(100); await s.idle(); await s.hand('pull'); await s.hand('alone heal'); await s.hand('plug'); await s.back();
      await s.act(4); await s.anyway('Heal'); assert.match(await s.words(), /^Nothing to repair \| Every key fits, but a number has changed\. Intel\u2019s Profile 1: CL 38 is 36 now\./, `after ${heals} healings`);
    }
    return s;
  },
  async 'after a rebuild from the text file, the words are about the file and not about the maker'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(4); await s.post('poke 900 11'); await sleep(100); await s.idle(); await s.click('Rebuild'); assert.match(await s.words(), /^All 320 bytes, from a text file/); assert.match(await s.text('#view'), /320 of 320 bytes match/);
    // A script puts other numbers on the stick while the page shows Heal: these are not the numbers of card 1.
    const file = path.join(os.tmpdir(), 'keyway-other-' + process.pid + '.toml'), other = async speed => { fs.writeFileSync(file, `ofp = "0.1"\n[[profile]]\nname = "OTHER"\nspeed = ${speed}\ncl = 40\ntrcd = 40\ntrp = 40\ntras = 84\nvdd_mv = 1300\n`); assert.strictEqual((await s.script('write', file))[0], 0); await sleep(300); await s.idle(); };
    try {
      for (const speed of [5600, 6000]) {
        await s.act(4); await other(speed); assert.doesNotMatch(await s.words(), /the box|the text file|healthy|finer/);
        await s.act(4); await s.post('poke 900 11'); await sleep(100); await s.idle(); await s.click('Rebuild');
        assert.match(await s.words(), /^The card has the numbers from the text file now \| Every key fits\. Before: /); assert.doesNotMatch(await s.words(), /can bring|finer|healthy/);
      }
    } finally { fs.rmSync(file); }
    return s;
  },
  async 'a name with a line in it'(b) {
    const s = await Show.start(b); await s.click('Connect'); await s.act(6); await s.page.eval(`document.getElementById('nm').value = 'A|B|6000'`); await s.click('Make it');
    await s.act(2); await s.click('Decode'); assert.match(await s.words(), /This card says: 6,000 MT.s/); assert.match(await s.text('.facts'), /NameA\|B\|6000/);
    return s;
  }
};

(async () => {
  const b = await launch(); let bad = 0;
  for (const [name, test] of Object.entries(tests).filter(([n]) => n.includes(process.argv[2] || ''))) {
    b.errors.length = 0;
    try { const s = await test(b); assert.deepStrictEqual(b.errors, []); assert.doesNotMatch(s.said, /Traceback/); await s.end(); console.log('ok    ' + name); }
    catch (e) { bad++; for (const x of Show.all) x.kw.kill(); console.log(`FAIL  ${name}\n      ${String(e.stack || e).split('\n').slice(0, 12).join('\n      ')}`); }
  }
  await b.end(); console.log(bad ? `${bad} failed` : 'OK'); process.exit(bad ? 1 : 0);
})();
