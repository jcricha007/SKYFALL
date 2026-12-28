// Owned lockstep adapter; pinned Cayley source remains unchanged.
import {pathToFileURL} from 'node:url';
import readline from 'node:readline';
const root=process.argv[2];
const {FlightModel,stillAir}=await import(pathToFileURL(`${root}/js/fdm.js`));
const {AIRCRAFT}=await import(pathToFileURL(`${root}/js/aircraft/index.js`));
let fm,request,epoch,scheduled,stepHz=240,seq=-1,event=0;
const lines=readline.createInterface({input:process.stdin,crlfDelay:Infinity});
for await (const line of lines) {
  try {
    if (line.length>65536) throw Error('Command too large');
    const cmd=JSON.parse(line);
    if (cmd.protocol!==1 || typeof cmd.epoch!=='string' || cmd.seq!==seq+1) throw Error('Protocol/sequence error');
    if (fm && cmd.epoch!==epoch) throw Error('Wrong epoch');
    seq=cmd.seq;
    if(cmd.action==='start' && !fm) {
      request=cmd.request; epoch=cmd.epoch;
      stepHz=cmd.step_hz ?? 240;
      if(![120,240,480].includes(stepHz)) throw Error('Unsupported integration rate');
      const d=AIRCRAFT[request.aircraft]; if(!d) throw Error('Unknown aircraft');
      fm=new FlightModel(d,{...stillAir,ground:()=>request.origin.elevation_m});
      fm.reset({alt:request.altitude_msl,speed:request.speed_mps,heading:request.heading_true,
        pitch:request.pitch,running:!!d.engine,throttle:request.controls.throttle});
      Object.assign(fm.ctl,request.controls);
      scheduled={...request.controls};
    } else if(cmd.action==='step' && fm) {
      if(!Number.isInteger(cmd.steps)||cmd.steps<1||cmd.steps>stepHz/20) throw Error('Invalid step budget');
      for(let i=0;i<cmd.steps;i++) {
        while(event<request.events.length && request.events[event].time_s<=fm.time)
          Object.assign(scheduled,request.events[event++].controls);
        Object.assign(fm.ctl,scheduled);
        if(cmd.controls) Object.assign(fm.ctl,cmd.controls);
        fm.step(1/stepHz);
        if(fm.crashed||fm.out.onGround||-fm.pos[2]<=request.origin.elevation_m+10) break;
      }
    } else throw Error('Invalid lifecycle command');
    const o=fm.out;
    const sample={t:fm.time,north:fm.pos[0],east:fm.pos[1],altitude_msl:-fm.pos[2],
      roll:o.roll,pitch:o.pitch,heading_true:o.heading,ias:o.ias,tas:o.tas};
    if(!Object.values(sample).every(Number.isFinite)) throw Error('Nonfinite state');
    const ended=!!(fm.crashed||fm.out.onGround||-fm.pos[2]<=request.origin.elevation_m+10);
    const reply={protocol:1,epoch,seq,sample,controls:{...fm.ctl},ended,
      final:{time:fm.time,mass_kg:fm.mass,fuel_kg:fm.fuel,rpm:fm.rpm,crashed:!!fm.crashed}};
    const data=JSON.stringify(reply)+'\n';
    if(!process.stdout.write(data)) await new Promise(resolve=>process.stdout.once('drain',resolve));
  } catch(e) {process.stderr.write(String(e)+'\n');process.exitCode=1;break;}
}
