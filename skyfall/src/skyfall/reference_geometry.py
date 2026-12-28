"""Export the pinned reference visual builder without inferring flight dynamics."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import threading
import time
from .cayley_lab import SOURCE,RESOURCES,COMMIT,verify_snapshot
from .cayley_bridge import AIRCRAFT
from .visual_identity import register,sha256


def export(aircraft,output,*,stop_event=None):
    if aircraft not in AIRCRAFT:raise ValueError('Unknown reference aircraft')
    stop=stop_event or threading.Event()
    if stop.is_set():raise InterruptedError('Geometry export cancelled')
    verify_snapshot()
    executable=shutil.which('node')
    if executable is None:raise FileNotFoundError('Install Node.js to generate reference geometry')
    output=Path(output).resolve();output.mkdir(parents=True,exist_ok=False)
    receipt=dict(schema_version=1,kind='redpoint-reference-geometry-export',state='starting',aircraft=aircraft,
        source_commit=COMMIT,adapter_sha256=sha256(RESOURCES/'geometry.mjs'),node_sha256=sha256(executable),
        physical_qualification='not_assessed')
    process=None
    try:
        with (output/'export.log').open('w',encoding='utf-8') as log:
            if stop.is_set():raise InterruptedError('Geometry export cancelled')
            process=subprocess.Popen([executable,str(RESOURCES/'geometry.mjs'),str(SOURCE),aircraft,str(output)],
                stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+30
            while process.poll() is None:
                if stop.wait(.05):raise InterruptedError('Geometry export cancelled')
                if time.monotonic()>deadline:raise TimeoutError('Reference geometry export exceeded 30 seconds')
            if process.returncode:raise RuntimeError('Reference geometry export failed; see export.log')
        if stop.is_set():raise InterruptedError('Geometry export cancelled')
        verify_snapshot()
        if sha256(RESOURCES/'geometry.mjs')!=receipt['adapter_sha256'] or sha256(executable)!=receipt['node_sha256']:
            raise ValueError('Geometry exporter changed while running')
        geometry=json.loads((output/'geometry.json').read_text(encoding='utf-8'))
        if geometry.get('aircraft')!=aircraft or geometry.get('cg_stl_mm')!=[0,0,0]:raise ValueError('Unexpected geometry identity')
        identity=register(aircraft,output/'aircraft.stl',[0,0,0])
        with (output/'visual-identity.json').open('x',encoding='utf-8') as stream:json.dump(identity,stream,indent=2,allow_nan=False)
        receipt.update(state='completed',artifacts={name:sha256(output/name) for name in ('aircraft.stl','geometry.json','visual-identity.json')})
        return identity
    except BaseException as exc:
        receipt.update(state='cancelled' if isinstance(exc,InterruptedError) else 'failed',error=str(exc));raise
    finally:
        try:
            if process is not None and process.poll() is None:
                process.kill();process.wait(timeout=5)
        except Exception as exc:
            receipt.update(state='failed',cleanup_error=str(exc))
            raise RuntimeError('Geometry export child cleanup could not be confirmed') from exc
        finally:
            (output/'export.json').write_text(json.dumps(receipt,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('aircraft',choices=AIRCRAFT);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv);export(args.aircraft,args.output);return 0


if __name__=='__main__':raise SystemExit(main())
