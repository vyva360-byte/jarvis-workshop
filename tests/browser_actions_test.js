// Actions in the page, over CDP. Usage: node tests/browser_actions_test.js <cdp-port> <jarvis-port>
// Run against a TEST server (own config and jobs folder). Speech is stubbed (nothing is heard). /chat and /api/turn are stubbed for the
// narration-order check; the Settings > Actions part uses the real server and starts one real agent job, then stops it from the Stop button.
const [cdpPort, jPort] = [process.argv[2] || 9336, process.argv[3] || 4799];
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
    window.__spoken = []; window.__chatBodies = []; window.__turnCalls = 0; window.__events = [];
    const realFetch = window.fetch.bind(window);
    window.fetch = (u, o) => {
      const url = String(u);
      if (url.includes('/chat')) { window.__chatBodies.push(JSON.parse(o.body)); const body = JSON.stringify({ answer: 'All finished, sir.', nodes: [], brain: 'normal', model: 'm', actions: [{ tool: 'write_file', ok: true }] }); return new Promise(res => setTimeout(() => res(new Response(body)), 1800)); }
      if (url.includes('/api/turn')) { window.__turnCalls++; const k = window.__turnCalls; const evs = k === 1 ? [{ kind: 'say', text: 'First step.' }, { kind: 'tool', text: 'write_file', ok: true }] : k === 2 ? [{ kind: 'say', text: 'Second step.' }] : []; const sinceN = Number((url.match(/since=(\\d+)/) || [0, 0])[1]); return Promise.resolve(new Response(JSON.stringify({ events: k <= 2 ? evs : [], next: sinceN + (k <= 2 ? evs.length : 0), done: k > 2 }))); }
      if (url.includes('/api/events') && window.__fakeEvents) { const since = Number((url.match(/since=(\\d+)/) || [0, 0])[1]); return Promise.resolve(new Response(JSON.stringify({ events: window.__fakeEvents.filter(e => e.seq > since), next: window.__fakeEvents.length ? window.__fakeEvents[window.__fakeEvents.length - 1].seq : 0, running: 0 }))); }
      return realFetch(u, o);
    };
    speechSynthesis.speak = u => { window.__spoken.push(u.text); };
    speechSynthesis.getVoices = () => [{ name: 'Test Voice A', lang: 'en-GB' }];`;

  await api('/api/reset', {});
  await api('/api/settings', { settings: { voice: { name: '' } } });
  await send('Page.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source: STUBS });
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/` }); await sleep(4500);
  await ev(`unlock(); window.__spoken = []; 1`);

  // narration order: each step is spoken as it arrives, the final answer only after the steps
  await ev(`__jarvis.submit('make me a file'); 1`); await sleep(4500);
  const sp = await ev('window.__spoken');
  if (!(await ev('window.__chatBodies.length'))) console.log('DEBUG', await ev(`JSON.stringify({status: document.getElementById('status').textContent, answer: document.getElementById('answer').textContent, spoken: window.__spoken, turn: window.__turnCalls})`));
  ok('the page sent a turn id with the chat request', (await ev('window.__chatBodies[0].turn')).startsWith('t') && (await ev('window.__chatBodies[0].text')) === 'make me a file');
  ok('narration then final answer, in that order', JSON.stringify(sp) === JSON.stringify(['First step.', 'Second step.', 'All finished, sir.']), JSON.stringify(sp));
  ok('the final answer is on screen', (await ev(`$('answer').textContent`)) === 'All finished, sir.');
  ok('status returns to idle', await ev(`!speaking`));

  // finished jobs are announced out loud, once (the page's own 3 second poll is stopped so this check is deterministic)
  await ev(`for (let i = 1; i < 500; i++) clearInterval(i); 1`); await sleep(2000);   // let a poll that was already in flight finish
  await ev(`window.__spoken = []; window.__fakeEvents = [{ seq: 1, kind: 'job_done', job: '7', line: 'Job 7 finished. The garden report is ready.' }]; evSince = null; localStorage.removeItem('jarvisEvSince'); 1`);
  await ev(`__jarvis.pollEvents()`);       // first poll sets the baseline: nothing from before is replayed
  await sleep(300);
  ok('old announcements are not replayed on load', (await ev('window.__spoken.length')) === 0);
  await ev(`window.__fakeEvents.push({ seq: 2, kind: 'job_done', job: '8', line: 'Job 8 failed: the agent crashed.' }); 1`);
  await ev(`__jarvis.pollEvents()`); await sleep(1200);
  ok('a job that finishes is spoken', JSON.stringify(await ev('window.__spoken')) === JSON.stringify(['Job 8 failed: the agent crashed.']), JSON.stringify(await ev('window.__spoken')));
  await ev(`__jarvis.pollEvents()`); await sleep(600);
  ok('and only once', (await ev('window.__spoken.length')) === 1);
  await ev(`window.__fakeEvents = null; 1`);

  // Settings > Actions, real server
  await ev(`openSettings('Actions'); 1`); await sleep(5000);
  ok('Actions tab exists and opens', (await ev(`!!document.getElementById('tab-actions') && document.getElementById('tab-actions').classList.contains('on')`)));
  ok('action-mode and limits controls are there with the server values', await ev(`document.getElementById('s-actions-enabled').checked === true && document.getElementById('s-actions-max_steps').value === '80' && document.getElementById('s-actions-max_jobs').value === '6' && document.getElementById('s-actions-agent').value === 'auto'`));
  ok('the tools list shows MCP servers and the coding agents found', await ev(`document.getElementById('act-box').innerText.includes('Coding agents found: claude') && /cua-driver|chrome-bridge|GitKraken/.test(document.getElementById('act-box').innerText)`));
  await ev(`const c = document.getElementById('s-actions-enabled'); c.checked = false; c.dispatchEvent(new Event('change')); 1`); await sleep(700);
  ok('turning action mode off saves', (await api('/api/settings')).settings.actions.enabled === false);
  await ev(`const c2 = document.getElementById('s-actions-enabled'); c2.checked = true; c2.dispatchEvent(new Event('change')); 1`); await sleep(700);
  ok('and back on', (await api('/api/settings')).settings.actions.enabled === true);
  await ev(`const m = document.getElementById('s-actions-max_jobs'); m.value = '2'; m.dispatchEvent(new Event('change')); 1`); await sleep(700);
  ok('jobs-at-once saves', (await api('/api/settings')).settings.actions.max_jobs === 2);

  await ev(`const t = document.getElementById('act-task'); t.value = 'Run Start-Sleep 300 in PowerShell and then reply done.'; document.getElementById('act-start').click(); 1`); await sleep(2500);
  ok('Start job adds a running row', await ev(`!!document.querySelector('#act-jobs .job .st.running')`), await ev(`document.getElementById('act-jobs').innerText.slice(0, 200)`));
  await ev(`document.querySelector('#act-jobs .act-log-btn').click(); 1`); await sleep(1200);
  ok('the Log button opens the job log card', await ev(`document.getElementById('act-logcard').style.display !== 'none' && document.getElementById('act-logtitle').textContent.startsWith('Job ')`));
  await ev(`document.querySelector('#act-jobs .act-stop-btn').click(); 1`);
  let jobs = [], t0 = Date.now();
  while (Date.now() - t0 < 25000) { await sleep(500); jobs = (await api('/api/actions')).jobs; if (jobs.length && jobs[0].status !== 'running') break; }
  console.log('stop took', Date.now() - t0, 'ms');
  ok('the Stop button stops the job', jobs.length >= 1 && jobs[0].status === 'stopped', JSON.stringify(jobs.map(j => j.status)));
  await sleep(3500);
  ok('the row shows stopped and the stop button is disabled', await ev(`!!document.querySelector('#act-jobs .job .st.stopped') && document.querySelector('#act-jobs .act-stop-btn').disabled`));
  ok('the stop was announced', (await api('/api/events?since=0')).events.some(e => /stopped/.test(e.line)));

  console.log(`\n${pass} pass, ${fail} fail`);
  process.exit(fail ? 1 : 0);
})().catch(e => { console.error('ERROR', e.message); process.exit(2); });
