"""Freeze explicit native visual assets and refuse changed bytes on replay."""
import hashlib
import json
import math
import struct
from pathlib import Path


def resolved_cg_flags(model):
    """Native structural coordinates are metres. The STL viewer consumes mm."""
    cg = (model["_derived"]["cg_x_m"], model["mass"]["cg_y_m"], model["mass"]["cg_z_m"])
    return [f"-RedpointCg{axis}={value * 1000:.12g}" for axis, value in zip("XYZ", cg)]


def sha256(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''): h.update(block)
    return h.hexdigest()


def capture(command):
    names={'-oxcartstl','-oxcartscale','-redpointcgx','-redpointcgy','-redpointcgz'}
    selectors={}
    for arg in command[2:]:
        key,sep,value=arg.partition('='); key=key.lower()
        if key in names:
            if key in selectors or not sep: raise ValueError('Ambiguous visual selector')
            selectors[key]=value
    if '-oxcartstl' not in selectors: return None  # legacy default mesh remains explicitly unpinned
    asset=Path(selectors['-oxcartstl'])
    if not asset.is_absolute() or not asset.is_file(): raise ValueError('Visual mesh requires an existing absolute path')
    scale=float(selectors.get('-oxcartscale',1))
    cg=[float(selectors['-redpointcg'+axis]) if '-redpointcg'+axis in selectors else None for axis in 'xyz']
    vulcan=sum(a.lower()=='-redpointvulcanvisual' for a in command[2:])
    if vulcan>1: raise ValueError('Ambiguous Vulcan visual flag')
    if vulcan: cg=[900.,0.,0.]
    if not math.isfinite(scale) or scale<=0 or not all(x is None or math.isfinite(x) for x in cg): raise ValueError('Invalid visual registration')
    return dict(schema_version=1,kind='redpoint-visual-identity',asset=str(asset),sha256=sha256(asset),
        scale=scale,cg_stl_mm=cg,vulcan_visual=bool(vulcan),registration='native-STL-structural-mm; null CG follows resolved model/viewer default',
        controls='native-actual-or-unavailable',physical_qualification='not_assessed')


def verify(identity,command):
    if identity is None: return
    if capture(command)!=identity: raise ValueError('Visual identity changed; restore recorded mesh and registration')


def freeze(run,command):
    identity=capture(command)
    if identity is not None:
        with (Path(run)/'visual-identity.json').open('x',encoding='utf-8') as stream:
            json.dump(identity,stream,indent=2,allow_nan=False)
    return identity


def load_identity(path):
    """Read a small registration document without importing the desktop UI."""
    with Path(path).open('rb') as stream: raw=stream.read(65537)
    if len(raw)>65536: raise ValueError('Visual registration exceeds 64 KiB')
    def pairs(items):
        result={}
        for key,value in items:
            if key in result: raise ValueError('Duplicate visual registration key')
            result[key]=value
        return result
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('Nonfinite visual registration')))


def register(aircraft,mesh,cg_mm,scale=1):
    """Explicit reference registration shared by desktop and CLI; no inferred CG."""
    from .cayley_bridge import AIRCRAFT
    if aircraft not in AIRCRAFT:raise ValueError('Unknown reference aircraft')
    if (not isinstance(cg_mm,(list,tuple)) or len(cg_mm)!=3 or
            any(type(x) not in (int,float) or not math.isfinite(x) for x in cg_mm) or
            type(scale) not in (int,float) or not math.isfinite(scale) or scale<=0):
        raise ValueError('Enter three finite CG coordinates and a positive scale')
    mesh=Path(mesh).resolve()
    if not mesh.is_file() or not 0<mesh.stat().st_size<=256*1024*1024:raise ValueError('Choose a nonempty STL of at most 256 MiB')
    # The native loader consumes binary STL only. Reject unsupported geometry
    # before saving a registration that would render no aircraft.
    with mesh.open('rb') as stream:
        header=stream.read(84)
        if len(header)!=84:raise ValueError('Choose a valid binary STL mesh')
        count=struct.unpack_from('<I',header,80)[0]
        if not count or mesh.stat().st_size!=84+50*count:raise ValueError('Choose a valid binary STL mesh')
        remaining=count
        while remaining:
            triangles=min(remaining,4096);raw=stream.read(50*triangles)
            if len(raw)!=50*triangles:raise ValueError('STL changed during registration')
            if any(not all(math.isfinite(v) for v in row[:12]) for row in struct.iter_unpack('<12fH',raw)):
                raise ValueError('STL contains nonfinite coordinates')
            remaining-=triangles
    command=['unused','unused','-OxcartStl='+str(mesh),'-OxcartScale='+str(scale)]
    command+=['-RedpointCg'+axis+'='+str(value) for axis,value in zip('XYZ',cg_mm)]
    return dict(aircraft=aircraft,visual=capture(command))


def main(argv=None):
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--aircraft',required=True);p.add_argument('--mesh',type=Path,required=True)
    p.add_argument('--cg-mm',type=float,nargs=3,required=True);p.add_argument('--scale',type=float,default=1)
    p.add_argument('--output',type=Path,required=True);a=p.parse_args(argv)
    document=register(a.aircraft,a.mesh,a.cg_mm,a.scale)
    with a.output.open('x',encoding='utf-8') as stream:json.dump(document,stream,indent=2,allow_nan=False)


if __name__=='__main__':main()
