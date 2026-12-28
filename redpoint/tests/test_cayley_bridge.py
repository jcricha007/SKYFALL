import copy
import json
import subprocess
import shutil
from pathlib import Path
import pytest
from redpoint.cayley_bridge import COMMIT, validate, import_recording, load, main
from redpoint.cayley_lab import CayleyLab, RESOURCES


def recording():
    return {'schema_version': 1, 'kind': 'redpoint-cayley-reference', 'source_commit': COMMIT,
            'physics_authority': 'cayley-reference-only', 'units': 'SI-radians-NED-MSL',
            'origin': {'airport':'LSGS','latitude':46.2,'longitude':7.3,'elevation_m':482,'aircraft':'c172s'},
            'samples':[dict(t=2,north=1,east=2,altitude_msl=582,roll=.1,pitch=.2,heading_true=1.3,ias=30,tas=32)]}


def test_frame_units_authority(tmp_path):
    doc = recording(); p = validate(doc)[0]
    assert (p.down, p.yaw, p.airspeed, p.aileron) == (-100,1.3,32,0)
    source=tmp_path/'flight.json'; source.write_text(json.dumps(doc))
    out=tmp_path/'import'; receipt=import_recording(source,out)
    assert not receipt['native_run'] and not receipt['engineering_evidence']
    assert not (out/'run.json').exists()
    assert load(out/'reference.json')[1] == doc
    with pytest.raises(FileExistsError): import_recording(source,out)
    assert main([str(source)]) == 0


@pytest.mark.parametrize('field,value', [('t',True),('tas',float('nan')),('north',1e9),('pitch',99),('ias',-1)])
def test_bad_sample(field,value):
    doc=recording();doc['samples'][0][field]=value
    with pytest.raises(ValueError): validate(doc)


def test_epoch_and_contract():
    doc=recording();doc['samples'] *= 2
    with pytest.raises(ValueError,match='Clock'):validate(doc)
    doc=recording();doc['physics_authority']='jsbsim'
    with pytest.raises(ValueError):validate(doc)
    doc=recording();doc['samples'][0]['aileron']=1
    with pytest.raises(ValueError):validate(doc)


def test_duplicate_key(tmp_path):
    p=tmp_path/'bad.json';p.write_text('{"kind":1,"kind":2}')
    with pytest.raises(ValueError,match='Duplicate'):load(p)


def test_js_contract(tmp_path):
    if not shutil.which('node'):pytest.skip('Node unavailable')
    script=tmp_path/'bridge.mjs';script.write_bytes((RESOURCES/'bridge.js').read_bytes())
    test=tmp_path/'test.mjs';test.write_text('''
import assert from 'node:assert/strict';
import {scenario,sample} from './bridge.mjs';
const s={schema_version:1,aircraft:'c172s',airport:'LSGS',start:'final',weather:'clear'};
assert.deepEqual(scenario(s),s);
for(const bad of [{...s,url:'https://example.com'},{...s,weather:'live'},{...s,start:'cruise'}]) assert.throws(()=>scenario(bad));
const sim={fm:{time:3,pos:[1,2,-582],out:{roll:0,pitch:.1,heading:2,ias:30,tas:32}}};
assert.equal(sample(sim).altitude_msl,582);
sim.fm.time=NaN;assert.throws(()=>sample(sim));
''')
    subprocess.run(['node',str(test)],check=True)

@pytest.mark.parametrize('key,value', [('aircraft',[]),('latitude',91),('longitude',True),('elevation_m',float('inf')),('airport','../x')])
def test_invalid_origin(key,value):
    doc=recording();doc['origin'][key]=value
    with pytest.raises(ValueError):validate(doc)


def test_size_bound_and_collision_no_overwrite(tmp_path,monkeypatch):
    import redpoint.cayley_bridge as bridge
    p=tmp_path/'large.json';p.write_text(' '*101)
    monkeypatch.setattr(bridge,'MAX_BYTES',100)
    with pytest.raises(ValueError,match='exceeds'):load(p)
    monkeypatch.setattr(bridge,'MAX_BYTES',10000)
    p.write_text(json.dumps(recording()))
    out=tmp_path/'existing';out.mkdir();sentinel=out/'reference.json';sentinel.write_text('keep')
    with pytest.raises(FileExistsError):import_recording(p,out)
    assert sentinel.read_text()=='keep'
    assert list(out.iterdir())==[sentinel]


