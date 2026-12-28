/* The Keyway console. Every button sends the same text command that the script
   and the real board use; the page only draws what the board answers. */
{
const $ = id => document.getElementById(id), still = matchMedia('(prefers-reduced-motion:reduce)').matches;
const hx = (v, n = 2) => v.toString(16).toUpperCase().padStart(n, '0'), big = n => n.toLocaleString('en-US');
const wait = ms => new Promise(r => setTimeout(r, still ? 0 : ms));
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const svg = (tag, attrs, parent, text) => { const e = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; parent?.append(e); return e; };
const tween = (ms, f) => new Promise(done => { if (still || document.hidden) { f(1); return done(); } const t0 = performance.now(); const go = t => { const p = Math.min(1, Math.max(0, (t - t0) / ms)); f(p); p < 1 ? requestAnimationFrame(go) : done(); }; requestAnimationFrame(go); });
const say = (a, b) => { $('say').textContent = a; if (b != null) $('sub').textContent = b; };

const BLOCKS = [{ n: 'XMP header', at: 640, len: 64, hz: 523 }, { n: 'Profile 1', at: 704, len: 64, hz: 659 }, { n: 'Profile 2', at: 768, len: 64, hz: 784 }, { n: 'EXPO', at: 832, len: 128, hz: 1047 }];
const and = a => a.length < 2 ? a[0] || '' : a.slice(0, -1).join(', ') + ' and ' + a.at(-1), names = mask => and(BLOCKS.filter((_, i) => mask >> i & 1).map(b => b.n));
const SPEEDS = { 5600: [40, 40, 40, 84, 1200], 6000: [38, 38, 38, 78, 1250], 8000: [38, 48, 48, 84, 1450] };
const FIELDS = [['Voltage', 1, 0, 1], ['Voltage 2', 2, 1, 1], ['Pump voltage', 0, 2, 1], ['Clock', 5, 4, 2], ...[...Array(9)].map((_, i) => ['Timing', 13 + 2 * i, 6 + 2 * i, 2])];

/* card: what is on the stick. ref: what the red squares are compared with. origin: the last whole card that this page saw there,
   or null. It stays until another card comes, whatever a heal makes of this one. */
let card = new Uint8Array(1024), ref = card.slice(), origin = null, slots = {}, thumbs = {}, state = [0, 0, 0, 0], act = 'connect', connected = false, stick = 1;

/* ------------------------------------------------ the board */
// Two pages can be open, and each one must know its own commands. The time stands in front, so the smallest number is the oldest page.
const ME = Date.now().toString(36) + Math.random().toString(36).slice(2, 12), off = new AbortController(); // off: this page sleeps
const net = (path, options) => fetch(path, { ...options, signal: off.signal });
/* A browser opens only six connections to one address, for all its tabs together. So keyway.py lets four pages be awake, and with a fifth one
   the oldest one sleeps. It must not show an old state as if it were live, and a click that still waits must never be sent later. */
function sleep(es) {
  es.close(); off.abort(); clearTimeout(later); clearTimeout(missing); band = null; $('alarm').replaceChildren();
  document.body.className = 'asleep'; document.title = 'Asleep: ' + document.title;
}
let kind = 'practice', bridge = false, sim = new PracticeBoard(KW_CORE, KW_CARDS), real = [];
const run = line => { let a; for (const l of sim.exec(line)) { heard(l); if (l[0] === '{') a = l; } return a; };
/* The answer to one command, or to the last of several lines. Nobody else's command gets between them, and an error ends them. */
async function send(line) {
  off.signal.throwIfAborted();
  if (kind === 'practice') { let a; for (const l of line.split('\n')) { logCmd(l, 'page'); a = JSON.parse(run(l)); if (a.r === 'err') break; } return a; }
  const r = await net('/api/cmd', { method: 'POST', body: line, headers: { 'X-Page': ME } });
  const a = await r.json();
  if ('lost' in a) throw new Error(a.m); // keyway.py says why there is no answer; the board itself never sends "lost"
  return a;
}
async function findBridge() {
  if (!/^(localhost|127\.0\.0\.1)$/.test(location.hostname)) return;
  try { kind = (await (await net('/api/info')).json()).kind; bridge = true; } catch { return; }
  let remote = null, pressed = null, other = null; // whose answer comes next: the script's, the blue button's, or another page's
  /* The script's file, as far as we have heard it. null: we missed its beginning. It must stay apart from the page's own file:
     a slow page hears the answer to its own file when the script's next file has already begun. */
  let theirs = null, stream = 0; // stream: which one is this? It is another one as soon as something is lost
  const es = new EventSource('/api/events?page=' + ME);
  es.onerror = () => { stream++; link('lost'); };
  es.onopen = () => {
    const lost = $('link').className === 'lost', mine = stream; theirs = null;
    queueUp(async () => { const same = await sameBoard(); if (mine !== stream) return; link(); if (same) await look(lost); });
  };
  es.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.sleep) return sleep(es);
    if (m.lost) { stream++; remote = pressed = other = null; say('Connection lost', m.why); return link('lost'); }
    if (m.cmd) { logCmd(m.cmd, m.from); remote = m.from === 'script' ? m.cmd : null; other = !remote && m.from !== 'page ' + ME ? m.cmd.split(' ')[0] : null; }
    if (m.supply) return supply(m);
    let line = m.line;
    if (m.do) { line = run(m.do); fetch('/api/answer', { method: 'POST', body: line }); }
    else if (line) heard(line);
    if (line?.startsWith('~press ')) pressed = line.slice(7);
    if (line?.[0] === '{' && !pressed && other) { otherPage(other); other = null; }
    if (line?.[0] === '{' && (pressed || remote)) {
      const c = pressed || remote, a = JSON.parse(line); if (pressed) pressed = null; else remote = null;
      if (c === 'src') theirs = ''; else if (c.startsWith('src ')) { if (theirs !== null) theirs += c.slice(4) + '\n'; }
      else if (c !== 'write' && c !== 'make') queueUp(() => play(c, a));
      else if (a.err) log('The board refused the script\u2019s file', `${REASON[a.err] || 'error ' + a.err}. The card wasn\u2019t changed`, [], ['cpu']); // the script says it to the person who sent it
      else { const text = theirs; queueUp(async () => { sent = text ?? (await send('file')).text; return play(c, a); }); }
    }
  };
}
/* A person can close keyway.py and start it again without the adapter. Then this page plays the board itself, and it must say so.
   It also happens the other way round. Nothing that the page knows about the old board is true for the new one. */
async function sameBoard() {
  const now = (await (await net('/api/info')).json()).kind; if (now === kind) return true;
  kind = now; connected = false; card = new Uint8Array(1024); ref = card.slice(); origin = made = orig = null; slots = {}; thumbs = {}; state = [0, 0, 0, 0]; stick = 1; sweep = 0; real = [];
  part.framText.textContent = '2 MB'; useWeeks([]); lampPaint(); go('connect');
  say({ practice: 'The page plays the board itself now', emulated: 'The emulated board is there now', real: 'The real board is there now' }[kind], (kind === 'practice' ? 'keyway.py has started again without the adapter. Nothing here comes from the real board.' : 'keyway.py has started again.') + ' Press Connect.');
  return false;
}
/* Who is there, and what does it hold? After a restart, the board can hold another card than the page shows. After a pulled
   cable too: the board does its command to the end, and only the answer is lost. This waits in the queue behind the act that
   is still running. A script or the blue button can come between these questions, but then its answer is drawn after them.
   So the health comes from the same bytes as the picture: a check of its own could already see the card after a healing. */
const fits = (c, { at, len }) => { let k = 0; for (let j = at; j < at + len - 2; j++) { k ^= c[j] << 8; for (let b = 0; b < 8; b++) k = (k & 0x8000 ? k << 1 ^ 0x1021 : k << 1) & 0xffff; } return k === (c[at + len - 2] | c[at + len - 1] << 8); };
let later, fresh = false; // fresh: the other page has put another card there, and not only healed this one
function otherPage(c) { // it can send many commands, so we look once, when it has been silent for a moment
  if (!connected || !['poke', 'plug', 'heal', 'write', 'make'].includes(c)) return;
  fresh ||= c !== 'poke' && c !== 'heal'; clearTimeout(later);
  later = setTimeout(() => queueUp(() => lookAgain('The card on the stick has changed', '', 'Another page did that, and this page shows it now.')), 300);
}
async function look(lost) {
  if (kind === 'practice') return lost && say('The board is back', 'Do the last step again.'); // the page itself is the board
  await send('hello'); if (!lost) return;
  if (!connected) return say('The board is back', 'Now connect to it.');
  await lookAgain('The board is back', 'Do the last step again.', 'The card on its stick has changed, and the page shows it now.');
}
async function lookAgain(title, same, changed) {
  const now = await fetchCard(), marks = BLOCKS.map(b => fits(now, b) ? 1 : 2), far = c => c.reduce((n, v, i) => n + (v !== now[i]), 0), old = thumbs[7]; // far: how many bytes differ
  const mended = repairs(); // how many healings do we know of?
  slots = Object.fromEntries((await send('map')).slots); for (const i of [7, 9]) thumbs[i] = await fetchCard(i);
  const put = fresh; fresh = false;
  if (!far(card)) { library(); drawChip(); if (same) { state = marks; lampPaint(); say(title, same); } return; }
  let at = 8; // where in the library is this card? Its open half tells. 8: nowhere
  for (const i of [stick, 1, 2, 3, 4, 5, 6, 7]) if (at === 8 && slots[i] && i < 8) { thumbs[i] ||= await fetchCard(i); if (thumbs[i].every((v, a) => a >= 640 || v === now[a])) at = i; }
  if (at !== 7) made = null; else if (!made || !old || far(old)) { const { text } = await send('file'); made = text ? label(text) : null; }
  stick = at; ref = (!marks.includes(2) ? now : [ref, thumbs[at]].filter(Boolean).sort((a, b) => far(a) - far(b))[0]).slice(); // the healthy card that is nearest
  // Damaged or healed meanwhile, it is still the old card. We have heard what another page did. But while the connection was lost (same), only
  // the repair log can tell. It has 256 places: if it is full, nobody can say, and the old card stays the measure.
  if (!sameCard(now) || put || same && !marks.includes(2) && repairs() <= mended && mended < 256) another(now);
  await take(now, true); state = marks; lampPaint();
  if (act === 'decode') { facts = []; opened = 0; } ACTS[act][0](); // only the picture. The buttons stay, with the name that somebody types
  say(title, changed + (fileText !== loaded ? ' The text that you typed stays.' : ''));
}
function link(s) {
  $('link').className = s || kind;
  $('link').lastElementChild.textContent = s === 'lost' ? 'Connection lost' : { practice: bridge ? 'Practice board, script ready' : 'Practice board', emulated: 'Real firmware, emulated chip', real: 'Real board' }[kind];
}
/* An Open Fast Profile file goes to the board line by line. lineNo finds the line in the text again. */
let sent = '', lineNo = [];
const ascii = t => [...t.normalize('NFC')].map(c => ({ ş: 's', Ş: 'S', ğ: 'g', Ğ: 'G', ı: 'i', İ: 'I', ç: 'c', Ç: 'C', ö: 'o', Ö: 'O', ü: 'u', Ü: 'U', '\t': ' ' })[c] || c).filter(c => c >= ' ' && c <= '~').join('');
async function sendFile(text, command) {
  const lines = ['src'], no = [0];
  text.split('\n').forEach((l, i) => { const t = ascii(l).trim(); if (t && t[0] !== '#') { lines.push('src ' + t); no.push(i + 1); } });
  const a = await send([...lines, command].join('\n').slice(0, 9e4)); // far more than the board takes, and it says so
  if (a.r === 'err') return say('The board said no', a.m);
  sent = text; lineNo = no; await play(command, a, true);
}
const fileCmd = (text, line) => queueUp(() => sendFile(text, line));
let chain = Promise.resolve(), busy = 0;
const queueUp = f => { if (off.signal.aborted) return; busy++; tools(); return chain = chain.then(f).catch(e => { console.error(e); if ($('link').className !== 'lost') say('Something went wrong', String(e.message || e)); }).finally(() => { busy--; tools(); if (!busy && bridge && kind !== 'practice') page('/api/rest'); }); }; // the act is over, so keyway.py may ask for the voltage again
const cmd = line => queueUp(async () => { const a = await send(line); if (a.r === 'err') return say('The board said no', a.m); await play(line, a, true); });
const fetchCard = async (slot = 8) => Uint8Array.from((await send('dump ' + slot)).hex.match(/../g), h => parseInt(h, 16));

