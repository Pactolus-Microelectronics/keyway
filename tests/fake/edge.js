// A real browser without a window, for tests/test_page.js: Microsoft Edge or Chrome, with an empty profile of its own.
// It speaks the DevTools protocol over a WebSocket (Node.js 22 or newer), so nothing has to be installed.
const { spawn } = require('child_process'), fs = require('fs'), os = require('os'), path = require('path');
const sleep = ms => new Promise(r => setTimeout(r, ms));
const places = [process.env['ProgramFiles(x86)'], process.env.ProgramFiles, process.env.LOCALAPPDATA].filter(Boolean)
  .flatMap(p => [p + '/Microsoft/Edge/Application/msedge.exe', p + '/Google/Chrome/Application/chrome.exe']).concat('/usr/bin/google-chrome', '/usr/bin/chromium');

async function launch() {
  const program = places.find(p => fs.existsSync(p));
  if (!program) throw new Error('This test needs Microsoft Edge or Chrome.');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'keyway-page-')), file = path.join(dir, 'DevToolsActivePort');
  // The page may load a font from the web. The test must not depend on that, so no name but localhost is found.
  // A browser gives the clock of a page behind another page only one tick each second. Two of the tests open two pages, so not here.
  const edge = spawn(program, ['--headless=new', '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows', '--remote-debugging-port=0', '--no-first-run', '--disable-extensions', '--mute-audio', '--window-size=1400,900',
    '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1', '--user-data-dir=' + dir, 'about:blank'], { stdio: 'ignore' });
  for (let i = 0; i < 100 && !(fs.existsSync(file) && fs.readFileSync(file, 'utf8').includes('\n')); i++) await sleep(100);
  const [port, way] = fs.readFileSync(file, 'utf8').split('\n'), ws = new WebSocket(`ws://127.0.0.1:${port}${way}`);
  await new Promise((yes, no) => { ws.onopen = yes; ws.onerror = no; });
  let id = 0; const waiting = new Map(), errors = [];
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); }
    if (m.method === 'Runtime.exceptionThrown') errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
  };
  const call = (method, params = {}, sessionId) => new Promise((yes, no) => { waiting.set(++id, m => m.error ? no(new Error(`${method}: ${m.error.message}`)) : yes(m.result)); ws.send(JSON.stringify({ id, method, params, sessionId })); });
  return {
    errors,
    /* still: the page makes no animations, as for people who asked their computer for that. */
    async open(url, still) {
      const { targetId } = await call('Target.createTarget', { url: 'about:blank' }), { sessionId } = await call('Target.attachToTarget', { targetId, flatten: true });
      await call('Runtime.enable', {}, sessionId);
      await call('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: still ? 'reduce' : 'no-preference' }] }, sessionId);
      if (process.env.KW_CPU) await call('Emulation.setCPUThrottlingRate', { rate: +process.env.KW_CPU }, sessionId); // 20: as on a computer that is 20 times slower
      await call('Page.navigate', { url }, sessionId);
      return {
        async eval(js) {
          const r = await call('Runtime.evaluate', { expression: js, awaitPromise: true, returnByValue: true, userGesture: true }, sessionId);
          if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
          return r.result.value;
        },
        /* A window of so many pixels. At 200 percent a screen of 1024 x 768 is only 512 x 384 of them, and scale is 2. */
        size: (width, height, scale = 1) => call('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: false }, sessionId),
        async reload() { for (let i = 0; ; i++) try { return await call('Page.reload', {}, sessionId); } catch (e) { if (i > 200) throw e; await sleep(50); } }, // it can't while the page is just coming
        /* What a browser does with a tab that nobody has looked at for minutes. */
        freeze: on => call('Page.setWebLifecycleState', { state: on ? 'frozen' : 'active' }, sessionId),
        close: () => call('Target.closeTarget', { targetId })
      };
    },
    async end() {
      await Promise.race([call('Browser.close').catch(() => {}), sleep(3000)]);
      if (edge.exitCode === null) await Promise.race([new Promise(r => edge.once('exit', r)), sleep(3000)]);
      edge.kill();
      for (let i = 0; i < 10; i++) try { fs.rmSync(dir, { recursive: true, force: true }); break; } catch { await sleep(300); }
    }
  };
}
module.exports = { launch, sleep };
