// REDPOINT-owned adapter. Cayley MIT © 2026 Lionel Mora remains unchanged.
import {pathToFileURL} from 'node:url';
import {readFileSync} from 'node:fs';
const root = process.argv[2];
const {FlightModel, stillAir} = await import(pathToFileURL(`${root}/js/fdm.js`));
const {AIRCRAFT} = await import(pathToFileURL(`${root}/js/aircraft/index.js`));
const request = JSON.parse(readFileSync(0, 'utf8'));
if (request.action === 'catalog') {
  console.log(JSON.stringify(Object.values(AIRCRAFT).map(d => ({id:d.id, name:d.name,
    mass:d.mass, inertia:d.inertia, wing:{area:d.wing.area,span:d.wing.span},
    controls:d.controls, engine:d.engine, prop:d.prop, handbook:d.handbook}))));
} else {
  const d = AIRCRAFT[request.aircraft];
  if (!d) throw Error('Unknown aircraft');
  const env = {...stillAir, ground: () => request.origin.elevation_m};
  const fm = new FlightModel(d, env);
  fm.reset({alt: request.altitude_msl, speed:request.speed_mps,
    heading:request.heading_true, pitch:request.pitch, running:!!d.engine,
    throttle:request.controls.throttle});
  Object.assign(fm.ctl, request.controls);
  // reset() takes one initialization step. Retain it as the first source time.
  const samples = [];
  const record = () => {
    const o = fm.out;
    const row = {t:fm.time,north:fm.pos[0],east:fm.pos[1],altitude_msl:-fm.pos[2],
      roll:o.roll,pitch:o.pitch,heading_true:o.heading,ias:o.ias,tas:o.tas};
    if (!Object.values(row).every(Number.isFinite)) throw Error('Nonfinite source state');
    samples.push(row);
  };
  record();
  let next = 0, reason = 'duration-complete';
  const steps = Math.floor((request.duration_s - fm.time) * 240);
  for (let i=0;i<steps;i++) {
    while (next < request.events.length && request.events[next].time_s <= fm.time) {
      Object.assign(fm.ctl,request.events[next++].controls);
    }
    fm.step(1/240);
    if ((i+1)%12===0 || i+1===steps) record();
    if (fm.crashed || fm.out.onGround || -fm.pos[2] <= request.origin.elevation_m + 10) {
      if (samples.at(-1).t !== fm.time) record();
      reason = 'airborne-envelope-ended'; break;
    }
  }
  console.log(JSON.stringify({samples,stop_reason:reason,source_final:{time:fm.time,
    mass_kg:fm.mass,fuel_kg:fm.fuel,rpm:fm.rpm,crashed:fm.crashed}}));
}
