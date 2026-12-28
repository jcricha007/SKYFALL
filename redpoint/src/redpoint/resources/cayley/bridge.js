// REDPOINT-owned adapter. No native physics or control endpoint is exposed.
export const COMMIT = '2d52a5b76208c19d9dcd18ac1a3f954e859f6948';
export const aircraft = ['c172s','c152','pa28','dr400','c182t','sr22','j3','extra300','ask21'];
export const airports = ['LSGS','LOWI','LFLJ','LFMN','LFPB','EGLC','LPMA','KSFO','KTEX','KSEZ','PHOG','TNCM','SBRJ','NZQN','VNLK','FACT'];
export function scenario(value) {
  if (!value || Object.keys(value).sort().join() !== 'aircraft,airport,schema_version,start,weather' ||
      value.schema_version !== 1 || !aircraft.includes(value.aircraft) || !airports.includes(value.airport) ||
      !['runway','final','air'].includes(value.start) || !['fair','overcast','storm','clear'].includes(value.weather))
    throw Error('Expected version 1 scenario with a built-in aircraft, airport, start and weather preset');
  return {...value};
}
export function sample(sim) {
  const f = sim.fm, o = f.out;
  const row = {t:f.time, north:f.pos[0], east:f.pos[1], altitude_msl:-f.pos[2],
    roll:o.roll, pitch:o.pitch, heading_true:o.heading, ias:o.ias, tas:o.tas};
  if (!Object.values(row).every(Number.isFinite)) throw Error('Nonfinite simulation telemetry');
  return row;
}
export function origin(sim) {
  const a = sim.S.airport;
  return {airport:a.id, latitude:a.lat, longitude:a.lon, elevation_m:a.elev, aircraft:sim.S.def.id};
}
export function download(document, name, value) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value)], {type:'application/json'}));
  const link = document.createElement('a'); link.href=url; link.download=name; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
