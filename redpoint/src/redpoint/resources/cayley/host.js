import {COMMIT, scenario, sample, origin, download} from './bridge.js';
const session = await fetch('session.json').then(response => {
  if (!response.ok) throw new Error('Session policy unavailable');
  return response.json();
});
document.getElementById('network').textContent = {
  offline: 'OFFLINE · no external data requests',
  scenery: 'ONLINE SCENERY · live weather blocked',
  'live-weather': 'ONLINE SCENERY + WEATHER · provider terms apply',
}[session.network];
document.getElementById('source').textContent = `Source: lauramionel/cayley-flight-simulator @ ${session.source_commit}. MIT © 2026 Lionel Mora. Source unchanged.`;
const button = document.getElementById('help');
button.addEventListener('click', () => {
  const detail = document.getElementById('details');
  detail.hidden = !detail.hidden;
  button.setAttribute('aria-expanded', String(!detail.hidden));
});
const frame = document.getElementById('simulator');
frame.src = 'cayley/index.html';
// The upstream default requests live weather. CSP blocks it in offline/scenery
// mode, then its own fallback handles startup. Select a clearly labelled preset
// once ready rather than presenting the fallback as a current observation.
let attempts = 0;
const ready = setInterval(() => {
  const sim = frame.contentWindow?.sim;
  if (sim) {
    clearInterval(ready);
    if (session.network !== 'live-weather') {
      frame.contentDocument.querySelector('[data-v="fair"]')?.click();
    }
  } else if (++attempts >= 300) {
    clearInterval(ready);
    document.getElementById('network').textContent += ' · simulator not ready; check browser WebGL support';
  }
}, 100);
window.addEventListener('pagehide', () => clearInterval(ready), { once: true });

const status = document.getElementById('bridge-status');
const picker = document.getElementById('bridge-scenario');
const record = document.getElementById('bridge-record');
const save = document.getElementById('bridge-save');
const canApplyPreset = session.network !== 'live-weather';
picker.disabled = !canApplyPreset;
if (!canApplyPreset) status.textContent = 'Preset import requires an offline or scenery-only lab. Live weather may change asynchronously.';
let recording = null, timer = null, applying = false, closed = false;
function finish(reason) {
  clearInterval(timer); timer = null;
  if (recording) {
    recording.stop_reason = reason;
    if (recording.samples.length) download(document, 'cayley-reference.json', recording);
  }
  recording = null; record.disabled = false; save.disabled = true;
  status.textContent = reason;
}
picker.addEventListener('change', async () => {
  if (!canApplyPreset) {
    status.textContent = 'Relaunch offline or scenery-only before importing a preset scenario.';
    return;
  }
  const file = picker.files[0]; picker.value = '';
  if (!file || applying || recording) return;
  applying = true; picker.disabled = record.disabled = true;
  frame.style.pointerEvents = 'none';
  try {
    if (file.size > 4096) throw Error('Scenario exceeds 4 KB');
    const config = scenario(JSON.parse(await file.text()));
    const sim = frame.contentWindow?.sim;
    if (!sim || !sim.S.weather || !Number.isFinite(sim.S.placedAt) || sim.S.mode === 'fly') throw Error('Return to the simulator menu before applying a scenario');
    sim.S.weatherMode = config.weather; // Avoid a live-weather fetch during setAirport.
    await sim.setAirport(config.airport);
    if (closed) return;
    if (sim.S.airport.id !== config.airport) throw Error('Airport selection was superseded');
    sim.setAircraft(config.aircraft); sim.S.startMode = config.start;
    await sim.setWeather(config.weather);
    if (closed) return;
    sim.place();
    for (const key of ['weather', 'start']) {
      for (const button of frame.contentDocument.querySelectorAll(`.seg[data-key="${key}"] button`))
        button.classList.toggle('on', button.dataset.v === config[key]);
    }
    status.textContent = 'Scenario applied. Use simulator Start to fly; weather is unseeded.';
  } catch (error) { status.textContent = error.message; }
  finally { applying = false; picker.disabled = record.disabled = false; frame.style.pointerEvents = ''; }
});
record.addEventListener('click', () => {
  if (recording || applying) return;
  const sim = frame.contentWindow?.sim;
  if (!sim || sim.S.mode !== 'fly') { status.textContent = 'Start a reference flight first'; return; }
  const identity = JSON.stringify(origin(sim)), placement = sim.S.placedAt, plant = sim.fm;
  const weather = sim.S.weather, weatherMode = sim.S.weatherMode;
  recording = {schema_version:1, kind:'redpoint-cayley-reference', source_commit:COMMIT,
    physics_authority:'cayley-reference-only', origin:origin(sim), samples:[],
    weather_mode:weatherMode, weather_snapshot:JSON.parse(JSON.stringify(weather)),
    units:'SI-radians-NED-MSL', stop_reason:''};
  record.disabled = true; save.disabled = false;
  timer = setInterval(() => {
    try {
      if (sim.fm !== plant || sim.S.placedAt !== placement || JSON.stringify(origin(sim)) !== identity || sim.S.mode !== 'fly' || sim.S.weather !== weather || sim.S.weatherMode !== weatherMode) {
        finish('Flight epoch ended; start another recording after reset or selection'); return;
      }
      const row = sample(sim), rows = recording.samples, last = rows.at(-1);
      if (last && row.t < last.t) { finish('Clock reset; epoch ended'); return; }
      if (!last || row.t > last.t) rows.push(row);
      status.textContent = `Reference samples: ${rows.length} (10 Hz wall-clock, simulation timestamps)`;
      if (rows.length >= 36000) finish('Recording limit reached');
    } catch (error) { finish(error.message); }
  }, 100);
});
save.addEventListener('click', () => finish('Stopped by operator'));
window.addEventListener('pagehide', () => {
  closed = true; clearInterval(timer); recording = null;
}, {once:true});
