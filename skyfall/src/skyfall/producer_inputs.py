"""Hash-bound reviewed producer mappings; no inferred CFD/FEA dynamics."""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
from .engineering_inputs import validate_bundle

MAX_TOTAL=64*1024*1024


def _pairs(items):
    result={}
    for key,value in items:
        if key in result: raise ValueError('Duplicate producer key')
        result[key]=value
    return result


def read(path,limit=8*1024*1024):
    with Path(path).open('rb') as stream: raw=stream.read(limit+1)
    if len(raw)>limit: raise ValueError('Producer artifact exceeds byte budget')
    return raw


def decode(raw):
    def finite_float(value):
        value=float(value)
        if not math.isfinite(value):raise ValueError('Nonfinite producer JSON')
        return value
    try: return json.loads(raw,object_pairs_hook=_pairs,parse_float=finite_float,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite producer JSON')))
    except RecursionError as exc: raise ValueError('Producer nesting too deep') from exc


def load_mapping(path):
    path=Path(path); manifest_raw=read(path); doc=decode(manifest_raw)
    keys={'schema_version','kind','producer','producer_version','design_revision','artifacts','mapping'}
    if not isinstance(doc,dict) or set(doc)!=keys or type(doc['schema_version']) is not int or doc['schema_version']!=1 or doc['kind']!='redpoint-producer-mapping':
        raise ValueError('Unsupported producer mapping')
    if doc['producer'] not in ('WHISPER','ANVIL'): raise ValueError('Unsupported producer')
    if not isinstance(doc['producer_version'],str) or not doc['producer_version'].strip(): raise ValueError('Producer version required')
    bundle=deepcopy(validate_bundle(doc['mapping']))
    if doc['design_revision']!=bundle['configuration_id']: raise ValueError('Producer/design revision mismatch')
    domain='aero' if doc['producer']=='WHISPER' else 'structures'
    if set(bundle['inputs'])!={domain}: raise ValueError('Producer may only supply its own input domain')
    artifacts=doc['artifacts']
    if not isinstance(artifacts,list) or not 1<=len(artifacts)<=128: raise ValueError('Expected 1-128 source artifacts')
    root=path.parent.resolve(); total=0; pinned=[]; seen=set()
    for entry in artifacts:
        if not isinstance(entry,dict) or set(entry)!={'path','sha256'}: raise ValueError('Invalid artifact pin')
        name=entry['path']
        if not isinstance(name,str) or not name or ':' in name or '\\' in name or PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts:
            raise ValueError('Artifact must be relative to mapping directory')
        if any(PureWindowsPath(part).is_reserved() or part.endswith((' ','.')) for part in PurePosixPath(name).parts):
            raise ValueError('Reserved or ambiguous producer artifact path')
        if name.casefold() in seen: raise ValueError('Duplicate artifact')
        seen.add(name.casefold()); source=root/name
        if not source.resolve().is_relative_to(root): raise ValueError('Artifact escapes mapping directory')
        if not source.is_file(): raise ValueError('Producer artifact must be a regular file')
        for part in [source,*source.parents]:
            if part==root: break
            if part.is_symlink() or (hasattr(part,'is_junction') and part.is_junction()): raise ValueError('Linked artifacts not supported')
        raw=read(source,min(8*1024*1024,MAX_TOTAL-total)); total+=len(raw)
        if hashlib.sha256(raw).hexdigest()!=entry['sha256']: raise ValueError('Producer artifact changed: '+name)
        pinned.append((source,entry['sha256']))
    provenance=dict(producer=doc['producer'],producer_version=doc['producer_version'],design_revision=doc['design_revision'],
        mapping_sha256=hashlib.sha256(manifest_raw).hexdigest(),artifacts=artifacts,
        authority='reviewed explicit mapping; hashes establish consistency, not authenticity or physical qualification')
    item=bundle['inputs'][domain]
    item['source']['reference']+=' | '+json.dumps(provenance,sort_keys=True,separators=(',',':'))
    validate_bundle(bundle)
    for source,pin in pinned:
        if hashlib.sha256(read(source)).hexdigest()!=pin: raise ValueError('Producer changed during review')
    if read(path)!=manifest_raw: raise ValueError('Mapping changed during review')
    return bundle


def anvil_participation_evidence(path,configuration_id):
    """Read the actual ANVIL CSV shape; modal masses never become total rigid-body inertia."""
    raw=read(path);reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    fields=reader.fieldnames or []
    if len(fields)!=len(set(fields)):raise ValueError('Duplicate ANVIL CSV columns')
    rows=list(reader)
    if not rows or len(rows)>30000: raise ValueError('Expected bounded ANVIL participation rows')
    required={'mode','frequency_hz','axis','physical_mesh_mass_kg','convention'}
    if not required.issubset(rows[0]): raise ValueError('Unsupported ANVIL participation export')
    masses=set(); modes={};seen=set();conventions=set()
    for row in rows:
        if None in row or any(row.get(key) is None or not row[key].strip() for key in required):
            raise ValueError('Incomplete ANVIL participation row')
        if not row['mode'].isascii() or not row['mode'].isdigit() or int(row['mode'])<1:raise ValueError('Invalid ANVIL mode number')
        mode=int(row['mode']);key=(mode,row['axis'])
        if key in seen:raise ValueError('Duplicate ANVIL mode/axis row')
        seen.add(key);conventions.add(row['convention'])
        mass=float(row['physical_mesh_mass_kg']); frequency=float(row['frequency_hz'])
        if not math.isfinite(mass) or mass<=0 or not math.isfinite(frequency) or frequency<0 or row['axis'] not in 'XYZ' or len(row['axis'])!=1:
            raise ValueError('Invalid participation values')
        if mode in modes and modes[mode]!=frequency:raise ValueError('Inconsistent ANVIL modal frequency')
        masses.add(mass); modes[mode]=frequency
    if len(masses)!=1: raise ValueError('Inconsistent physical mesh mass')
    if len(conventions)!=1:raise ValueError('Inconsistent ANVIL coordinate convention')
    return validate_bundle(dict(schema_version=1,kind='redpoint-engineering-inputs',configuration_id=configuration_id,
        inputs=dict(structures=dict(source=dict(status='calculated',reference='ANVIL participation CSV SHA256 '+hashlib.sha256(raw).hexdigest()),
        evidence=f'{len(modes)} modes; physical mesh mass {next(iter(masses))} kg. Convention: {next(iter(conventions))}. Evidence only: no full-aircraft CG/inertia, stiffness or flexible dynamics mapping.'))))


def whisper_report_evidence(path,configuration_id):
    """One solver operating point is evidence, never an invented coefficient grid."""
    raw=read(path); doc=decode(raw)
    if not isinstance(doc,dict) or type(doc.get('protocol')) is not int or doc['protocol']!=1 or doc.get('renderer_schema')!='whisper-static-report-v1': raise ValueError('Unsupported WHISPER export')
    report=doc.get('report',{}); context=doc.get('context',{})
    if not isinstance(report,dict) or not isinstance(context,dict):raise ValueError('WHISPER report/context must be objects')
    if report.get('integrity')!='passed' or context.get('coefficient_units')!='dimensionless': raise ValueError('WHISPER integrity/units not admitted')
    coefficients=report.get('coefficients')
    if not isinstance(coefficients,dict) or not coefficients: raise ValueError('No WHISPER coefficients')
    if any(type(v) not in (int,float) or not math.isfinite(v) for v in coefficients.values()): raise ValueError('Invalid coefficients')
    evidence=dict(coefficients=coefficients,reference=context.get('reference'),flow=context.get('flow'),
        numerical=report.get('numerical'),physical='not_assessed',mapping='evidence only; explicit bounded multi-point table required')
    return validate_bundle(dict(schema_version=1,kind='redpoint-engineering-inputs',configuration_id=configuration_id,
        inputs=dict(aero=dict(source=dict(status='calculated',reference='WHISPER report SHA256 '+hashlib.sha256(raw).hexdigest()),evidence=json.dumps(evidence,sort_keys=True,allow_nan=False)))))


def main(argv=None):
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--producer',choices=['WHISPER','ANVIL'],required=True)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--design-revision',required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args(argv)
    function=whisper_report_evidence if args.producer=='WHISPER' else anvil_participation_evidence
    bundle=validate_bundle(function(args.input,args.design_revision))
    with args.output.open('x',encoding='utf-8') as stream:json.dump(bundle,stream,indent=2,allow_nan=False)


if __name__=='__main__':main()