/* ------------------------------------------------ behind the scenes */
const WEEKS = [[3, 'I/O'], [4, 'Button'], [5, 'USART'], [6, 'SPI, I2C'], [7, 'ADC'], [8, 'Interrupts'], [9, 'Timers'], [10, 'PWM'], [11, 'ARM Cortex'], [12, 'GPIO'], [13, 'PWM on ARM']], seen = new Set();
$('weeks').append(...WEEKS.map(([w, t]) => { const li = el('li'); li.append(el('b', '', 'Week ' + w), t); li.dataset.w = w; return li; }));
function useWeeks(list) {
  for (const w of list) { seen.add(w); const li = $('weeks').querySelector(`[data-w="${w}"]`); if (!li) continue; li.className = real.includes(w) ? 'real' : 'run'; void li.offsetWidth; li.classList.add('flash'); }
  for (const li of $('weeks').children) if (li.classList.contains('real') && !real.includes(+li.dataset.w)) li.className = 'run'; // the F-RAM can drop out
  $('wk').lastElementChild.textContent = kind === 'real' ? `${WEEKS.filter(([w]) => real.includes(w)).length} of 11 weeks run on the real chip. Dark means real hardware.` : `${seen.size} of 11 weeks used. 4 and 7 wait for the real board.`;
}
useWeeks([]);
const bus = $('bus'), part = {};
{
  const node = (k, x, y, w, t, s) => { part[k] = svg('rect', { x, y, width: w, height: 54, rx: 7 }, bus); svg('text', { x: x + w / 2, y: y + 24 }, bus, t); svg('text', { x: x + w / 2, y: y + 42, class: 't' }, bus, s); };
  const wire = (k, d) => part[k] = svg('path', { d }, bus);
  wire('usart', 'M100 33H146'); wire('spi', 'M262 33H308'); wire('out', 'M204 60V110');
  node('laptop', 4, 6, 96, 'Laptop', 'this page'); node('cpu', 146, 6, 116, 'STM32', 'C and Rust'); node('fram', 308, 6, 88, 'F-RAM', '2 MB'); part.framText = bus.lastElementChild; node('lamps', 146, 110, 116, 'Lights', 'TIM4');
  svg('text', { x: 123, y: 78, class: 't' }, bus, 'USART2'); svg('text', { x: 285, y: 78, class: 't' }, bus, 'SPI2');
}
const pulse = (...ks) => ks.forEach(k => { const p = part[k]; p.classList.add('hot'); clearTimeout(p.t); p.t = setTimeout(() => p.classList.remove('hot'), 380); });
const pending = []; let pumping = false;
function log(text, code, weeks, lit, cls) { pending.push([text, code, weeks, lit, cls]); if (!pumping) { pumping = true; pump(); } }
function pump() {
  const x = pending.shift(); if (!x) { pumping = false; return; }
  const [text, code, weeks, lit, cls] = x, li = el('li', cls, text);
  if (weeks.length) { li.append(el('em', '', 'week ' + weeks.join(', '))); useWeeks(weeks); }
  if (code) li.append(el('code', '', code));
  $('log').prepend(li); while ($('log').children.length > 70) $('log').lastElementChild.remove();
  pulse(...lit);
  setTimeout(pump, still ? 0 : pending.length > 24 ? 12 : 70);
}
// Without the real F-RAM, ordinary memory of the processor stands in for it. The page must say so.
const realFram = () => real.includes(6);
// The board has given the F-RAM up. It doesn't use it again before its next start.
const framLost = () => { real = real.filter(w => w !== 6); part.framText.textContent = 'stand-in'; library(); };
// The F-RAM opens only when a person has typed its voltage and the board measures a good one (firmware/fram.c).
const locked = h => realFram() || !real.length ? ''
  : !h.typed ? ' The F-RAM stays locked: nobody has typed its voltage of today (flash.sh --i-measured).'
  : h.mv < 1710 || h.mv > 1890 ? ` The F-RAM stays locked: a person typed ${big(h.typed)} mV, but the board measures ${h.mv ? 'another voltage' : 'none'}.`
  : ' Both locks are open, but the F-RAM is not in use. Press the black button; if that does not help, look at its wires.';
const unpowered = h => h.mv === 0 && real.length ? ' No steady voltage at PC1. Does this board have a 1.8 V stick? First pull USB out and lift the F-RAM out, then look at the 1.8 V stick’s own switch. A bad contact can also hide a high voltage, so only the multimeter can tell.' : '';
const millivolt = mv => `${big(mv)} mV${mv > 2800 ? ' or more' : ''}`;    // the board's own supply is the end of its scale
/* Above 1,890 mV the F-RAM can break. Its supply is the 1.8 V stick, so that goes off first: with the board's own USB cable, because the
   stick gets its 5 V from the board, or with the stick's switch. This stands above everything, in every act. keyway.py asks the board and
   tells every page what it knows (class Supply). No reading ends the order, because a loose contact makes a high voltage look low. Only a
   person ends it, who has measured. */
let band = null, missing; // the last message about it, while the order stands here
const page = (path, body) => net(path, { method: 'POST', body, headers: { 'X-Page': ME } }).catch(() => {}); // without a link, the next stream brings the news
const order = el('b'), details = el('span'), ends = Object.entries({ measured: 'I measured at the F-RAM\u2019s place, and it is between 1.71 and 1.89 V', none: 'No F-RAM belongs to this board', off: 'The 1.8 V is switched off' })
  .map(([name, t]) => { const b = el('button', 'b', t); b.name = name; b.hidden = true; b.onclick = () => page('/api/alarm', name); return b; });
order.setAttribute('role', 'alert'); $('alarm').append(order); // it is always there, but empty. And only the order is an alert: a screen reader would read each new number aloud
/* What comes after the order. The steps stand under the band and scroll with the page, so the band leaves room for the act. The stick is set
   while the F-RAM is out: the F-RAM must never see how it is set. keyway.py says the same in its window (NOW and STEPS). */
const steps = el('ol', 'steps');
steps.append(...['Pull out the board\u2019s Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.', 'Lift the F-RAM out.',
  'Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM\u2019s empty place with the multimeter.', 'Pull USB out again, and put the F-RAM back.',
  'Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out.'].map(t => el('li', '', t)));
