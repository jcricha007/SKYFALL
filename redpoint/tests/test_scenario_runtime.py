"""Inventory tests use no native imports and never construct a process owner."""
from pathlib import Path
import json
import sys
from types import ModuleType
import pytest
from redpoint.scenario_admission import admit_scenario,encoded
from redpoint.scenario_capsule import stage
from redpoint import scenario_runtime as runtime


@pytest.fixture
def layout(tmp_path,monkeypatch):
    base=tmp_path/'python';base.mkdir();site=base/'site';site.mkdir();native=tmp_path/'redpoint';native.mkdir()
    exe=base/'python.exe';exe.write_bytes(b'reviewed-python');platform=base/'platform.py';platform.write_bytes(b'platform-code')
    (native/'__init__.py').write_text('__version__="0.1.0"')
    for dist,version in runtime.VERSIONS.items():
        info=site/(dist+'-'+version+'.dist-info');info.mkdir();(info/'METADATA').write_text('Name: '+dist+'\nVersion: '+version+'\n')
    for name in ('numpy','numpy.libs','yaml','jsbsim'):
        (site/name).mkdir();(site/name/'__init__.py').write_text('# captured only')
    value=dict(executable=exe,prefix=base,base=base,site=site,redpoint=native)
    monkeypatch.setattr(runtime,'_layout',lambda:value)
    monkeypatch.setattr(runtime,'_platform_files',lambda layout:[platform])
    package=ModuleType('oxcart_owned_process');package.require_mesh_compatible=lambda:None
    process=ModuleType('oxcart_owned_process.mesh_process')
    class Pin:
        def __init__(self,**kw):self.__dict__.update(kw)
    class Plan:
        def __init__(self,*args,**kw):self.args=args;self.kw=kw
    process.MeshRuntimeFile=Pin;process.MeshLaunchPlan=Plan;package.mesh_process=process
    monkeypatch.setitem(sys.modules,'oxcart_owned_process',package)
    monkeypatch.setitem(sys.modules,'oxcart_owned_process.mesh_process',process)
    return value


def capsule(tmp_path):
    root=tmp_path/'capsule';stage(admit_scenario(encoded(dict(schema_version=1,name='example',overrides={}))),root);return root


def test_capture_inventory_and_verify_without_import(tmp_path,layout):
    root=capsule(tmp_path);before=set(sys.modules)
    plan=runtime.prepare_scenario_runtime(root)
    assert runtime.verify_scenario_runtime(root)
    receipt=json.loads((root/'runtime.json').read_bytes())
    assert len(plan.args[5])==len(receipt['files'])+4
    assert not ({'numpy','yaml','jsbsim'} & (set(sys.modules)-before))
    assert '__REDPOINT_SCENARIO_GATE_SHA256__' not in (root/'bootstrap.py').read_text()


@pytest.mark.parametrize('change',['added','changed','missing','input','platform','gate'])
def test_replay_runtime_changes_refused(tmp_path,layout,change):
    root=capsule(tmp_path);runtime.prepare_scenario_runtime(root)
    payload=root/'_payload/Lib/site-packages/numpy/__init__.py'
    if change=='added':(payload.parent/'extra.py').write_text('bad')
    elif change=='changed':payload.write_text('bad')
    elif change=='missing':payload.unlink()
    elif change=='input':(root/'inputs/scenario.json').write_bytes(b'{}')
    elif change=='platform':(layout['base']/'platform.py').write_text('bad')
    else:(root/'gate.json').write_text('{}')
    with pytest.raises((ValueError,KeyError,FileNotFoundError)):runtime.verify_scenario_runtime(root)


def test_wrong_distribution_refused(tmp_path,layout):
    (layout['site']/'numpy-2.3.5.dist-info/METADATA').write_text('Name: numpy\nVersion: 9.0\n')
    with pytest.raises(ValueError):runtime.prepare_scenario_runtime(capsule(tmp_path))


def test_capture_cancel_preserves_no_launch(tmp_path,layout):
    root=capsule(tmp_path)
    def cancel():raise InterruptedError()
    with pytest.raises(InterruptedError):runtime.prepare_scenario_runtime(root,checkpoint=cancel)
    assert not (root/'bootstrap.py').exists()


def test_runtime_no_reuse(tmp_path,layout):
    root=capsule(tmp_path);runtime.prepare_scenario_runtime(root)
    with pytest.raises(ValueError):runtime.prepare_scenario_runtime(root)


def test_platform_gate_fails_on_cloud_without_importing_native():
    if sys.platform=='win32':pytest.skip('Cloud platform gate test')
    with pytest.raises(ValueError):runtime._layout()


def test_numpy_test_suites_excluded_from_private_payload_only(tmp_path,layout):
    numpy=layout['site']/'numpy'
    for name in ('tests/test_unused.py','core/tests/data.bin','testing/__init__.py','core/runtime.py'):
        path=numpy/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text('# fixture')
    root=capsule(tmp_path);runtime.prepare_scenario_runtime(root)
    copied=root/'_payload/Lib/site-packages/numpy'
    assert not (copied/'tests').exists()
    assert not (copied/'core/tests').exists()
    assert (copied/'testing/__init__.py').is_file()
    assert (copied/'core/runtime.py').is_file()
    assert (numpy/'tests/test_unused.py').is_file()
    assert runtime.verify_scenario_runtime(root)
    (copied/'tests').mkdir();(copied/'tests/injected.py').write_text('# unexpected')
    with pytest.raises(ValueError,match='inventory changed'):runtime.verify_scenario_runtime(root)


def test_platform_inventory_does_not_exclude_test_suites(tmp_path):
    root=tmp_path/'stdlib';(root/'tests').mkdir(parents=True)
    p=root/'tests/test_stdlib.py';p.write_text('# platform fixture')
    assert p in runtime._tree(root)


def test_runtime_file_cap_remains_enforced(tmp_path,layout,monkeypatch):
    monkeypatch.setattr(runtime,'MAX_FILES',4)
    with pytest.raises(ValueError,match='inventory limit'):
        runtime.prepare_scenario_runtime(capsule(tmp_path))
