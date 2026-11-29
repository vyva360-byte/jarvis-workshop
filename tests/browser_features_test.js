// Page side of the new features over CDP. Usage: python tests/run_browser_actions.py tests/browser_features_test.js
// A FAKE SpeechRecognition and a FAKE live voice (rtStart replaced) prove the private wake word gate: no live-voice connection
// (the only path to Azure) is made before the wake word. Also: compare view, new Settings fields, add-brain source picker.
const [cdpPort, jPort] = [process.argv[2] || 9336, process.argv[3] || 4799];
let n = 0, pass = 0, fail = 0;
const ok = (label, cond, extra = '') => { cond ? pass++ : fail++; console.log((cond ? 'PASS ' : 'FAIL ') + label + (extra && !cond ? '  [' + extra + ']' : '')); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const targets = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
  const page = targets.find(t => t.type === 'page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise(r => ws.onopen = r);
  const pend = new Map();
  ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); } };
  const send = (method, params = {}) => new Promise(r => { const id = ++n; pend.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result.result.value; };
  const waitFor = async (expr, ms = 6000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (_) {} await sleep(100); } return false; };

  await fetch(`http://127.0.0.1:${jPort}/api/reset`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    window.__srs = []; window.__srAvail = 'available';
    class FakeSR { constructor() { this.started = 0; window.__srs.push(this); } start() { this.started++; this.live = true; } abort() { this.live = false; } stop() { this.live = false; } }
    FakeSR.available = async () => window.__srAvail;
    FakeSR.install = async () => true;
    window.SpeechRecognition = FakeSR; window.webkitSpeechRecognition = FakeSR;
    window.__say = (t, fin) => { const r = window.__srs[window.__srs.length - 1]; const res = [{ transcript: t }]; res.isFinal = fin;
      r.onresult({ resultIndex: 0, results: [res] }); };
    speechSynthesis.speak = () => {};` });
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/` }); await sleep(4000);

  // a fake live voice: counts connections, holds the mic like the real one
  await ev(`(() => {
    window.__conn = 0; window.__said = []; window.__sub = [];
    CFG.realtime_ready = true; SETTINGS.voice.engine = 'realtime'; SETTINGS.voice.name = 'azure:en-GB-RyanNeural';   // the live voice speaks itself here (a vs: voice speaks through /api/tts)
    SETTINGS.voice.mute = false; SETTINGS.listen.private_wake = true; SETTINGS.listen.awake_s = 20;
    rtStart = async () => { window.__conn++; const tr = { enabled: true, stop() {} };
      __jarvis.rt.mic = { getAudioTracks: () => [tr], getTracks: () => [tr] }; if (__jarvis.wake.hold) tr.enabled = false; __jarvis.rt.on = true; window.__track = tr; };
    rtSay = t => window.__said.push(t);
    submit = t => window.__sub.push(t);
    return 1; })()`);
  await ev(`__jarvis.setHandsFree(true); 1`);
  ok('hands-free + live voice: the local wake listener starts', await waitFor(`__jarvis.wake.on && __srs.length && __srs[__srs.length-1].started`));
  ok('the wake listener runs on-device when Chrome has the pack', await ev(`__srs[__srs.length-1].processLocally === true`));
  ok('NO live-voice connection before the wake word', await ev(`window.__conn === 0`));
  ok('status says nothing goes to Azure', /nothing goes to Azure/.test(await ev(`document.getElementById('status').textContent`)));

  await ev(`__say('what is the weather like', true); 1`); await sleep(300);
  ok('speech without the wake word: still no connection, nothing sent', await ev(`window.__conn === 0 && __sub.length === 0`));

  await ev(`__say('hey jarvis what', false); 1`);
  ok('wake word heard mid-sentence: the live voice connects early', await waitFor(`window.__conn === 1`));
  ok('...with its mic held silent until the sentence ends', await ev(`window.__track.enabled === false`));
  await ev(`__say('hey jarvis what time is it', true); 1`);
  ok('sentence done: the request after the wake word is sent', await waitFor(`__sub[0] === 'what time is it'`), await ev(`JSON.stringify(__sub)`));
  ok('mic opened for the live voice; still one connection', await ev(`window.__track.enabled === true && window.__conn === 1`));
  ok('while awake, the wake word is not needed again', await ev(`__jarvis.gated() === false`));
  ok('the local listener is off while the live voice listens', await ev(`!__jarvis.wake.on`));

  await ev(`SETTINGS.listen.awake_s = 1; __jarvis.wake.awakeUntil = Date.now() + 500; 1`);
  ok('after the quiet time the live voice hangs up', await waitFor(`!__jarvis.rt.on && __jarvis.wake.on`, 5000));
  ok('...and the wake word is needed again', await ev(`__jarvis.gated() === true`));

  await ev(`__say('hey jarvis', true); 1`);
  ok('wake word alone: connects and answers "Yes, sir?"', await waitFor(`window.__conn === 2 && __said.some(t => /yes/i.test(t))`), await ev(`JSON.stringify(__said)`));

  // no on-device pack: still gated by the browser recognizer, never the live voice
  await ev(`__jarvis.setListening(false); __jarvis.wake.local = null; window.__srAvail = 'unavailable'; window.__conn = 0; __jarvis.setListening(true); 1`);
  ok('no on-device speech: the wake listener still gates (not on-device)', await waitFor(`__jarvis.wake.on && __srs[__srs.length-1].processLocally !== true`));
  ok('...and still no live-voice connection before the wake word', await ev(`window.__conn === 0`));

  // private wake off: the live voice connects at once (the old behaviour)
  await ev(`__jarvis.setListening(false); SETTINGS.listen.private_wake = false; __jarvis.setListening(true); 1`);
  ok('private wake off: the live voice connects straight away', await waitFor(`window.__conn === 1 && !__jarvis.wake.on`));
  await ev(`__jarvis.setListening(false); __jarvis.setHandsFree(false); 1`);
  ok('mic off: the live voice and the wake listener are both stopped', await ev(`!__jarvis.rt.on && !__jarvis.wake.on`));

  // compare view: any number of brains
  await ev(`__jarvis.showCompare({ question: 'tea or coffee', rows: [
    { brain: 'normal', model: 'opus-x', seconds: 1.2, answer: 'Tea, sir.' }, { brain: 'uncensored', model: 'deep-x', seconds: 0.9, answer: 'Coffee.' },
    { brain: 'local', model: 'qwen3:8b', seconds: 3.1, answer: 'Water.' }] }); 1`);
  const cmp = await ev(`document.body.innerText`);
  ok('compare view shows every brain, its real model and answer', ['normal: opus-x', 'uncensored: deep-x', 'local: qwen3:8b', 'Tea, sir.', 'Coffee.', 'Water.'].every(s => cmp.includes(s)));

  // settings: new fields and the add-brain source picker
  await ev(`document.getElementById('gear').click(); 1`); await sleep(500);
  await ev(`[...document.querySelectorAll('#s-top .tab')].find(b => b.textContent === 'Listening').click(); 1`); await sleep(300);
  ok('Listening tab: private wake word and stay-awake fields', await ev(`!!document.getElementById('s-listen-private_wake') && document.getElementById('s-listen-awake_s').value === '20'`));
  await ev(`const i = document.getElementById('s-listen-awake_s'); i.value = '45'; i.dispatchEvent(new Event('change')); 1`); await sleep(700);
  ok('stay-awake time saved on the server', (await (await fetch(`http://127.0.0.1:${jPort}/api/settings`)).json()).settings.listen.awake_s === 45);
  await ev(`[...document.querySelectorAll('#s-top .tab')].find(b => b.textContent === 'Actions').click(); 1`); await sleep(800);
  ok('Actions tab: progress report field and reminders card', await ev(`document.getElementById('s-actions-progress_min').value === '5' && !!document.getElementById('act-reminders')`));
  await ev(`[...document.querySelectorAll('#s-top .tab')].find(b => b.textContent === 'Brains').click(); 1`); await sleep(500);
  ok('Brains tab: add-brain offers the proxy, Ollama, OpenRouter and Google', await ev(`[...document.getElementById('brain-add-source').options].map(o => o.value).join() === 'proxy,ollama,openrouter,google'`));
  await ev(`const s = document.getElementById('brain-add-source'); s.value = 'ollama'; s.dispatchEvent(new Event('change')); 1`);
  ok('picking Ollama with nothing to offer says so plainly', await waitFor(`/not running|no models/i.test(document.getElementById('brain-add-note').textContent)`), await ev(`document.getElementById('brain-add-note').textContent`));

  console.log(`\n${pass} pass, ${fail} fail`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error(e); process.exit(2); });