/* What to do about the locks and the supply of the F-RAM. While the order stands, only the order says what to do, and style.css hides this. */
const advice = t => el('span', 'advice', t);
function supply(m, late) {
  clearTimeout(missing);
  // After one damaged answer the next one comes in a second. The button stays so long under the finger of the person, and keyway.py refuses it meanwhile.
  if (!late && band && m.supply === 'high' && (m.mv === null || m.max === null) && $('alarm').contains(document.activeElement)) { missing = setTimeout(supply, 2000, m, true); return; }
  const was = $('tools').getBoundingClientRect(); // before anything moves
  band = m.supply === 'high' ? m : null; document.body.classList.toggle('alarm', !!band);
  const news = band && !order.textContent, high = m.high ? `The highest was ${millivolt(m.high)}` : 'The highest number is lost';
  const now = m.mv === null ? 'There is no number from the board now.' : m.mv ? `Now the board reads ${millivolt(m.mv)}.` : 'Now it is not measured.', danger = `${high}, and above 2,400 mV the F-RAM can break.`;
  if (news) { order.textContent = 'Switch the 1.8 V off now: pull the board\u2019s Mini-USB cable, or switch the stick off.'; $('alarm').append(details, ...ends); }
  if (!band) { if (order.textContent) { order.textContent = ''; $('alarm').replaceChildren(order); steps.remove(); } return; }
  const away = m.end.includes('off'); if (away) steps.remove(); else if (!steps.isConnected) $('alarm').after(steps); // away: the board with the stick isn't here
  details.textContent = away ? ` ${danger} This is not the real board, so the order comes back when that one is connected. `
    : m.end.length ? ` ${now} ${high}. A loose contact can make a high voltage look low, so only the multimeter can tell. Press \u201cI measured\u201d only after the steps at the top of this page. `
    : ` ${now} ${danger} After the steps at the top of this page, the button that ends this alarm appears here.${m.typed === 0 ? ' No F-RAM belongs to this board? Then just switch the stick off and press the black button, and a button for that appears here.' : ''}`;
  for (const e of ends) e.hidden = !m.end.includes(e.name); // in place: a new button would take the click or the focus away
  if (!news || was.bottom <= 0 || was.top >= innerHeight) return;
  // The band has just come, and it has moved the page. The person saw the buttons of the act, so they stay in sight.
  const top = $('alarm').getBoundingClientRect().bottom + 8, q = $('tools').getBoundingClientRect();
  if (q.top < top) scrollBy(0, q.top - top); else if (q.bottom > innerHeight) scrollBy(0, Math.min(q.bottom - innerHeight, q.top - top));
}
/* The board says once that it has given the F-RAM up: in somebody's act, or in its answer to keyway.py. The words of an act stay, and this follows them. */
function gaveUp() {
  const title = $('say').textContent, quiet = !busy, t = ['The F-RAM is out of use now', 'Its supply or its answers were not good, so ordinary memory stands in for it.'];
  const what = ' Measure at the F-RAM\u2019s own contacts with the multimeter. If it is between 1.71 and 1.89 V there, press the black button: the board starts again, and the F-RAM is back.';
  setTimeout(() => queueUp(() => { if (quiet && $('say').textContent === title) say(...t); else $('sub').append(` ${t[0]}. ${t[1]}`); $('sub').append(advice(what)); }), 500);
}
const COMMANDS = { hello: 'Who are you?', map: 'Which cards do you hold?', dump: 'Send me the bytes', plug: 'Put this card on the stick', read: 'Decode the card', check: 'Check all four blocks', heal: 'Heal what you can', poke: 'Break one byte', src: 'Send one line of the file', write: 'Write both formats', file: 'Read the card as a file', make: 'Make a new card', test: 'Show that lights and button work' };
const logCmd = (c, from) => log((COMMANDS[c.split(' ')[0]] || c) + (from === 'script' ? ' (script)' : ''), '> ' + c, [5, 11], ['laptop', 'usart', 'cpu'], 'cmd');
function heard(l) {
  if (l[0] !== '~') { if (l.startsWith('{"r":"hello"')) { try { const h = JSON.parse(l); real = h.real || []; } catch {} part.framText.textContent = realFram() ? '2 MB' : 'stand-in'; log('Pins PA2 and PA3 belong to USART2 now', 'GPIOA_MODER and GPIOA_AFRL, set at start-up', [12], ['cpu']); const mv = real.includes(7) && +l.match(/"mv":(\d+)/)?.[1]; if (mv) log(`Pin PC1 measures ${millivolt(mv)}`, 'ADC1 channel 11 on pin PC1, compared with VREFINT', [7], ['cpu']); } return; }
  const w = l.slice(1).split(' ');
  if (l === '~fram lost') { framLost(); gaveUp();
    log('The F-RAM is out of use', 'its supply or its answers are wrong. Ordinary memory stands in for it until the next start', [], ['fram']); }
  else if (w[0] === 'fram') { const n = +w[3]; log(`${w[1] === 'r' ? 'Read' : 'Wrote'} ${big(n)} byte${n === 1 ? '' : 's'} ${w[1] === 'r' ? 'from' : 'to'} ${realFram() ? 'the F-RAM' : 'ordinary memory'}`, `${realFram() ? '' : 'It stands in for the F-RAM. There it would be '}SPI ${w[1] === 'r' ? '03h read' : '02h write'}, address 0x${w[2]}`, [6], ['cpu', 'spi', 'fram']); }
  else if (w[0] === 'crc') log(`${BLOCKS[w[1]].n}: the key ${w[2] === w[3] ? 'fits' : 'does not fit'}`, `calculated ${w[2]}, stored ${w[3]}`, [], ['cpu']);
  else if (w[0] === 'press') log(`The blue button: ${COMMANDS[w[1]] || w[1]}`, '> ' + w.slice(1).join(' '), [4], ['cpu'], 'cmd');
  else if (w[0] === 'light') log(`${BLOCKS[w[1]].n} light ${w[2] === '1' ? 'on' : 'blinks'}`, real.includes(10) ? `TIM4 channel ${+w[1] + 1} on pin PD${+w[1] + 12}` : 'only on this page, there is no light on the board yet', [3, 9, 10, 13], ['cpu', 'out', 'lamps']);
  else if (w[0] === 'irq') log(`Receive interrupt ran ${w[1]} times`, 'USART2_IRQHandler, once per letter', [8], ['usart', 'cpu']);
}

/* ------------------------------------------------ sound */
let ac, sound = true;
const tone = (f, t = .28, type = 'triangle') => { if (!sound) return; try { ac ||= new AudioContext(); const o = ac.createOscillator(), g = ac.createGain(), n = ac.currentTime; o.type = type; o.frequency.value = f; g.gain.setValueAtTime(.16, n); g.gain.exponentialRampToValueAtTime(.001, n + t); o.connect(g).connect(ac.destination); o.start(n); o.stop(n + t); } catch {} };
{ const b = el('button', 'b', 'Sound on'); b.id = 'snd'; b.style.minHeight = '38px'; b.onclick = () => { sound = !sound; b.textContent = sound ? 'Sound on' : 'Sound off'; b.setAttribute('aria-pressed', sound); }; b.setAttribute('aria-pressed', true); document.querySelector('header').append(b); }

/* ------------------------------------------------ act 1: the chip */
const probe = el('i'); probe.hidden = true; document.body.append(probe);
const css = v => { probe.style.color = `var(${v})`; return getComputedStyle(probe).color; };
const LAMP = ['#45c46a', '#f59331', '#f0564e', '#5b97ff'];
const zone = a => a < 512 ? '#5f8f86' : a < 640 ? '#8fa39c' : a < 704 ? LAMP[0] : a < 768 ? LAMP[1] : a < 832 ? LAMP[2] : a < 960 ? LAMP[3] : '#55605d';
function fit(cv) { const r = cv.parentElement.getBoundingClientRect(), k = Math.min(2, devicePixelRatio || 1); cv.width = Math.max(1, r.width * k); cv.height = Math.max(1, r.height * k); const g = cv.getContext('2d'); g.scale(k, k); return [g, r.width, r.height]; }
let chipCv, sweep = 0, tiles = [];
function drawChip() {
  if (!chipCv?.isConnected) return;
  const [g, W, H] = fit(chipCv), s = Math.min(W / 5 - 16, (H * .56 - 48) / 2), tH = 2 * (s + 24), dieH = H - tH - 20;
  g.fillStyle = css('--chip'); g.beginPath(); g.roundRect(0, 0, W, dieH, 10); g.fill();
  g.fillStyle = '#e8eeeb'; g.font = '700 15px "JetBrains Mono",monospace'; g.fillText('CY15V116QSN', 34, 25); g.fillStyle = '#8d9a96'; g.fillText('F-RAM 16 Mbit', 150, 25);
  g.beginPath(); g.arc(19, 20, 5, 0, 7); g.fill();
  const cols = 128, rows = 16, w = (W - 24) / cols, h = (dieH - 48) / rows, on = sweep * cols * rows;
  for (let i = 0; i < cols * rows; i++) { const x = 12 + i % cols * w, y = 38 + (i / cols | 0) * h; g.fillStyle = i > on ? '#1d2324' : (i < 10 ? i !== 7 || slots[7] : i === 13 || i === 14) && sweep >= 1 ? css('--gold') : '#3d4749'; g.fillRect(x, y, w - 1, h - 1.2); }
  tiles = [];
  if (sweep >= 1) { g.strokeStyle = css('--gold'); g.lineWidth = 2; g.beginPath(); g.moveTo(12, 38 + h); g.lineTo(6, dieH + 14); g.moveTo(12 + 10 * w, 38 + h); g.lineTo(W - 6, dieH + 14); g.stroke(); }
  for (let i = 0; i < 10; i++) {
    const x = i % 5 * W / 5 + (W / 5 - s) / 2, y = dieH + 20 + (i / 5 | 0) * (s + 24), t = i === 8 ? connected && card : thumbs[i];
    g.fillStyle = css('--chip'); g.fillRect(x, y, s, s);
    if (t) { const c = s / 32; for (let a = 0; a < 1024; a++) { g.globalAlpha = t[a] ? .5 + t[a] / 255 * .5 : .2; g.fillStyle = zone(a); g.fillRect(x + a % 32 * c, y + (a >> 5) * c, Math.max(c - .4, .8), Math.max(c - .4, .8)); } g.globalAlpha = 1; }
    if (i === 8 && connected) { g.strokeStyle = css('--ink'); g.lineWidth = 3; g.strokeRect(x - 2, y - 2, s + 4, s + 4); }
    g.fillStyle = css(i === 8 ? '--ink' : '--soft'); g.font = '600 14px Inter,sans-serif'; g.textAlign = 'center'; g.fillText(['List', 'Card 1', 'Card 2', 'Card 3', 'Card 4', 'Card 5', 'Card 6', 'Made', 'On the stick', 'Repair log'][i], x + s / 2, y + s + 17); g.textAlign = 'left';
    tiles.push([x, y, s, i]);
  }
}
function viewConnect() {
  const v = $('view'), w = el('div', 'chipwrap'), b = el('div', 'box'), l = el('div', 'lib');
  chipCv = el('canvas'); chipCv.setAttribute('role', 'img'); chipCv.setAttribute('aria-label', 'The F-RAM as 2,048 squares; the first ten are larger below'); b.append(chipCv); w.append(b, l); v.replaceChildren(w);
  chipCv.onclick = e => { const r = chipCv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top, t = tiles.find(([a, c, s]) => x >= a && x <= a + s && y >= c && y <= c + s); if (t && connected && !busy && t[3] > 0 && t[3] < 7) cmd('plug ' + t[3]); };
  library(l); drawChip();
}
function library(l = document.querySelector('.lib')) {
  if (!l) return;
  if (!connected) { l.replaceChildren(el('p', '', 'The library of real RAM cards appears here.')); return; }
  l.replaceChildren(el('p', '', `Real cards${realFram() ? ' in the F-RAM' : ''}. Pick one for the stick:`), ...[1, 2, 3, 4, 5, 6].filter(i => slots[i]).map(i => { const b = el('button'); b.append(el('span', '', i), el('span', '', slots[i])); b.setAttribute('aria-pressed', stick === i); b.disabled = busy > 0; b.onclick = () => cmd('plug ' + i); return b; }));
}
const connect = () => queueUp(async () => {
  say('Connecting', 'First the board tells who it is. Then it reads its list of cards.');
  const h = await send('hello');
  if (!h.fw.startsWith('keyway')) return say('This is not the show', `The board says: ${h.fw}. Write the show on it again with flash.bat.`);
  const m = await send('map');
  slots = Object.fromEntries(m.slots);
  await tween(900, p => { sweep = p; drawChip(); });
  connected = true; library();
  for (const i of [0, 1, 2, 3, 4, 5, 6, 7, 9]) { thumbs[i] = await fetchCard(i); drawChip(); await wait(90); }
  const c = await fetchCard(); await take(c, origin && sameCard(c)); drawChip(); // the same card again: the page still knows how it was
  const real = Object.keys(slots).filter(i => i < 7).length;
  say(`${real + (slots[7] ? 6 : 5)}${realFram() ? ' of 2,048' : ''} places are in use`, `The ${realFram() ? 'F-RAM' : 'board'} holds ${real} real RAM card${real > 1 ? 's' : ''},${slots[7] ? ' a card made here,' : ''} the card that is on the stick now, a repair log, a list with a second copy, and a test pattern.` + (kind === 'emulated' ? ` The processor answered: ${h.cpu}, a Cortex-M4.` : '') + (!realFram() ? ' Ordinary memory stands in for the F-RAM here, so nothing stays without power.' : h.new ? ' At this start the board wrote all of it anew. If somebody had made a card before, it is gone, and so is the old repair log.' : ''));
  $('sub').append(advice(locked(h) + unpowered(h) + (!h.mv ? '' : h.mv < 1710 ? ` Pin PC1 measures ${millivolt(h.mv)}, and that is too low. A loose contact can also make a high voltage look low, so measure with the multimeter before you turn anything.`
    : h.mv > 1890 ? ` Pin PC1 measures ${millivolt(h.mv)}, but the F-RAM needs 1,710 to 1,890.` : ` Pin PC1 measures ${millivolt(h.mv)}. The F-RAM needs 1,710 to 1,890.`)));
});
async function take(c, keep) { card = c; orig = null; if (!keep) { ref = c.slice(); another(c); } state = [0, 0, 0, 0]; if (document.querySelector('.rows')) rowsPaint(); }

