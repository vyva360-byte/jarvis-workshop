// Settings screen checks over CDP. Usage: node tests/browser_settings_test.js <cdp-port> <jarvis-port>
// Run it against a TEST server (JARVIS_CONFIG pointing at a temp config), never the live one: it changes and resets settings.
// Chrome must be started with --remote-debugging-port. The page is opened with ?mute=1 so nothing speaks.
const [cdpPort, jPort] = [process.argv[2] || 9334, process.argv[3] || 4799];
const { JARVIS_TEST_MODEL: M_NORMAL = 'model-a', JARVIS_TEST_FALLBACK: M_FALLBACK = 'model-b', JARVIS_TEST_MODEL_2: M_UNC = 'model-c', JARVIS_TEST_MODEL_3: M_UNC2 = 'model-d' } = process.env;
const HAS = s => t => String(t).includes(s);
let n = 0, pass = 0, fail = 0;
const ok = (label, cond, extra = '') => { cond ? pass++ : fail++; console.log((cond ? 'PASS ' : 'FAIL ') + label + (extra ? '  [' + extra + ']' : '')); };
const sleep = ms => new Promise(r => setTimeout(r, ms));
const api = async p => (await fetch(`http://127.0.0.1:${jPort}${p}`)).json();

(async () => {
  const targets = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
  const page = targets.find(t => t.type === 'page');
  const ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise(r => ws.onopen = r);
  const pend = new Map();
  ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); } };
  const send = (method, params = {}) => new Promise(r => { const id = ++n; pend.set(id, r); ws.send(JSON.stringify({ id, method, params })); });
  const ev = async expr => { const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails).slice(0, 300)); return r.result.result.value; };
  // set a form control the way a user would, then fire the event the screen listens for
  const setCtl = (id, v, evt = 'change') => ev(`(() => { const e = document.getElementById(${JSON.stringify(id)}); if (!e) throw new Error('no control ${id}'); if (e.type === 'checkbox') e.checked = ${JSON.stringify(v)}; else e.value = ${JSON.stringify(String(v))}; e.dispatchEvent(new Event(${JSON.stringify(evt)}, { bubbles: true })); return 1; })()`);
  const click = id => ev(`document.getElementById(${JSON.stringify(id)}).click(); 1`);
  const waitFor = async (expr, ms = 8000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch (_) {} await sleep(150); } return false; };

  await fetch(`http://127.0.0.1:${jPort}/api/reset`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });   // start from the defaults
  await send('Page.enable');
  // fake voices so the test does not depend on what this machine has installed
  await send('Page.addScriptToEvaluateOnNewDocument', { source: `
    window.__fake = [{ name: 'Test Voice A', lang: 'en-GB' }, { name: 'Test Voice B', lang: 'en-US' }, { name: 'Test Voice Sonia Online', lang: 'en-GB' }];
    speechSynthesis.getVoices = () => window.__fake;
    window.confirm = () => true;` });
  await send('Page.navigate', { url: `http://127.0.0.1:${jPort}/?mute=1` }); await sleep(4000);

  // ---- open from the gear
  ok('gear button exists', await ev(`!!document.getElementById('gear')`));
  await click('gear');
  ok('gear opens the settings screen', await waitFor(`document.getElementById('settings').style.display === 'block' && document.getElementById('s-body').children.length > 3`));
  ok('every tab is there', (await ev(`[...document.querySelectorAll('#s-top .tab')].map(b => b.textContent).join(',')`)) === 'Voice,Brains,Personality,Listening,Notes,Look,Actions,Server,Backup');

  // ---- Voice: pick a voice, speed, pitch, volume, mute, preview
  const opts = await ev(`[...document.getElementById('s-voice-name').options].map(o => o.value)`);
  ok('voice list offers every browser voice', ['Test Voice A', 'Test Voice B', 'Test Voice Sonia Online'].every(v => opts.includes(v)) && opts.includes('') && opts.includes('azure:en-GB-RyanNeural') && opts.includes('azure:en-GB-ThomasNeural'), JSON.stringify(opts));
  await setCtl('s-voice-name', 'Test Voice B');
  ok('voice choice saved on the server', await waitFor(`1`) && (await (async () => { await sleep(600); return (await api('/api/settings')).settings.voice.name; })()) === 'Test Voice B');
  await setCtl('s-voice-rate', 1.4, 'input'); await setCtl('s-voice-rate', 1.4);
  await setCtl('s-voice-pitch', 0.7, 'input'); await setCtl('s-voice-pitch', 0.7);
  await setCtl('s-voice-volume', 0.6, 'input'); await setCtl('s-voice-volume', 0.6); await sleep(700);
  const sv = (await api('/api/settings')).settings.voice;
  ok('speed, pitch, volume saved', sv.rate === 1.4 && sv.pitch === 0.7 && sv.volume === 0.6, JSON.stringify(sv));
  const utt = await ev(`(__jarvis.buildUtterance('hello'), window.__lastUtt)`);
  ok('the next utterance uses them live (no restart)', utt.voice === 'Test Voice B' && utt.rate === 1.4 && utt.pitch === 0.7 && utt.volume === 0.6, JSON.stringify(utt));
  await click('s-preview'); const pv = await ev('window.__lastPreview');
  ok('Preview speaks a sample with the chosen voice', pv && pv.voice === 'Test Voice B' && pv.rate === 1.4 && /how I sound/.test(pv.text), JSON.stringify(pv));
  await setCtl('s-voice-mute', true); await sleep(700);
  ok('mute saved and live', (await api('/api/settings')).settings.voice.mute === true && (await ev('__jarvis.settings.voice.mute')) === true);
  await setCtl('s-voice-mute', false); await sleep(500);

  // ---- Brains: change a model through the screen, switch, boot brain, add and remove
  await click('tab-brains');
  ok('brains tab shows both brains with live model lists', await waitFor(`!!document.getElementById('brain-normal-model') && !!document.getElementById('brain-uncensored-model') && document.getElementById('brain-uncensored-model').options.length > 20`));
  await setCtl('brain-uncensored-model', M_UNC2); await sleep(900);
  let st = await api('/api/settings');
  ok('uncensored brain model changed through the screen', st.brains.find(b => b.name === 'uncensored').model === M_UNC2);
  await click('brain-uncensored-use'); await sleep(900);
  ok('Use now switches the brain and the badge shows the new model', (await ev(`document.getElementById('badge').textContent`)) === M_UNC2 && (await api('/api/state')).brain === 'uncensored');
  await click('brain-normal-use'); await sleep(900);
  ok('and back', (await ev(`document.getElementById('badge').textContent`)) === M_NORMAL);
  await click('brain-uncensored-boot'); await sleep(900);
  ok('boot brain changed', (await api('/api/settings')).boot_brain === 'uncensored');
  await click('brain-normal-boot'); await sleep(900);
  ok('boot brain restored', (await api('/api/settings')).boot_brain === 'normal');
  await setCtl('brain-uncensored-triggers', 'go wild\nuncensored mode please now'); await sleep(900);
  ok('switch phrases edited on the screen', (await api('/api/settings')).brains.find(b => b.name === 'uncensored').triggers.includes('go wild'));
  await ev(`submit('go wild')`); await sleep(1500);
  ok('the new phrase switches brains', (await api('/api/state')).brain === 'uncensored');
  await ev(`submit('switch back')`); await sleep(1500);
  await setCtl('brain-add-name', 'spare'); await setCtl('brain-add-model', 'gpt-oss-120b'); await click('brain-add-btn');
  ok('add a brain', await waitFor(`!!document.getElementById('brain-spare-model')`));
  await setCtl('brain-spare-name', 'backup'); await sleep(900);
  ok('rename a brain', (await api('/api/settings')).brains.some(b => b.name === 'backup'));
  await click('brain-backup-remove'); await sleep(900);
  ok('remove a brain', !(await api('/api/settings')).brains.some(b => b.name === 'backup'));
  await setCtl('s-triggers-fury', 'go nuclear\nlet rip'); await sleep(800);
  ok('"don\'t hold back" phrases edited', JSON.stringify((await api('/api/settings')).settings.triggers.fury) === '["go nuclear","let rip"]');

  // ---- Personality, Listening, Look, Server, Notes
  await click('tab-personality');
  await setCtl('s-persona-address', 'Boss'); await setCtl('s-persona-name', 'Friday'); await setCtl('s-persona-reply_length', 'short'); await sleep(900);
  await setCtl('s-persona-prompt', 'You are {name}. Call the user {address}. Be brief.'); await sleep(800);
  const ps = (await api('/api/settings')).settings.persona;
  ok('name, address, reply length, persona prompt saved', ps.name === 'Friday' && ps.address === 'Boss' && ps.reply_length === 'short' && ps.prompt.startsWith('You are {name}'), JSON.stringify(ps).slice(0, 160));
  ok('address applies live in the page', (await ev(`sirify('Very well, sir.')`)) === 'Very well, Boss.' && (await ev(`document.getElementById('hudname').textContent`)) === 'FRIDAY');
  await click('s-restore-prompt'); await sleep(900);
  ok('restore default prompt', /^You are \{name\}, a dry/.test((await api('/api/settings')).settings.persona.prompt));
  await click('tab-listening');
  await setCtl('s-listen-wake_word', 'Computer'); await setCtl('s-listen-finish_ms', 1300); await sleep(900);
  ok('wake word and pause saved', (await api('/api/settings')).settings.listen.wake_word === 'Computer' && (await api('/api/settings')).settings.listen.finish_ms === 1300);
  ok('wake word and FINISH_MS live', (await ev(`WAKE_RE.test('Computer, what time is it')`)) && !(await ev(`WAKE_RE.test('Jarvis what time')`)) && (await ev('FINISH_MS')) === 1300);
  await click('tab-look');
  const c0 = await ev(`colorOf({ group: 'Acme' })`);
  await setCtl('s-look-hue_shift', 120, 'input'); await setCtl('s-look-hue_shift', 120); await sleep(700);
  ok('graph colours change live', (await ev(`colorOf({ group: 'Acme' })`)) !== c0 && (await api('/api/settings')).settings.look.hue_shift === 120);
  await setCtl('s-look-glow', false); await setCtl('s-look-stars', false); await sleep(800);
  ok('glow and star field switch off live', (await ev(`getComputedStyle(document.querySelector('#graph canvas')).filter`)) === 'none' && (await ev(`getComputedStyle(document.getElementById('stars')).display`)) === 'none');
  await setCtl('s-look-background', '#101040'); await sleep(700);
  ok('background colour live', (await ev(`getComputedStyle(document.body).backgroundColor`)) === 'rgb(16, 16, 64)');
  await click('tab-server');
  ok('server tab shows port, startup options, restart', await ev(`!!document.getElementById('s-port') && !!document.getElementById('s-server-start_with_windows') && !!document.getElementById('s-restart')`));
  await click('tab-notes');
  ok('notes tab: folder, captures folder, re-index', await ev(`!!document.getElementById('s-notes-dir') && !!document.getElementById('s-notes-captures_dir') && !!document.getElementById('s-reindex')`));
  await setCtl('s-notes-captures_dir', ''); await sleep(500);

  // ---- spoken settings through the page, with the screen closed
  await click('s-close');
  ok('close button closes the screen', (await ev(`document.getElementById('settings').style.display`)) === 'none');
  await ev(`__jarvis.applySettings({ ...__jarvis.settings, persona: { ...__jarvis.settings.persona, name: 'Jarvis' }, listen: { ...__jarvis.settings.listen, wake_word: 'Jarvis' } }); 1`);
  await api('/api/settings'); await fetch(`http://127.0.0.1:${jPort}/api/settings`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ settings: { persona: { name: 'Jarvis' }, listen: { wake_word: 'Jarvis' }, voice: { pitch: 1.0, rate: 1.0, name: '' }, triggers: { fury: ["don't hold back"] } } }) });
  await ev(`submit('change your voice to sonia')`); await sleep(1500);
  ok('"change your voice to sonia" picks the matching browser voice', (await api('/api/settings')).settings.voice.name === 'Test Voice Sonia Online' && /Sonia/.test(await ev(`document.getElementById('answer').textContent`)), await ev(`document.getElementById('answer').textContent`));
  await ev(`submit('change your voice to nobody')`); await sleep(1200);
  ok('unknown voice name: refused out loud, nothing changed', /did NOT change/.test(await ev(`document.getElementById('answer').textContent`)) && (await api('/api/settings')).settings.voice.name === 'Test Voice Sonia Online');
  await ev(`submit('use a deeper voice')`); await sleep(1200);
  ok('"use a deeper voice": confirmed on screen, applied to the next utterance', /Pitch is now 0.8/.test(await ev(`document.getElementById('answer').textContent`)) && (await ev(`(__jarvis.buildUtterance('x'), window.__lastUtt.pitch)`)) === 0.8);
  await ev(`submit('talk faster')`); await sleep(1200);
  ok('"talk faster" applied live', (await ev(`(__jarvis.buildUtterance('x'), window.__lastUtt.rate)`)) === 1.15);
  await ev(`submit('call me boss')`); await sleep(1200);
  ok('"call me boss" applied live and confirmed', (await ev(`__jarvis.settings.persona.address`)) === 'boss' && /boss/.test(await ev(`document.getElementById('answer').textContent`)));
  await ev(`submit('change your wake word to Friday')`); await sleep(1200);
  ok('"change your wake word to Friday" applied live', (await ev(`WAKE_RE.test('Friday what time')`)) === true);
  await ev(`submit('use ${M_UNC2} as your uncensored brain')`); await sleep(1800);
  ok('"use <model> as your uncensored brain" confirmed', HAS(M_UNC2)(await ev(`document.getElementById('answer').textContent`)) && (await api('/api/settings')).brains.find(b => b.name === 'uncensored').model === M_UNC2);
  await ev(`submit('what are your settings')`); await sleep(1200);
  ok('"what are your settings" is shown', /Wake word Friday/.test(await ev(`document.getElementById('answer').textContent`)));
  await ev(`submit('open settings')`); await sleep(1500);
  ok('"open settings" opens the screen', (await ev(`document.getElementById('settings').style.display`)) === 'block');
  await ev(`document.getElementById('settings').style.display = 'none'; 1`);
  await ev(`submit('mute')`); await sleep(1000);
  ok('"mute" applied', (await ev('__jarvis.settings.voice.mute')) === true);
  await ev(`submit('unmute')`); await sleep(1000);

  // ---- Backup: export, reset, import
  await ev(`__jarvis.openSettings('Backup')`); await sleep(1500);
  const exp = await api('/api/export');
  ok('export has settings and no keys', exp.jarvis_settings === 1 && !JSON.stringify(exp).includes('sk-local'));
  await click('s-reset'); await sleep(1500);
  st = await api('/api/settings');
  ok('Reset to defaults through the screen', st.settings.persona.address === 'sir' && st.settings.voice.name === '' && st.settings.listen.wake_word === 'Jarvis' && st.brains.find(b => b.name === 'uncensored').model === M_UNC && st.settings.look.hue_shift === 0);
  ok('and the page follows (colours, address, glow)', (await ev(`__jarvis.settings.persona.address`)) === 'sir' && (await ev(`getComputedStyle(document.getElementById('stars')).display`)) === 'block');
  const r = await fetch(`http://127.0.0.1:${jPort}/api/import`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(exp) });
  ok('import restores the exported settings', r.status === 200 && (await api('/api/settings')).settings.persona.address === 'boss');
  const shot = await send('Page.captureScreenshot', { format: 'png' });
  require('fs').writeFileSync(__dirname + '/../shot-settings.png', Buffer.from(shot.result.data, 'base64'));
  console.log(`${pass} pass, ${fail} fail`);
  ws.close(); process.exit(fail ? 1 : 0);
})().catch(e => { console.error('ERROR', e.message); process.exit(2); });