def test_desktop_import_cancel_and_success(tmp_path,monkeypatch):
    import redpoint.cayley_ui as ui
    controller=ui.CayleyController(None)
    messages=[]
    monkeypatch.setattr(ui.messagebox,'showinfo',lambda *a,**k:messages.append(a))
    monkeypatch.setattr(ui.messagebox,'showerror',lambda *a,**k:messages.append(a))
    monkeypatch.setattr(ui.filedialog,'askopenfilename',lambda **k:'')
    monkeypatch.setattr(ui.filedialog,'asksaveasfilename',lambda **k:pytest.fail('Unexpected save dialog'))
    controller.import_recording();assert not messages
    source=tmp_path/'flight.json';source.write_text(json.dumps(recording()))
    monkeypatch.setattr(ui.filedialog,'askopenfilename',lambda **k:str(source))
    monkeypatch.setattr(ui.filedialog,'asksaveasfilename',lambda **k:'')
    controller.import_recording();assert not messages
    out=tmp_path/'review'
    monkeypatch.setattr(ui.filedialog,'asksaveasfilename',lambda **k:str(out))
    controller.import_recording();assert (out/'poses.jsonl').is_file()
    assert messages[-1][0]=='Cayley reference imported'
    controller.import_recording();assert messages[-1][0]=='Cayley reference import'


@pytest.mark.parametrize('network', ['offline', 'live-weather'])
def test_host_lifecycle_node(tmp_path, network):
    if not shutil.which('node'):pytest.skip('Node unavailable')
    (tmp_path/'package.json').write_text('{"type":"module"}')
    for name in ('host.js','bridge.js'):(tmp_path/name).write_bytes((RESOURCES/name).read_bytes())
    (tmp_path/'lifecycle.mjs').write_text('''
import assert from 'node:assert/strict';
const timers=new Map(); let next=0, downloads=0;
globalThis.setInterval=f=>{timers.set(++next,f);return next};
globalThis.clearInterval=id=>timers.delete(id);
globalThis.setTimeout=f=>{f();return 1};
URL.createObjectURL=()=> 'blob:test'; URL.revokeObjectURL=()=>{};
const elements=new Map();
function element(id){if(!elements.has(id))elements.set(id,{handlers:{},style:{},textContent:'',
  addEventListener(k,f){this.handlers[k]=f},setAttribute(){},click(){downloads++}});return elements.get(id)}
globalThis.document={getElementById:element,createElement:()=>({click(){downloads++}})};
const page=[];globalThis.window={addEventListener:(name,f)=>page.push(f)};
const network=process.argv[2];
globalThis.fetch=async()=>({ok:true,json:async()=>({network,source_commit:'pin'})});
const sim={S:{mode:'fly',placedAt:1,weather:{qnh:1016},weatherMode:'fair',
  airport:{id:'LSGS',lat:46,lon:7,elev:482},def:{id:'c172s'}},
  fm:{time:1,pos:[0,0,-500],out:{roll:0,pitch:0,heading:0,ias:30,tas:32}}};
element('simulator').contentWindow={sim};
element('simulator').contentDocument={querySelector:()=>null,querySelectorAll:()=>[]};
await import('./host.js');
for(const fn of [...timers.values()])fn(); // ready timer completes
assert.equal(timers.size,0);
if(network==='live-weather'){
  assert.equal(element('bridge-scenario').disabled,true);
  await element('bridge-scenario').handlers.change();
  assert.match(element('bridge-status').textContent,/Relaunch offline/);
}
element('bridge-record').handlers.click();assert.equal(timers.size,1);
element('bridge-record').handlers.click();assert.equal(timers.size,1); // repeated start ignored
let tick=[...timers.values()][0];tick();tick(); // duplicate clock creates no new row
assert.match(element('bridge-status').textContent,/samples: 1/);
sim.S.placedAt=2;tick();assert.equal(timers.size,0);assert.equal(downloads,1);
element('bridge-save').handlers.click();assert.equal(downloads,1); // repeated stop no download
sim.fm.time=3;element('bridge-record').handlers.click();tick=[...timers.values()][0];tick();
sim.S.weather={qnh:1000};tick();assert.equal(downloads,2);assert.equal(timers.size,0);
element('bridge-record').handlers.click();assert.equal(timers.size,1);
for(const f of page)f();assert.equal(timers.size,0);assert.equal(downloads,2); // close discards, no surprise download
''')
    subprocess.run(['node',str(tmp_path/'lifecycle.mjs'), network],check=True)