/* ------------------------------------------------ act 2: decode */
let decCv, pick = 1, prof = 0, opened = 0, facts = [];
const u16 = a => card[a] | card[a + 1] << 8;
function buildFacts(text) {
  const rows = text.split('\n').map(l => l.split('|')).map(r => r[0] === 'prof' ? [r[0], r[1], r.slice(2, -8).join('|'), ...r.slice(-8)] : r), x = rows.find(r => r[0] === 'prof' && r[1] === 'X' + (prof + 1)), e = rows.find(r => r[0] === 'prof' && r[1] === 'E' + (prof + 1)), p = x || e;
  if (!p) return [];
  const B = x ? 704 + 64 * prof : 842 + 40 * prof, V = x ? B + 1 : B, C = x ? B + 5 : B + 4, T = x ? B + 13 : B + 6, ck = u16(C);
  const by = a => `${hx(card[a])} ${hx(card[a + 1])}`, t = (n, i, d) => ({ k: n, v: `${p[5 + i]} ticks`, at: [T + 2 * i, 2], m: `${by(T + 2 * i)}  is  ${big(u16(T + 2 * i))} ps\n${big(u16(T + 2 * i))} / ${ck} ps per tick = ${p[5 + i]} ticks`, d });
  const nAt = 654 + 16 * prof;
  return [x && { k: 'Name', v: p[2] || 'none stored', at: [nAt, 16], m: `${Array.from(card.subarray(nAt, nAt + 8), b => hx(b)).join(' ')} ...\none byte per letter`, d: 'The name of the profile.' },
    { k: 'Speed', v: `${big(+p[3])} MT/s`, at: [C, 2], m: `${by(C)}  is  ${ck} ps per tick\n2,000,000 / ${ck} = ${big(Math.round(2e6 / ck))}, called ${big(+p[3])}`, d: 'How many transfers a second, in millions.' },
    t('CL', 0, 'The wait for the first data.'), t('tRCD', 1, 'Opening a row.'), t('tRP', 2, 'Closing a row.'), t('tRAS', 3, 'The shortest time that a row stays open.'),
    { k: 'Voltage', v: `${(+p[9] / 1000).toFixed(2)} V`, at: [V, 1], m: `${hx(card[V])}  is  ${card[V] >> 5} V + ${card[V] & 31} x 0.05 V\n= ${((card[V] >> 5) + (card[V] & 31) * .05).toFixed(2)} V`, d: 'What the memory chips get.' },
    x && e && { k: 'In EXPO', v: x.slice(3, 10).join() === e.slice(3, 10).join() ? 'the same numbers' : 'different', at: [842 + 40 * prof, 24], m: `The same settings, written again\nin AMD's order.`, d: 'This second copy is what heals a damaged card.' }].filter(Boolean);
}
function drawDecode() {
  if (!decCv?.isConnected) return;
  const [g, W, H] = fit(decCv), S = Math.min(W, H), c = S / 32, f = facts[pick];
  g.fillStyle = css('--chip'); g.fillRect(0, 0, S, S);
  for (let a = 0; a < 1024; a++) {
    const x = a % 32 * c, y = (a >> 5) * c, shut = a >= 640 && a < 960 && (a - 640) / 320 >= opened, hit = f && opened >= 1 && a >= f.at[0] && a < f.at[0] + f.at[1];
    g.globalAlpha = hit ? 1 : shut ? 1 : (f && opened >= 1 ? .8 : 1) * (card[a] ? .45 + card[a] / 255 * .55 : .2);
    g.fillStyle = hit ? '#e6f5c8' : shut ? '#0a0c0d' : zone(a); g.fillRect(x + .8, y + .8, c - 1.6, c - 1.6);
    if (c > 12.5 && (hit || !shut && card[a] && a >= 640 && a < 960)) { g.fillStyle = hit ? '#101715' : '#fff'; g.font = `700 ${c * .55}px "JetBrains Mono",monospace`; g.textAlign = 'center'; g.fillText(hx(card[a]), x + c / 2, y + c * .7); }
  }
  g.globalAlpha = 1;
  if (f && opened >= 1) { g.strokeStyle = '#e6f5c8'; g.lineWidth = 3; const a = f.at[0], b = Math.min(f.at[0] + f.at[1], (a >> 5) * 32 + 32); g.strokeRect(a % 32 * c - 2, (a >> 5) * c - 2, (b - a) * c + 4, c + 4); }
}
function factList() {
  const l = document.querySelector('.facts'); if (!l) return;
  const f = facts[pick];
  l.replaceChildren(...facts.map((x, i) => { const b = el('button'); b.append(el('span', '', x.k), el('b', '', x.v), el('code', '', x.at[1] > 1 ? `${x.at[0]}–${x.at[0] + x.at[1] - 1}` : x.at[0])); b.setAttribute('aria-pressed', i === pick); b.onclick = () => { pick = i; factList(); drawDecode(); say(`${x.k}: ${x.v}`, x.d); }; return b; }), ...(f ? [Object.assign(el('p', 'math', f.m), { style: 'white-space:pre-line' })] : []));
}
function viewDecode() { const w = el('div', 'dec'), b = el('div', 'box'); decCv = el('canvas'); decCv.setAttribute('role', 'img'); decCv.setAttribute('aria-label', 'The 1,024 bytes of the card'); decCv.style.cursor = 'default'; b.append(decCv); w.append(b, el('div', 'facts')); $('view').replaceChildren(w); drawDecode(); factList(); }
const decode = () => queueUp(async () => {
  const r = await send('read'); facts = []; opened = 0; factList();
  say('Opening the closed part', 'Dark squares: the 320 bytes with no official public map that we could find.');
  await tween(1100, p => { opened = p; drawDecode(); });
  facts = buildFacts(r.text); pick = Math.max(0, facts.findIndex(f => f.k === 'Speed')); factList(); drawDecode();
  const n = facts.find(f => f.k === 'Name'), s = facts.find(f => f.k === 'Speed');
  say(s ? `This card says: ${s.v}` : 'This card has no fast profile', s ? 'Click a line on the right to see which bytes hold it, and how they turn into a number.' : '');
});

