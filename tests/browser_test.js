// Browser checks over CDP. Usage: node tests/browser_test.js <cdp-port> <jarvis-port>
// Expects a Chrome started with --remote-debugging-port. Opens the page with ?mute=1 so nothing speaks.
const [cdpPort, jPort] = [process.argv[2] || 9333, process.argv[3] || 4733];
const { JARVIS_TEST_MODEL: M_NORMAL = 'model-a', JARVIS_TEST_FALLBACK: M_FALLBACK = 'model-b', JARVIS_TEST_MODEL_2: M_UNC = 'model-c', JARVIS_TEST_MODEL_3: M_UNC2 = 'model-d' } = process.env;
const HAS = s => t => String(t).includes(s);
let n = 0, pass = 0, fail = 0;
const ok = (label, cond, extra = '') => { cond ? pass++ : fail++; console.log((cond ? 'PASS ' : 'FAIL ') + label + (extra ? '  [' + extra + ']' : '')); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

(async () => {
  const targets = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
  const page = targets.find(t => t.type === 'page' && t.url.includes(':' + jPort));
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise(r => ws.onopen = r);
  const pend = new Map();
  ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); } };
  const send = (method, params = {}) => new Promise(r => { const id = ++n; pend.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result.result.value; };

  await send('Page.enable'); await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/?mute=1` }); await sleep(4000);

  // ---- mute flag
  await ev(`window.__spoken = 0; speechSynthesis.speak = () => { window.__spoken++; }; unlock(); __jarvis.speak('hello'); __jarvis.speak('again'); 1`);
  ok('?mute=1: nothing is ever spoken (even after unlock)', (await ev('window.__spoken')) === 0 && (await ev('__jarvis.muted')) === true);
  ok('boot note count read from graph data', (await ev(`document.getElementById('count').textContent`)) === (await ev('GRAPH.nodes.length')) + ' notes indexed');
  ok('boot greeting on screen', (await ev(`document.getElementById('greet').textContent`)) === 'Hello, sir.');
  ok('FINISH_MS is 900', (await ev('FINISH_MS')) === 900);

  // ---- finish window / interrupts / wake word, with a recording fetch stub
  await ev(`window.__posts = []; window.__realFetch = window.fetch; window.fetch = (u, o) => { window.__posts.push([u, JSON.parse(o.body).text]); return Promise.resolve({ json: () => Promise.resolve({ route: null, answer: 'stub', nodes: [], brain: 'normal', model: 'm' }) }); }; window.__stops = 0; window.__origStop = stopSpeaking; stopSpeaking = () => { window.__stops++; }; 1`);
  await ev(`onFinal('what is the'); 1`); await sleep(400);
  ok('nothing dispatched before the finish window ends', (await ev('window.__posts.length')) === 0);
  await ev(`onFinal('status of Acme'); 1`); await sleep(1300);
  const posts = await ev('window.__posts.filter(p => p[0] === "/chat").map(p => p[1])');
  ok('mid-sentence pause: one combined sentence sent', posts.length === 1 && posts[0] === 'what is the status of Acme', JSON.stringify(posts));
  await ev(`window.__posts = []; onFinal('stop'); 1`); await sleep(50);
  ok('"stop" bypasses the buffer instantly', (await ev('window.__stops')) >= 1 && (await ev('window.__posts.length')) === 0);
  await ev(`handsFree = true; window.__posts = []; onFinal('what time is it'); 1`); await sleep(1300);
  ok('hands-free: sentence without the wake word is discarded', (await ev('window.__posts.length')) === 0);
  await ev(`onFinal('Jarvis what time is it'); 1`); await sleep(1400);
  const p2 = await ev('window.__posts.filter(p => p[0] === "/chat").map(p => p[1])');
  ok('hands-free: wake word stripped and sentence sent', p2.length === 1 && p2[0] === 'what time is it', JSON.stringify(p2));
  await ev(`handsFree = false; window.fetch = window.__realFetch; stopSpeaking = window.__origStop; 1`);

  // ---- real flows
  await ev(`submit('what is the status of the Lighthouse app?')`); await sleep(500);
  for (let i = 0; i < 40 && /thinking/.test(await ev(`document.getElementById('status').textContent`)); i++) await sleep(1000);
  await sleep(2500);
  ok('notes question: answer shown', (await ev(`document.getElementById('answer').textContent.length`)) > 10);
  ok('notes question: panel opened on a source node', (await ev(`document.getElementById('panel').style.display`)) === 'block' || (await ev('lit.size')) >= 4, 'lit=' + (await ev('lit.size')));
  await ev(`document.getElementById('panel').style.display='none'; lit.clear(); refresh(); 1`);
  const p0 = await ev('JSON.stringify(Graph.cameraPosition())');
  await ev(`holdIdle(1); submit('what do you think of cats?')`);
  for (let i = 0; i < 40 && /thinking/.test(await ev(`document.getElementById('status').textContent`)); i++) await sleep(1000);
  ok('opinion question: panel stays closed and nothing lit', (await ev(`document.getElementById('panel').style.display`)) !== 'block' && (await ev('lit.size')) === 0);
  const before = await ev('GRAPH.nodes.length');
  await ev(`submit('Jarvis, remember that the browser preflight-test marker is lemon curd')`); await sleep(5000);
  const after = await ev('GRAPH.nodes.length');
  ok('remember: new star born live (graph +1, count on screen)', after === before + 1 && (await ev(`document.getElementById('count').textContent`)) === after + ' notes indexed', `${before} -> ${after}`);
  ok('remember: spoken line shown', /Noted, sir/.test(await ev(`document.getElementById('answer').textContent`)));
  ok('remember: new node is in the live force graph', (await ev('Graph.graphData().nodes.length')) === after);
  await ev(`submit('switch to your uncensored brain')`); await sleep(1500);
  ok('badge shows the uncensored model after swap', (await ev(`document.getElementById('badge').textContent`)) === M_UNC);
  await ev(`submit('switch back to your normal brain')`); await sleep(1500);
  ok('badge back to normal model', (await ev(`document.getElementById('badge').textContent`)) === M_NORMAL);
  const fr = await fetch('http://127.0.0.1:' + jPort + '/forget-test', { method: 'POST', body: '{"text":"x"}', headers: { 'Content-Type': 'application/json' } }); ok('browser test note removed', fr.status === 200);
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  require('fs').writeFileSync(__dirname + '/../shot2.png', Buffer.from(shot.result.data, 'base64'));
  console.log(`${pass} pass, ${fail} fail`);
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('ERROR', e.message); process.exit(2); });
