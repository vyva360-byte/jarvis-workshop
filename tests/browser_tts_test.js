// Azure voice playback and fallback, over CDP. Usage: node tests/browser_tts_test.js <cdp-port> <jarvis-port>
// Run against a TEST server. /api/tts, Audio and speechSynthesis.speak are stubbed in the page, so nothing is heard and nothing is billed.
const [cdpPort, jPort] = [process.argv[2] || 9335, process.argv[3] || 4799];
let n = 0, pass = 0, fail = 0;
const ok = (label, cond, extra = '') => { cond ? pass++ : fail++; console.log((cond ? 'PASS ' : 'FAIL ') + label + (extra ? '  [' + extra + ']' : '')); };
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
  const api = (p, body) => fetch(`http://127.0.0.1:${jPort}${p}`, body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}).then(r => r.json());
  const STUBS = `
    window.__tts = []; window.__browserSpoken = []; window.__played = []; window.__ttsStatus = 200;
    const realFetch = window.fetch.bind(window);
    window.fetch = (u, o) => {
      if (String(u).includes('/api/tts')) { window.__tts.push(JSON.parse(o.body)); return window.__ttsStatus === 200 ? Promise.resolve(new Response(new Blob(['ID3fak'], { type: 'audio/mpeg' }), { status: 200 })) : Promise.resolve(new Response('{}', { status: window.__ttsStatus })); }
      return realFetch(u, o);
    };
    window.Audio = function (url) { const a = { url, volume: 1, pause() {}, play() { window.__played.push(a.volume); setTimeout(() => a.onended && a.onended(), 20); return Promise.resolve(); } }; return a; };
    speechSynthesis.speak = u => { window.__browserSpoken.push(u.text); };
    speechSynthesis.getVoices = () => [{ name: 'Test Voice A', lang: 'en-GB' }];
    URL.createObjectURL = () => 'blob:stub'; URL.revokeObjectURL = () => {};`;
  const reset = () => ev(`window.__tts = []; window.__browserSpoken = []; window.__played = []; window.__ttsStatus = 200; azDownUntil = 0; 1`);
  const applyServer = async () => ev(`applySettings((${JSON.stringify(await api('/api/settings'))}).settings); 1`);

  await api('/api/reset', {});
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: STUBS });
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/` }); await sleep(4000);
  await ev(`unlock(); 1`);

  ok('default voice is the browser\'s own', (await ev('SETTINGS.voice.name')) === '');
  await api('/api/settings', { settings: { voice: { name: 'azure:en-GB-RyanNeural' } } }); await applyServer();   // the Azure checks below
  await reset();
  await ev(`__jarvis.speak('Good evening, sir. All systems are running normally. The weather in London is, as ever, disappointing.'); 1`); await sleep(600);
  const t = await ev('window.__tts');
  ok('reply is cut into sentence chunks, one /api/tts request each', t.length === 2 && t[0].text === 'Good evening, sir. All systems are running normally.', JSON.stringify(t));
  ok('requests carry the Azure voice, speed and pitch', t.every(x => x.voice === 'azure:en-GB-RyanNeural' && x.rate === 1 && x.pitch === 1));
  ok('audio played for every chunk, browser voice silent', (await ev('window.__played.length')) === t.length && (await ev('window.__browserSpoken.length')) === 0);
  ok('status returns to idle afterwards', await ev(`speaking === false`));

  await reset();
  await ev(`window.__ttsStatus = 502; __jarvis.speak('Good evening, sir. The Azure service has just fallen over.'); 1`); await sleep(700);
  const bs = await ev('window.__browserSpoken');
  ok('Azure failing: the whole reply is spoken by the browser voice instead', bs.length === 1 && /Good evening/.test(bs[0]) && /fallen over/.test(bs[0]), JSON.stringify(bs));
  ok('the fallback is recorded', (await ev('window.__lastUtt.voice')) === 'Test Voice A');
  const before = await ev('window.__tts.length');
  await ev(`window.__ttsStatus = 200; __jarvis.speak('Second reply straight after.'); 1`); await sleep(400);
  ok('after a failure Azure is not retried for a minute (no request, browser voice)', (await ev('window.__tts.length')) === before && (await ev('window.__browserSpoken.length')) === 2);
  await reset();
  await ev(`__jarvis.speak('Azure is back.'); 1`); await sleep(400);
  ok('Azure is used again once the pause is over', (await ev('window.__tts.length')) === 1 && (await ev('window.__played.length')) === 1);

  await reset();
  await ev(`window.Audio = function () { return { volume: 1, pause() {}, play() { return Promise.reject(new Error('blocked')); } }; }; __jarvis.speak('Audio element refuses to play.'); 1`); await sleep(600);
  ok('audio that cannot play also falls back to the browser voice', (await ev('window.__browserSpoken.length')) === 1);

  await api('/api/settings', { settings: { voice: { name: '' } } }); await applyServer(); await reset();
  await ev(`__jarvis.speak('Old voice please.'); 1`); await sleep(300);
  ok('"old voice" (empty name): browser voice only, no Azure request', (await ev('window.__tts.length')) === 0 && (await ev('window.__browserSpoken.length')) === 1);

  await api('/api/settings', { settings: { voice: { name: 'azure:en-GB-RyanNeural', volume: 0.6 } } }); await applyServer(); await reset();
  await ev(`window.Audio = function (url) { const a = { volume: 1, pause() {}, play() { window.__played.push(a.volume); setTimeout(() => a.onended && a.onended(), 20); return Promise.resolve(); } }; return a; }; __jarvis.speak('Quieter now.'); 1`); await sleep(400);
  ok('volume setting reaches the audio element', (await ev('window.__played[0]')) === 0.6);

  await reset();
  await ev(`__jarvis.speak('First long sentence goes here for a while. Second one follows it quite closely.'); stopSpeaking(); 1`); await sleep(400);
  ok('stop cancels playback: nothing plays after stop', (await ev('window.__played.length')) === 0 && (await ev('speaking')) === false);

  // a ?mute=1 tab never even asks Azure
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/?mute=1` }); await sleep(4000);
  await ev(`unlock(); window.__tts.length = 0; __jarvis.speak('Muted tab.'); 1`); await sleep(300);
  ok('?mute=1 tab: no Azure request, no audio', (await ev('window.__tts.length')) === 0 && (await ev('window.__played.length')) === 0);

  await api('/api/reset', {});
  console.log(`\n${pass} pass, ${fail} fail`); ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('ERROR', e); process.exit(2); });