/* ------------------------------------------------ acts 3 and 4: the bench */
const cells = [];
const step = (c, x) => { c ^= x << 8; for (let i = 0; i < 8; i++) c = c & 0x8000 ? (c << 1 ^ 0x1021) & 0xffff : c << 1 & 0xffff; return c; };
const bit = (v, i) => v >> (15 - i) & 1, cx = i => 777 + i * 26 + (i >> 2) * 10, SH = 196, FLOOR = 306, TIP = cx(15) + 24, topOf = v => 284 - 26 * v, DRV = 44;
let teeth = Array(16).fill(0), kd = -600, lockV = 0, cur = 0, verdict = 0, L = null;
function buildLock(S) {
  const t = (s, a, p = S) => svg('text', a, p, s);
  L = { P: [] };
  L.kl = t('Key: calculated now', { x: 18, y: 24 }); t('Lock: stored on the stick', { x: 749, y: 24 });
  svg('rect', { x: 747, y: 68, width: 480, height: 270, rx: 10, fill: 'var(--fill)', stroke: 'var(--line)', 'stroke-width': 2 }, S);
  svg('rect', { x: 746, y: 246, width: 482, height: 66, fill: 'var(--line)' }, S);
  for (let i = 0; i < 16; i++) svg('rect', { x: cx(i) - 9, y: 84, width: 18, height: 222, fill: 'var(--line)' }, S);
  L.shear = svg('line', { x1: 748, x2: 1226, y1: SH, y2: SH }, S);
  L.key = svg('g', {}, S); L.blade = svg('path', { fill: '#dfe6e3', stroke: 'var(--ink)', 'stroke-width': 2.5, 'stroke-linejoin': 'round' }, L.key);
  svg('path', { d: 'M612 278c0-38 28-66 66-66c30 0 48 14 58 34v64c-10 20-28 34-58 34c-38 0-66-28-66-66z', fill: '#dfe6e3', stroke: 'var(--ink)', 'stroke-width': 2.5 }, L.key);
  svg('circle', { cx: 672, cy: 238, r: 9, fill: 'var(--bg)', stroke: 'var(--ink)', 'stroke-width': 2.5 }, L.key);
  L.bow = t('', { x: 673, y: 291, class: 'bow' }, L.key); L.tell = t('', { x: 18, y: 122, class: 'tell' });
  for (let i = 0; i < 16; i++) L.P.push({ s: svg('path', { fill: 'none', stroke: 'var(--soft)', 'stroke-width': 2.2 }, S), v: svg('rect', { x: cx(i) - 7, width: 14, height: DRV, rx: 3, fill: 'var(--soft)' }, S), k: svg('path', {}, S) });
  const mid = n => (cx(n * 4) + cx(n * 4 + 3)) / 2;
  L.LH = [0, 1, 2, 3].map(n => t('', { x: mid(n), y: 58, class: 'hex' })); L.KH = [0, 1, 2, 3].map(n => t('', { x: mid(n), y: 376, class: 'hex' }, L.key));
}
const edge = u => { if (u >= TIP) return FLOOR; if (u >= cx(15) + 7) return topOf(teeth[15]) + (FLOOR - topOf(teeth[15])) * (u - cx(15) - 7) / 17; for (let i = 0; i < 16; i++) if (u <= cx(i) + 7) { if (u >= cx(i) - 7 || !i) return topOf(teeth[i]); const a = cx(i - 1) + 7, b = cx(i) - 7; return topOf(teeth[i - 1]) + (topOf(teeth[i]) - topOf(teeth[i - 1])) * (u - a) / (b - a); } };
function drawLock() {
  if (!L) return;
  let p = 'M730 252H756'; for (let i = 0; i < 16; i++) { const y = topOf(teeth[i]).toFixed(1); p += `L${cx(i) - 7} ${y}H${cx(i) + 7}`; }
  L.blade.setAttribute('d', p + `L${TIP} 303L${TIP - 6} 309H730Z`); L.key.setAttribute('transform', `translate(${kd.toFixed(1)} 0)`); L.bow.textContent = ['Header', 'Prof. 1', 'Prof. 2', 'EXPO'][cur];
  const kv = teeth.reduce((a, t, i) => a | (t > .5 ? 1 : 0) << (15 - i), 0); [...hx(kv, 4)].forEach((c, n) => L.KH[n].textContent = c); [...hx(lockV, 4)].forEach((c, n) => L.LH[n].textContent = c);
  let wrong = 0;
  L.P.forEach((q, i) => {
    const len = bit(lockV, i) ? 62 : 88, b = Math.min(FLOOR, edge(cx(i) - kd)), t = b - len, x = cx(i), bad = verdict && (teeth[i] > .5 ? 1 : 0) !== bit(lockV, i); wrong += bad ? 1 : 0;
    q.k.setAttribute('d', `M${x - 7} ${t + 2}H${x + 7}V${b - 6}L${x} ${b}L${x - 7} ${b - 6}Z`); q.k.setAttribute('fill', bad ? 'var(--hot)' : verdict ? `var(--c${cur})` : 'var(--gold)'); q.v.setAttribute('y', t - DRV);
    let z = `M${x} 86`; const h = (t - DRV - 86) / 6; for (let j = 0; j < 6; j++) z += `L${x + (j % 2 ? -6 : 6)} ${(86 + h * (j + .5)).toFixed(1)}`; q.s.setAttribute('d', z + `L${x} ${t - DRV}`);
  });
  if (verdict) tell(wrong ? `${wrong} of 16 teeth ${wrong === 1 ? 'is' : 'are'} wrong` : '16 of 16 teeth match');
  L.shear.setAttribute('stroke', verdict === 1 ? `var(--c${cur})` : 'var(--soft)'); L.shear.setAttribute('stroke-width', verdict === 1 ? 7 : 2); L.shear.setAttribute('stroke-dasharray', verdict === 1 ? 'none' : '7 6');
}
const tell = t => { if (L) L.tell.textContent = t; };
function rowsBuild() {
  cells.length = 0; const w = el('div', 'rows');
  BLOCKS.forEach((b, k) => {
    const r = el('div', 'row'); r.style.setProperty('--c', `var(--c${k})`); const g = el('div', 'cells'); g.setAttribute('aria-hidden', true);
    for (let i = 0; i < b.len; i++) { const c = el('i', i >= b.len - 2 ? 'seal' : ''); c.dataset.a = b.at + i; g.append(c); cells[b.at + i] = c; }
    b.res = el('span', 'name', b.n); r.append(el('span', 'lamp'), b.res, g); b.row = r; w.append(r);
  });
  w.onclick = e => { const a = e.target.dataset.a; if (a && !busy && connected && act !== 'make' && act !== 'file') cmd(`poke ${a} ${hx(card[a] ^ 1 + (Math.random() * 254 | 0))}`); };
  return w;
}
let orig = null;
const paint = (a, cls) => { const c = cells[a]; if (!c) return; c.dataset.o = orig && act === 'file' ? orig[a - 640] : ''; c.style.setProperty('--v', card[a] ? (14 + card[a] / 255 * 52).toFixed(0) + '%' : '8%'); c.title = `Byte ${a}: ${hx(card[a])}`; c.classList.toggle('x', card[a] !== ref[a] && cls !== 'new'); c.classList.toggle('new', cls === 'new'); };
const lampPaint = () => BLOCKS.forEach((b, i) => { if (!b.row) return; b.row.classList.toggle('ok', state[i] === 1); b.row.classList.toggle('bad', state[i] === 2); });
function rowsPaint() { for (let a = 640; a < 960; a++) { paint(a); cells[a]?.classList.remove('s'); } lampPaint(); }
function viewBench() {
  const w = el('div', 'bench'), s = svg('svg', { viewBox: innerWidth < 700 ? '596 0 640 392' : '0 0 1240 392', role: 'img', 'aria-label': 'The checksum as a key with 16 teeth, and the stored checksum as its lock' });
  w.append(s, rowsBuild()); $('view').replaceChildren(w); buildLock(s); verdict = 0; kd = -600; lockV = card[702] | card[703] << 8; cur = 0; teeth.fill(0); drawLock(); rowsPaint();
}
async function showCheck(a) {
  if (!document.querySelector('.bench')) go('break');
  state = [0, 0, 0, 0]; rowsPaint(); tell('');
  const sp = act === 'heal' ? .75 : 1;
  for (let k = 0; k < 4; k++) {
    const b = BLOCKS[k], n = b.len - 2, st = [0]; cur = k; verdict = 0; kd = -600; lockV = parseInt(a.kept[k], 16);
    for (let i = 0; i < n; i++) st.push(step(st[i], card[b.at + i])); st[n] = parseInt(a.calc[k], 16);
    let done = 0; tell(`Cutting the ${b.n} key`);
    await tween(560 * sp, p => { const m = Math.round(p * n); for (; done < m; done++) cells[b.at + done].classList.add('s'); for (let i = 0; i < 16; i++) teeth[i] += (bit(st[m], i) - teeth[i]) * (p === 1 ? 1 : .55); drawLock(); });
    await tween(430 * sp, p => { kd = -600 * (1 - (p < .5 ? 2 * p * p : 1 - (2 - 2 * p) ** 2 / 2)); drawLock(); });
    const good = a.ok >> k & 1; verdict = good ? 1 : 2; state[k] = verdict; lampPaint(); drawLock();
    if (good) tone(b.hz); else { tone(110, .7, 'sawtooth'); await tween(320, p => { kd = Math.sin(p * 25) * 7 * (1 - p); drawLock(); }); kd = 0; drawLock(); }
    await wait((good ? 260 : 620) * sp);
  }
  const bad = 15 & ~a.ok;
  if (bad) { const k = [0, 1, 2, 3].find(i => bad >> i & 1); if (k !== cur) { cur = k; lockV = parseInt(a.kept[k], 16); const v = parseInt(a.calc[k], 16); teeth = teeth.map((_, i) => bit(v, i)); verdict = 2; drawLock(); } }
  return bad;
}
async function flights(next, healed) {
  const box = document.querySelector('.bench').getBoundingClientRect(), jobs = [];
  for (let n = 0; n < 2; n++) for (const [, xo, eo, len] of FIELDS) {
    const X = 704 + 64 * n + xo, E = 842 + 40 * n + eo, [from, to] = healed & 8 ? [X, E] : healed & (2 << n) ? [E, X] : [];
    if (from && next.subarray(to, to + len).some(Boolean)) jobs.push([from, to, len]);
  }
  await Promise.all(jobs.map(async ([from, to, len], i) => {
    await wait(i * 62);
    const a = cells[from].getBoundingClientRect(), b = cells[to].getBoundingClientRect(), f = el('span', 'fly', Array.from(next.subarray(to, to + len), x => hx(x)).join(' '));
    document.querySelector('.bench')?.append(f);
    if (!still && !document.hidden) { const at = r => `translate(${r.left - box.left - 8}px,${r.top - box.top - 4}px)`; try { await f.animate([{ transform: at(a) + ' scale(.7)' }, { transform: `translate(${(a.left + b.left) / 2 - box.left}px,${Math.min(a.top, b.top) - box.top - 70}px) scale(1.25)`, offset: .5 }, { transform: at(b) + ' scale(.8)' }], { duration: 640, easing: 'ease-in-out' }).finished; } catch {} }
    f.remove(); for (let j = 0; j < len; j++) { card[to + j] = next[to + j]; paint(to + j, 'new'); } tone(300 + i * 14, .05, 'square');
  }));
}
/* The four places for a profile, and the numbers in one of them, as a person reads them. Without a clock there is no profile. */
const PLACES = [['Intel', 1, 704, 1], ['Intel', 2, 768, 2], ['AMD', 1, 842, 3], ['AMD', 2, 882, 3]].map(([maker, no, at, block]) => ({ maker, at, block: BLOCKS[block], n: `${maker}\u2019s Profile ${no}` }));
function numbers(c, { maker, at }) {
  const intel = maker === 'Intel', two = a => c[at + a] | c[at + a + 1] << 8, ck = two(intel ? 5 : 4), t = i => two((intel ? 13 : 6) + 2 * i), ticks = i => Math.round(t(i) / ck), mv = a => `${big((c[at + a] >> 5) * 1000 + (c[at + a] & 31) * 50)} mV`;
  return ck && { speed: `${big(Math.round(2e4 / ck) * 100)} MT/s`, CL: ticks(0), tRCD: ticks(1), tRP: ticks(2), tRAS: ticks(3), tRC: ticks(4), tWR: ticks(5), tRFC1: `${t(6)} ns`, tRFC2: `${t(7)} ns`, tRFCsb: `${t(8)} ns`,
    ...intel ? { VDD: mv(1), VDDQ: mv(2), VPP: mv(0), 'controller voltage': mv(4) } : { VDD: mv(0), VDDQ: mv(1), VPP: mv(2) } };
}
const speedText = c => ['Intel', 'AMD'].map(m => { const l = PLACES.filter(p => p.maker === m), v = l.filter(p => fits(c, p.block)).map(p => numbers(c, p)).filter(Boolean).map(x => x.speed.slice(0, -5)); return `${m} ${v.length ? and(v) + ' MT/s' : l.every(p => fits(c, p.block)) ? 'nothing' : 'damaged'}`; }).join(', ');
/* Does this card still have the numbers of the old one? null: yes. A damaged block has no numbers that count.
   from: after a heal, where the new ones come from. Intel's part is always made from AMD's copy, and AMD's from Intel's. */
