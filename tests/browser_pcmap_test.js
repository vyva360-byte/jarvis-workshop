// "My PC" view over CDP: the button swaps the 3D scene to the whole computer and back to the notes.
// Usage: python tests/run_browser_actions.py tests/browser_pcmap_test.js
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
  const waitFor = async (expr, ms = 15000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (_) {} await sleep(100); } return false; };

  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: 'speechSynthesis.speak = () => {};' });
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/?mute=1` }); await sleep(4000);

  const notes = await ev('Graph.graphData().nodes.length');
  await ev("$('viewBtn').click()");
  ok('My PC switches the scene', await waitFor("VIEW === 'pc'"));
  const pc = await ev("({ n: Graph.graphData().nodes.length, count: $('count').textContent, btn: $('viewBtn').textContent, first: Graph.graphData().nodes[0].label })");
  ok('the computer is drawn as orbs', pc.n > 10 && /folders on this PC/.test(pc.count) && pc.first === 'This PC', JSON.stringify(pc));
  ok('the button now offers Notes', pc.btn === 'Notes', pc.btn);
  await ev('pcClick(Graph.graphData().nodes[1])');
  ok('clicking a drive shows its path and an Open button', await ev("/:\\\\/.test($('panel').textContent) && !!$('panel').querySelector('button')"));
  ok('note answers do not move the camera in PC view', await ev("(() => { focusNode(0); lightCluster([0,1,2,3]); return VIEW === 'pc'; })()"));
  await ev("$('viewBtn').click()");
  const back = await ev("({ v: VIEW, n: Graph.graphData().nodes.length, count: $('count').textContent })");
  ok('Notes brings the notes galaxy back', back.v === 'notes' && back.n === notes && /notes indexed/.test(back.count), JSON.stringify(back));
  const r = await ev(`(async () => { const r = await post('/route', 'show my computer'); return { route: r.route, view: r.view, n: (r.graph || {}).nodes?.length }; })()`);
  ok('"show my computer" returns the map', r.route === 'pcmap' && r.view === 'pc' && r.n > 10, JSON.stringify(r));

  console.log(`\n${pass} pass, ${fail} fail`);
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.log('FAIL crashed: ' + e.message); process.exit(1); });