function compare(was, now) {
  const gone = [], fresh = [], moved = [], keys = { Intel: new Set(), AMD: new Set() };
  PLACES.forEach((p, i) => {
    if (!fits(now, p.block)) return;
    const a = numbers(was, p), b = numbers(now, p), k = a && b ? Object.keys(b).filter(k => a[k] !== b[k]) : [];
    if (a && !b) gone.push(p); if (b && !a) fresh.push(p);
    if (k.length) { moved.push(`${p.n}: ${k.slice(0, 8).map(k => `${k} ${a[k]} is ${b[k]} now`).join(', ')}${k.length > 8 ? `, and ${k.length - 8} more` : ''}.`); k.forEach(k => keys[p.maker].add(k)); }
  });
  if (!gone.length && !fresh.length && !moved.length) return null;
  const alone = keys.Intel.delete('controller voltage'), from = [], many = keys.Intel.size + keys.AMD.size > 1;
  for (const [maker, other] of [['Intel', 'AMD'], ['AMD', 'Intel']]) {
    const f = fresh.filter(p => p.maker === maker).length, n = keys[maker].size;
    if (f) from.push(` The board made ${maker}\u2019s new profile${f > 1 ? 's' : ''} from ${other}\u2019s copy.`);
    if (n) from.push(` The new number${n > 1 ? 's' : ''} in ${maker}\u2019s part ${n > 1 ? 'come' : 'comes'} from ${other}\u2019s copy: the two copies were not the same.`);
  }
  if (alone) from.push(' AMD\u2019s copy does not hold the controller voltage, so the board wrote its usual value.');
  const why = gone.length ? 'a profile is missing' : fresh.length ? fresh.length > 1 ? 'there are new profiles' : 'there is a new profile' : many ? 'some numbers have changed' : 'a number has changed';
  return { why, title: gone.length ? 'A profile is missing now' : `Every key fits, but ${why}`,
    text: [...gone.length || fresh.length ? [`Before: ${speedText(was)}. Now: ${speedText(now)}.`] : [], ...moved].join(' '),
    from: from.join('') };
}
const whole = c => BLOCKS.every(b => fits(c, b)), another = c => { origin = whole(c) ? c.slice() : null; }, sameCard = c => c.every((v, a) => a >= 640 || v === card[a]); // the open half tells which card it is
const repairs = () => (thumbs[9] || []).reduce((n, v, a) => n + (a % 4 === 3 && v), 0); // each entry of the repair log ends with 1
const NOT_SEEN = 'This page did not see the card before the damage, so it can\u2019t compare them.';
/* The same for Check: the page remembers what a heal has changed until another card comes. */
const remember = () => { const d = origin && compare(origin, card); return !origin ? NOT_SEEN : d ? `But ${d.why}. ${d.text}` : 'This card is healthy.'; };
/* Every key fits. Is it the old card, too? */
function healthy(next, diff) {
  const differ = (from, to) => { let n = 0; for (let q = from; q < to; q++) n += next[q] !== origin[q]; return n; };
  if (!origin) return ['Every key fits again', NOT_SEEN];
  if (diff) return [diff.title, diff.text + diff.from];
  const fine = differ(704, 960);
  return ['The card is healthy again', fine ? `${fine} byte${fine > 1 ? 's' : ''} differ${fine > 1 ? '' : 's'} from the original, but every key fits: this maker chose some finer values by itself.` : differ(640, 704) ? 'The profiles have all their old bytes.' : 'Every byte is the same as before the damage.'];
}
/* What a heal has left, and why (core/src/heal.rs). A key that fits is not enough: an empty block has one too. */
function stillBroken(left, next) {
  const has = i => fits(next, PLACES[i].block) && numbers(next, PLACES[i]), amd = has(2) ? 'AMD\u2019s copy is whole, but ' : '';
  const why = amd && left & 4 ? `${amd}without a second profile. ${left & 1 ? 'So nobody can say if there was one here, and the board doesn\u2019t guess.' : 'So the board can\u2019t rebuild this one.'}`
    : left === 1 ? `${amd}Intel\u2019s Profile 1 is empty, and the board makes the header from that one.`
    : (left & 5) === 5 && has(0) ? 'Profile 1 is whole, but nobody can say if there was a second one, so the board doesn\u2019t guess.'
    : 'No complete copy of the numbers is left, so the board doesn\u2019t guess.';
  // The text file is the one of card 1. It gives the numbers back only if this card had them.
  return `${names(left)} ${left & left - 1 ? 'are' : 'is'} still broken. ${why}` + (origin && stick === 1 && thumbs[1] && !compare(thumbs[1], origin) ? ' The numbers in the text file can bring them back.' : '');
}
async function showHeal(a) {
  if (act !== 'heal') go('heal');
  const next = await fetchCard();
  if (!a.broken) { const d = origin && compare(origin, next); say('Nothing to repair', d ? `${d.title}. ${d.text}` : 'Every key fits. Break something first.'); return; }
  if (a.healed && thumbs[9]) thumbs[9].set([a.broken, a.healed, a.left, 1], (a.repairs - 1) % 256 * 4); // the entry that the board has just made in its repair log
  if (a.healed) {
    if (a.healed > 1 && !PLACES.some(p => a.healed >> BLOCKS.indexOf(p.block) & 1 && numbers(next, p))) say('An empty part is empty again', 'There was no profile, so no number is copied.');
    else say(a.healed & 8 && a.healed !== 15 ? 'Intel\u2019s copy repairs AMD\u2019s' : a.healed & 6 ? 'AMD\u2019s copy repairs Intel\u2019s' : 'The profiles repair the header', 'Every gold number is copied from the healthy twin. Then the board writes a new checksum.');
    tell(''); verdict = 0; kd = -600; drawLock();
    await flights(next, a.healed);
    for (let q = 640; q < 960; q++) if (card[q] !== next[q]) { card[q] = next[q]; paint(q, 'new'); if (q % 4 === 0) await wait(10); }
    const list = BLOCKS.filter((_, i) => a.healed >> i & 1), all = list.reduce((s, b) => s + b.len, 0), same = list.reduce((s, b) => { for (let q = b.at; q < b.at + b.len; q++) s += next[q] === origin?.[q]; return s; }, 0), diff = origin && compare(origin, next);
    await wait(350); const c = await send('check'); await showCheck(c);
    tell(origin ? `${same} of ${all} bytes are back` : '');
    const [title, text] = a.left ? [`Repaired: ${names(a.healed)}`, stillBroken(a.left, next) + (diff ? ` ${diff.text}${diff.from}` : '')] : healthy(next, diff);
    say(title, text + (a.names && !(origin && !origin.subarray(640, 704).some(Boolean)) ? ' The profile names were lost with the header, so they are new.' : ''));
    if (!a.left && !origin) { ref = next.slice(); rowsPaint(); }
  } else { card = next; say('The board can\u2019t repair this', stillBroken(a.left, next)); }
}
/* Is this the text file of card 1? A script can write another one while the page shows Heal. Then act 5 shows it. */
const bare = t => t.split('\n').map(l => ascii(l).trim()).filter(l => l && l[0] !== '#').join('\n'), isBox = () => bare(sent) === bare(KW_BOX);
async function showLabel(a) {
  if (act !== 'heal') go('heal');
  if (a.err) return refused(a);
  const next = await fetchCard(); say('Only the numbers in the text file', '6000, CL 38-38-38-78, 1.25 V and 5600, CL 40-40-40-84, 1.20 V. Nothing is copied from the old bytes.');
  verdict = 0; kd = -600; drawLock(); let ok = 0; const known = origin, diff = known && compare(known, next);
  await tween(1700, p => { const m = Math.round(p * 320); for (; ok < m; ok++) { const q = 640 + ok; card[q] = next[q]; paint(q, 'new'); } let same = 0; for (let q = 640; q < 640 + ok; q++) same += next[q] === known?.[q]; if (known) tell(`${same} of 320 bytes match`); });
  await wait(300); await showCheck(await send('check')); let same = 0; for (let q = 640; q < 960; q++) same += card[q] === known?.[q];
  tell(known ? `${same} of 320 bytes match` : '');
  another(card); if (known && same === 320) return say('All 320 bytes, from a text file', 'The board rebuilt Intel\u2019s and AMD\u2019s blocks exactly as the maker wrote them.');
  say('The card has the numbers from the text file now', 'Every key fits. ' + (diff ? diff.text : known ? 'They are the old ones, and only finer values differ.' : NOT_SEEN)); ref = card.slice(); rowsPaint();
}

/* ------------------------------------------------ act 5: one open file, two formats */
const REASON = { 1: 'the public half of this card is damaged', 2: 'the file must start with ofp = "0.1"', 3: 'this line has a form that OFP doesn\u2019t know', 4: 'OFP doesn\u2019t know this word here', 5: 'this is in the file twice', 6: 'this value isn\u2019t allowed', 7: 'something is missing here', 8: 'a file needs one or two profiles, and one in each format',
  12: 'this [[unknown]] writes a byte that it must leave alone, for example a voltage', 14: 'its EXPO bytes would also be an XMP profile. That can happen by chance, and then another tras_ps in [profile.expo] helps, for example 1 more' };
const refused = a => { const n = lineNo[a.line] || 0; markLine(n); say(n ? `Line ${n} was refused` : 'The board refused this file', `The board says: ${REASON[a.err] || 'error ' + a.err}. The card wasn\u2019t changed.`); };
const SOURCES = [['Your file', 1], ['Open half of card', 2], ['The standard', 3], ['Fixed marks', 4], ['Checksums', 6], ['Empty', 0], ['Unexplained in public', 5]];
const FINER = ['trrd_l_ps', 'tccd_l_ps', 'tccd_l_wr_ps', 'tccd_l_wr2_ps', 'tfaw_ps', 'tccd_l_wtr_ps', 'tccd_s_wtr_ps', 'trtp_ps'], FINER_X = [31, 46, 34, 37, 52, 40, 43, 49];
const TIMES = ['taa_ps', 'trcd_ps', 'trp_ps', 'tras_ps', 'trc_ps', 'twr_ps', 'trfc1_ns', 'trfc2_ns', 'trfcsb_ns'], TICKS = { cl: 0, trcd: 1, trp: 2, tras: 3 };
/* fileText is always what the box shows, and what "Write both formats" sends. loaded: the last text that the page itself put there.
   If they differ, a person has typed, and then only that person's own buttons (mine) replace the text. Returns false if it stays. */
let fileText = KW_BOX, loaded = KW_BOX;
const STAYS = ' The card on the board is another one now. The text that you typed stays.';
function setFile(text, mine) {
  if (!mine && fileText !== loaded) return false;
  fileText = loaded = text; const t = $('ofp'); if (t && t.value !== text) t.value = text;
  return true;
}
/* Which bytes does a line of the file decide? Intel's and AMD's places. */
function bytesOf(key, n) {
  const X = 704 + 64 * n, E = 842 + 40 * n, two = a => [a, a + 1], time = i => [two(X + 13 + 2 * i), two(E + 6 + 2 * i)];
  const i = TICKS[key] ?? TIMES.indexOf(key), f = FINER.indexOf(key);
  if (key === 'cl') return [[...two(X + 13), X + 7, X + 8, X + 9, X + 10, X + 11].filter(a => a < X + 12 && a > X + 6 ? card[a] : true), two(E + 6)];
  if (key === 'trp' || key === 'tras') return [[...time(i)[0], ...two(X + 21)], [...time(i)[1], ...two(E + 14)]];
  if (i >= 0) return time(i);
  if (f >= 0) return [two(X + FINER_X[f]), two(E + 24 + 2 * f)];
  return { speed: [two(X + 5), two(E + 4)], tck_ps: [two(X + 5), two(E + 4)], vdd_mv: [[X + 1, X + 2], [E, E + 1]], vddq_mv: [[X + 2], [E + 1]], vpp_mv: [[X], [E + 2]], vmc_mv: [[X + 4], []], name: [[...Array(16)].map((_, j) => 654 + 16 * n + j), []], boost: [[X + 59], []], command_rate: [[X + 60], []], cl_list: [[7, 8, 9, 10, 11].map(j => X + j), []], pmic: [[645, 646], []], revision: [[], [836]] }[key] || [[], []];
}
const fileLines = (text = fileText) => { let n = -1; return text.split('\n').map((t, i) => { if (/^\s*\[\[profile/.test(t)) n++; const m = /^\s*(\w+)\s*=\s*("[^"]*"|[^#]*)/.exec(t); return { i, n: Math.max(0, n), key: m?.[1], v: m?.[2].trim() }; }); };
function markLine(no) {
  const t = $('ofp'); if (!t || !no || fileText !== sent) return; // the numbers of the lines are those of the file that was sent
  const l = fileText.split('\n'), at = l.slice(0, no - 1).join('\n').length + (no > 1 ? 1 : 0);
  if (matchMedia('(pointer:fine)').matches) t.focus({ preventScroll: true });
  t.setSelectionRange(at, at + l[no - 1].length); t.scrollTop = Math.max(0, (no - 4) * parseFloat(getComputedStyle(t).lineHeight));
}
function explain() {
  const t = $('ofp'), out = $('how'); if (!t || busy) return;
  cells.forEach(c => c.classList.remove('hit'));
  const l = fileLines()[t.value.slice(0, t.selectionStart).split('\n').length - 1]; if (!l?.key) { out.textContent = 'Click a line of the file to see its bytes in both formats.'; return; }
  const [x, e] = bytesOf(l.key, l.n); [...x, ...e].forEach(a => cells[a]?.classList.add('hit'));
  if (!x.length && !e.length) { out.textContent = `${l.key} doesn\u2019t have a byte of its own.`; return; }
  const by = a => a.slice(0, l.key === 'name' ? 6 : 2).map(q => hx(card[q])).join(' ') + (l.key === 'name' ? ' ...' : ''), at = a => a.length ? `${by(a)} at byte ${a[0]}` : 'doesn\u2019t store it';
  const X = 704 + 64 * l.n, ck = u16(X + 5) || u16(842 + 40 * l.n + 4), v = +l.v;
  const sum = l.key in TICKS ? `${v} ticks x ${ck} ps = ${big(v * ck)} ps` : l.key === 'speed' ? `2,000,000 / ${v} = ${Math.floor(2e6 / v)} ps per tick` : l.key.endsWith('_mv') ? `${big(v)} mV = ${v / 1000 | 0} x 32 + ${v % 1000 / 50} = ${(v / 1000 | 0) * 32 + v % 1000 / 50}, in hex ${hx((v / 1000 | 0) * 32 + v % 1000 / 50)}` : `${l.key} = ${l.v}`;
  out.textContent = `${sum}\nIntel: ${at(x)}\nAMD: ${at(e)}`;
}
const tally = done => document.querySelectorAll('.from b').forEach(b => { b.textContent = orig ? done.reduce((s, a) => s + (orig[a - 640] === +b.dataset.o), 0) : '\u2013'; });
const ALL = [...Array(320)].map((_, i) => 640 + i);
function viewFile() {
  const w = el('div', 'onefile'), top = el('div', 'pair'), old = $('ofp'), t = old || el('textarea'), r = el('div', 'from'), ol = el('ul');
  const at = old && [document.activeElement === t, t.scrollTop]; // the same box again keeps the cursor of the person who types in it
  t.id = 'ofp'; if (!old) t.value = fileText; t.spellcheck = false; t.wrap = 'off'; t.setAttribute('aria-label', 'The Open Fast Profile file'); t.autocapitalize = 'off'; t.autocomplete = 'off';
  t.oninput = () => { fileText = t.value; explain(); }; t.onclick = t.onkeyup = explain;
  ol.append(...SOURCES.map(([n, o]) => { const li = el('li'), b = el('b', '', '\u2013'); b.dataset.o = o; const i = el('i'); i.dataset.o = o; li.append(i, b, el('span', '', n)); return li; }));
  const how = el('p', 'math'); how.id = 'how'; how.style.whiteSpace = 'pre-line'; const tl = el('p', 'match'); tl.id = 'match'; tl.setAttribute('aria-live', 'polite');
  r.append(tl, ol, how); top.append(t, r); w.append(top, rowsBuild()); L = null; $('view').replaceChildren(w); if (at) { if (at[0]) t.focus({ preventScroll: true }); t.scrollTop = at[1]; } rowsPaint(); tally(ALL); explain();
}
async function showWrite(a, mine) {
  const lines = fileLines(sent || fileText), stays = sent && !setFile(sent) && !mine ? STAYS : '';
  go('file');
  if (a.err) return refused(a);
  if (stick < 7 && !thumbs[stick]) thumbs[stick] = await fetchCard(stick);
  const next = await fetchCard(), factory = stick < 7 && thumbs[stick], done = [];
  orig = [...a.from].map(Number); state = [0, 0, 0, 0]; lampPaint(); card.fill(0, 640, 960); $('match').textContent = '';
  ALL.forEach(x => { cells[x].dataset.o = ''; cells[x].style.setProperty('--v', '3%'); cells[x].classList.remove('x', 'new', 'hit', 's'); });
  const land = x => { if (done.includes(x)) return; done.push(x); card[x] = next[x]; ref[x] = next[x]; paint(x); cells[x].classList.add('hit'); };
  const calm = () => cells.forEach(c => c.classList.remove('hit'));
  say('One line of the file, two places on the card', 'Each number goes into Intel\u2019s format and into AMD\u2019s format at the same time.');
  let note = 0;
  for (const l of lines) {
    if (!l.key) continue;
    const put = bytesOf(l.key, l.n).flat().filter(x => orig[x - 640] === 1); if (l.key === 'cl') for (let j = 0; j < 5; j++) { const x = 711 + 64 * l.n + j; if (orig[x - 640] === 1) put.push(x); }
    if (!put.length) continue;
    calm(); markLine(l.i + 1); put.forEach(land); tally(done); tone(330 + 22 * note++, .12); await wait(230);
  }
  calm();
  for (const [o, text] of [[1, null], [2, 'The rest is not secret either'], [3, null], [4, null], [0, null], [5, 'Except for these'], [6, null]]) {
    const some = ALL.filter(x => orig[x - 640] === o && !done.includes(x)); if (!some.length) continue;
    if (text) say(text, o === 2 ? 'The open half of the same card, and rules that everybody can read, fill the gaps.' : `${some.length} byte${some.length > 1 ? 's' : ''}: no public source explains them, so the file format says so openly.`);
    let k = 0; await tween(o === 5 ? 500 : o ? 420 : 200, p => { for (const m = Math.round(p * some.length); k < m; k++) land(some[k]); tally(done); }); await wait(o === 5 ? 1500 : 160); calm();
  }
  card = next; ref = next.slice(); another(next); const c = await send('check');
  for (let k = 0; k < 4; k++) { state[k] = c.ok >> k & 1 ? 1 : 2; lampPaint(); tone(BLOCKS[k].hz); await wait(200); }
  const same = factory ? ALL.reduce((s, x) => s + (next[x] === factory[x]), 0) : 0, used = orig.filter(o => o === 5).length;
  $('match').textContent = factory ? `${same} of 320 bytes match the factory` : 'All four keys fit';
  say(factory && same === 320 ? 'One open file, both formats' : 'Both formats are written, and all four keys fit', (factory && same === 320 ? `Byte for byte as the factory wrote them. ${used ? `Only ${used} of them ${used > 1 ? 'have' : 'has'} no public explanation.` : ''}` : factory ? `${320 - same} bytes differ from the factory card, because the file says something else.` : 'This card didn\u2019t exist before.') + stays);
  busy--; explain(); busy++;
}
async function showFile(a, mine) {
  if (!a.text) { go('file'); return say('No file from this card', 'It has no fast profile, or a block is damaged. Heal it first.'); }
  const stays = !setFile(a.text, mine); orig = null; go('file');
  const n = a.text.split('\n').filter(Boolean).length, u = (a.text.split('[[unknown]]').slice(1).join('').match(/0x/g) || []).length;
  say(`This card in ${n} lines`, (u ? `${u} byte${u > 1 ? 's' : ''} of 320 had no key that describes them, so the file lists them openly as unknown.` : 'Plain numbers that anyone can read, change and share.') + (stays ? ' The text field still shows the text that you typed.' : ''));
}

/* ------------------------------------------------ act 6: make */
let made = null;
function viewMake() {
  const w = el('div', 'mk'), s = svg('svg', { viewBox: '0 0 1240 330', role: 'img', 'aria-label': 'A RAM stick with the label of the new card' }); w.append(s, rowsBuild()); L = null; $('view').replaceChildren(w); rowsPaint(); drawStick(s);
}
function drawStick(s = document.querySelector('.mk svg')) {
  if (!s) return; s.replaceChildren();
  const r = (x, y, w, h, f, rx = 3, more = {}) => svg('rect', { x, y, width: w, height: h, rx, fill: f, ...more }, s);
  r(30, 28, 1180, 262, '#0a5a4e', 8); r(30, 28, 1180, 262, 'none', 8, { stroke: '#00463c', 'stroke-width': 3 });
  for (let i = 0; i < 74; i++) if (i < 40 || i > 42) r(52 + i * 15.6, 268, 10, 40, '#d9ad4e', 2);
  svg('path', { d: 'M668 312V280a12 12 0 0 1 24 0V312Z', fill: 'var(--bg)' }, s);
  for (const x of [64, 214, 936, 1086]) { r(x, 62, 100, 150, '#15191a', 5); svg('circle', { cx: x + 14, cy: 76, r: 4, fill: '#55605d' }, s); }
  r(346, 54, 558, 176, '#f6f8f4', 6); r(346, 54, 558, 46, '#101715', 6); r(346, 82, 558, 18, '#101715', 0);
  const n = made?.name || ($('nm')?.value || 'HOCAM').trim() || 'HOCAM', sp = made?.speed || +($('sp')?.value || 6000), v = made?.t || SPEEDS[sp];
  svg('text', { x: 366, y: 86, fill: '#e6f5c8', 'font-size': 22, class: 'sticker' }, s, 'KEYWAY'); svg('text', { x: 884, y: 86, fill: '#e6f5c8', 'font-size': 20, 'text-anchor': 'end', class: 'sticker' }, s, made ? 'WRITTEN' : 'NOT WRITTEN YET');
  svg('text', { x: 366, y: 160, fill: '#101715', 'font-size': Math.min(58, 520 / Math.max(n.length, 1) * 1.62), class: 'sticker', opacity: made ? 1 : .38 }, s, n);
  svg('text', { x: 366, y: 206, fill: '#101715', 'font-size': 27, class: 'sticker', opacity: made ? 1 : .38 }, s, `DDR5-${sp}  CL${v.slice(0, 4).join('-')}  ${(v[4] / 1000).toFixed(2)} V`);
}
const clean = t => ascii(t).replace(/["\\]/g, '').trim().slice(0, 16).trim();
const newFile = (name, speed) => `ofp = "0.1"\n\n[[profile]]\nname = "${name}"\nspeed = ${speed}\n` + ['cl', 'trcd', 'trp', 'tras', 'vdd_mv'].map((k, i) => `${k} = ${SPEEDS[speed][i]}\n`).join('');
const label = text => { const of = k => (new RegExp(`^\\s*${k}\\s*=\\s*"?([^"\\n#]*)`, 'm').exec(text)?.[1] || '').trim(); return { name: of('name') || 'no name', speed: +of('speed'), t: ['cl', 'trcd', 'trp', 'tras', 'vdd_mv'].map(k => +of(k)) }; };
async function showMake(a) {
  if (act !== 'make') go('make');
  if (a.err) return refused(a);
  const written = label(sent), stays = !setFile(sent); made = null;
  const next = await fetchCard(); say('Writing a card that never existed', 'Your numbers become bytes, in Intel\u2019s and in AMD\u2019s order.');
  let i = 640; await tween(1500, p => { const m = 640 + Math.round(p * 320); for (; i < m; i++) { card[i] = next[i]; ref[i] = next[i]; paint(i, 'new'); if (i % 32 === 0) tone(280 + (i - 640), .04, 'square'); } });
  ref = next.slice(); card = next; another(next); made = written; drawStick(); stick = 7; slots[7] = 'KEYWAY-DEMO'; thumbs[7] = next;
  const c = await send('check');
  if (!a.stays && real.length) await send('hello'); // the answer to make says where the new card is; if not in the F-RAM, what is left?
  for (let k = 0; k < 4; k++) { state[k] = c.ok >> k & 1 ? 1 : 2; lampPaint(); tone(BLOCKS[k].hz); await wait(230); }
  say(`${made.name} exists`, (a.stays ? 'It is in the F-RAM now, and it stays there without power.' : 'It is only in ordinary memory, so it is gone without power. With the real F-RAM it would stay.') + ' The first half is copied from a real stick; this fast part is new.' + (stays ? ' The text that you typed in act 5 stays.' : ''));
}

/* ------------------------------------------------ playing the answers */
async function play(line, a, mine) { // mine: a person pressed a button of this page
  const c = line.split(' ')[0];
  if (a.r === 'err') return;
  if (!connected && c !== 'hello' && c !== 'map') { const m = await send('map'); slots = Object.fromEntries(m.slots); connected = true; sweep = 1; await take(await fetchCard()); if (c === 'poke') { ref[a.a] = parseInt(a.was, 16); another(ref); } if (c === 'heal' && a.broken) origin = null; }
  if (c === 'poke') { if (!document.querySelector('.bench')) go('break'); card[a.a] = parseInt(a.now, 16); const k = BLOCKS.findIndex(b => a.a < b.at + b.len); state[k] = 0; lampPaint(); paint(a.a); tone(170, .12, 'square'); tell(''); verdict = 0; kd = -600; cur = k; lockV = card[BLOCKS[k].at + BLOCKS[k].len - 2] | card[BLOCKS[k].at + BLOCKS[k].len - 1] << 8; teeth.fill(0); drawLock(); say(`Byte ${a.a} is broken: ${a.was} became ${a.now}`, 'Is it noticed? Check the card.'); await wait(130); }
  else if (c === 'check' && (act === 'file' || act === 'make')) { state = BLOCKS.map((_, k) => a.ok >> k & 1 ? 1 : 2); lampPaint(); }
  else if (c === 'check') { const bad = await showCheck(a); say(bad ? `${names(bad)} ${bad & bad - 1 ? 'are' : 'is'} damaged` : 'All four keys fit', bad ? 'The key is calculated from the bytes. One wrong byte is enough to spoil it.' : remember()); }
  else if (c === 'heal') await showHeal(a);
  else if (c === 'write') await (act === 'heal' && (a.err || isBox()) ? showLabel(a) : showWrite(a, mine));
  else if (c === 'file') await showFile(a, mine);
  else if (c === 'make') await showMake(a);
  else if (c === 'plug') { stick = +line.split(' ')[1]; made = null; const stays = !setFile(KW_BOX); await take(await fetchCard()); if (act === 'connect') { library(); drawChip(); } else if (act === 'decode') { opened = 0; facts = []; factList(); drawDecode(); } say(`${slots[stick] || 'The card'} is on the stick`, 'Decode it to see what it says.' + (stays ? STAYS : '')); }
}

/* ------------------------------------------------ acts and buttons */
const ACTS = {
  connect: [viewConnect, 'Connect to the board', 'The F-RAM is one chip with 2 MB. Every small square can hold a whole RAM card.'],
  decode: [viewDecode, 'What does this card say?', '1,024 bytes. The dark ones are the fast profile, in two formats.'],
  break: [viewBench, 'Break it', 'Four blocks, and each one has its own lock. Click any square, use the buttons, or run the script.'],
  heal: [viewBench, 'Heal it', 'RAM stores its fast settings twice, once for Intel and once for AMD. A healthy copy can repair the other.'],
  file: [viewFile, 'One open file, two formats', 'The numbers stand in a small open text file. The board turns it into Intel\u2019s format and AMD\u2019s.'],
  make: [viewMake, 'Make a new one', 'Type a name and pick a speed. The board writes a card that didn\u2019t exist before.']
};
function go(a) { act = a; for (const b of $('acts').children) b.dataset.a === a ? b.setAttribute('aria-current', 'step') : b.removeAttribute('aria-current'); if (a === 'decode') { facts = []; opened = 0; } const [v, t, s] = ACTS[a]; toolsKey = ''; tools(); v(); say(t, s); }
let toolsKey = '';
const breakSome = (block, n) => { const b = block < 0 ? [640, 320] : [BLOCKS[block].at, BLOCKS[block].len - 2], s = new Set(); while (s.size < n) s.add(b[0] + (Math.random() * b[1] | 0)); return [...s].sort((x, y) => x - y).forEach(x => cmd(`poke ${x} ${hx(card[x] ^ 1 + (Math.random() * 254 | 0))}`)); };
function tools() {
  const T = $('tools'), damaged = [...card.subarray(640, 960)].some((v, i) => v !== ref[i + 640]);
  if (toolsKey !== act) {
    toolsKey = act; const b = (t, f, c = 'b') => { const e = el('button', c, t); e.onclick = f; return e; }, code = t => el('code', 'cmd', t);
    if (act === 'connect') T.replaceChildren(b('Connect', connect, 'go'), b('Next: decode', () => go('decode')));
    if (act === 'decode') T.replaceChildren(b('Decode', decode, 'go'), b('Other profile', () => { prof ^= 1; decode(); }), b('Next: break it', () => go('break')));
    if (act === 'break') {
      const s = el('select'); s.id = 'bk'; s.setAttribute('aria-label', 'Which block'); [['3', 'EXPO'], ['1', 'Profile 1'], ['2', 'Profile 2'], ['0', 'XMP header'], ['-1', 'Anywhere']].forEach(([v, t]) => { const o = el('option', '', t); o.value = v; s.append(o); });
      T.replaceChildren(b('Break 5 bytes', () => breakSome(+s.value, 5), 'go'), s, b('Check the card', () => cmd('check')), b('Next: heal it', () => go('heal')), code('python keyway.py break'));
    }
    if (act === 'heal') T.replaceChildren(b('Heal', () => cmd('heal'), 'go'), b('Wreck both copies', () => { breakSome(1, 6); breakSome(2, 6); breakSome(3, 10); }), b('Rebuild from the text file', () => fileCmd(KW_BOX, 'write')), b('Check', () => cmd('check')), code('python keyway.py heal'));
    if (act === 'file') T.replaceChildren(b('Write both formats', () => fileCmd($('ofp').value, 'write'), 'go'), b('Read card as a file', () => cmd('file')), b('Start over', () => { setFile(KW_BOX, true); orig = null; viewFile(); }), b('Next: make', () => go('make')));
    if (act === 'make') {
      const l = el('label', '', 'Name'), n = el('input'), m = el('label', '', 'Speed'), s = el('select'); n.id = 'nm'; n.maxLength = 16; n.size = 13; n.value = 'HOCAM-6000'; n.autocomplete = 'off'; s.id = 'sp'; Object.keys(SPEEDS).forEach(k => { const o = el('option', '', 'DDR5-' + k); o.value = k; s.append(o); }); s.value = 6000;
      n.oninput = s.onchange = () => { made = null; drawStick(); }; l.append(n); m.append(s);
      n.onkeydown = e => { if (e.key === 'Enter') T.querySelector('.go').click(); };
      T.replaceChildren(l, m, b('Make it', () => { const t = clean(n.value); if (!t) return say('Give it a name first', 'Up to 16 letters, numbers or signs.'); fileCmd(newFile(t, s.value), 'make'); }, 'go'), b('Break it again', () => go('break')), code('python keyway.py make "HOCAM"'));
    }
  }
  const B = [...T.querySelectorAll('button')], next = t => B.find(b => b.textContent.startsWith(t));
  B.forEach(b => b.disabled = busy > 0 || !connected && b.textContent !== 'Connect');
  if (next('Rebuild')) next('Rebuild').disabled ||= slots[8] !== undefined && stick !== 1;
  if (act === 'heal' && next('Heal')) next('Heal').disabled ||= !damaged && !state.includes(2);
  for (const b of $('acts').children) b.disabled = busy > 0;
  document.querySelectorAll('.lib button').forEach(b => b.disabled = busy > 0);
}
$('acts').onclick = e => { const b = e.target.closest('button'); if (b && !busy) go(b.dataset.a); };
addEventListener('keydown', e => { if (e.target.matches('input,select,textarea') || e.metaKey || e.ctrlKey || e.altKey) return; const k = '123456'.indexOf(e.key); if (k >= 0 && !busy) go(Object.keys(ACTS)[k]); });
const ro = new ResizeObserver(() => { drawChip(); drawDecode(); }); ro.observe($('view'));
matchMedia('(prefers-color-scheme:dark)').addEventListener('change', () => { drawChip(); drawDecode(); });
document.fonts?.ready.then(() => { drawChip(); drawDecode(); });
findBridge().finally(() => { link(); go('connect'); });
}
