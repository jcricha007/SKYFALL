from copy import deepcopy
import hashlib
import json
import pytest
from redpoint import aircraft_project as p
from redpoint.scenario import default_scenario


def test_roundtrip_and_concurrent_edit(tmp_path):
    d=p.create('test',default_scenario()); path=tmp_path/'aircraft.redpoint.json'
    h=p.save(path,d); assert p.load(path)==d
    with pytest.raises(FileExistsError): p.save(path,d)
    d2=p.revise(d,scenario=default_scenario()); p.save(path,d2,expected_sha256=h)
    with pytest.raises(ValueError,match='changed'): p.save(path,d,expected_sha256=h)
    assert p.load(path)==d2


def test_saved_byte_limit_preserves_last_readable_project(tmp_path, monkeypatch):
    document = p.create('test', default_scenario())
    path = tmp_path / 'aircraft.redpoint.json'
    revision = p.save(path, document)
    original = path.read_bytes()
    monkeypatch.setattr(p, 'MAX_BYTES', len(original))
    updated = dict(document, name='longer aircraft name')
    assert len(json.dumps(updated).encode()) <= p.MAX_BYTES
    with pytest.raises(ValueError, match='exceeds'):
        p.save(path, updated, expected_sha256=revision)
    assert path.read_bytes() == original
    assert p.load(path) == document


def test_competing_save_cannot_overwrite_a_revision(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    path = tmp_path / 'aircraft.redpoint.json'
    document = p.create('initial', default_scenario())
    revision = p.save(path, document)
    replacing, release = Event(), Event()
    replace = p.os.replace

    def pause_before_replace(source, target):
        replacing.set()
        assert release.wait(10)
        replace(source, target)

    monkeypatch.setattr(p.os, 'replace', pause_before_replace)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(p.save, path, dict(document, name='first'), expected_sha256=revision)
        try:
            assert replacing.wait(10)
            with pytest.raises(OSError, match='write lock'):
                p.save_portable(path, dict(document, name='second'), tmp_path, expected_sha256=revision)
        finally:
            release.set()
        first.result()

    with pytest.raises(ValueError, match='changed'):
        p.save(path, document, expected_sha256=revision)
    assert p.load(path)['name'] == 'first'


def test_binding_invalidates_and_preserves_history():
    d=p.create('test',default_scenario()); d=p.compile_project(d)
    assert p.readiness(d)['compiled_current']
    new=p.revise(d,design=dict(id='new',revision='2',sha256='a'*64))
    assert not p.readiness(new)['compiled_current']
    assert new['history'][0]['design']==d['design']
    assert d['revision']==1


def test_assets_and_strict_json(tmp_path):
    d=p.create('test',default_scenario()); asset=tmp_path/'mesh.stl'; asset.write_bytes(b'mesh')
    d['assets']=[dict(path='mesh.stl',role='visual',sha256=hashlib.sha256(b'mesh').hexdigest())]
    p.save(tmp_path/'p.json',d); asset.write_bytes(b'changed')
    with pytest.raises(ValueError,match='Asset changed'): p.load(tmp_path/'p.json')
    d['assets'][0]['path']='../escape'
    with pytest.raises(ValueError): p.validate(d)
    bad=tmp_path/'bad.json'; bad.write_text('{"a":1,"a":2}')
    with pytest.raises(ValueError,match='Duplicate'): p.read_json(bad)


def test_failed_save_keeps_file(tmp_path,monkeypatch):
    d=p.create('test',default_scenario()); path=tmp_path/'p.json'; h=p.save(path,d); raw=path.read_bytes()
    def fail(*args): raise OSError('injected replace error')
    monkeypatch.setattr(p.os,'replace',fail)
    with pytest.raises(OSError): p.save(path,p.revise(d),expected_sha256=h)
    assert path.read_bytes()==raw
    assert not list(tmp_path.glob('.redpoint-*'))


@pytest.mark.parametrize('name',['CON','folder/NUL.txt','mesh.stl.','mesh.stl '])
def test_reserved_asset_paths_refused_before_read(name):
    d=p.create('test',default_scenario());d['assets']=[dict(path=name,role='visual',sha256='a'*64)]
    with pytest.raises(ValueError,match='Reserved'):p.validate(d)


def test_attached_assets_survive_portable_save_and_original_deletion(tmp_path):
    root=tmp_path/'original';root.mkdir();copy=tmp_path/'copy';copy.mkdir()
    source=tmp_path/'design.stl';source.write_bytes(b'design-bytes')
    original=p.create('portable',default_scenario())
    attached=p.attach_asset(original,source,root,role='visual')
    assert original['assets']==[] and attached['revision']==2
    p.save(root/'project.json',attached)
    p.save_portable(copy/'project.json',attached,root)
    source.unlink();(root/attached['assets'][0]['path']).unlink()
    assert p.load(copy/'project.json')==attached
    assert (copy/attached['assets'][0]['path']).read_bytes()==b'design-bytes'


def test_portable_copy_rolls_back_only_created_assets(tmp_path):
    root=tmp_path/'source';root.mkdir();dest=tmp_path/'dest';dest.mkdir()
    source=tmp_path/'mesh.stl';source.write_bytes(b'mesh')
    d=p.attach_asset(p.create('test',default_scenario()),source,root)
    existing=dest/'p.json';existing.write_bytes(b'existing project')
    with pytest.raises(FileExistsError):p.save_portable(existing,d,root)
    assert existing.read_bytes()==b'existing project'
    assert not (dest/d['assets'][0]['path']).exists()
    asset=dest/d['assets'][0]['path'];asset.parent.mkdir(parents=True,exist_ok=True);asset.write_bytes(b'other data')
    with pytest.raises(ValueError,match='different content'):p.save_portable(dest/'new.json',d,root)
    assert asset.read_bytes()==b'other data' and not (dest/'new.json').exists()


def test_changed_asset_blocks_project_launch_binding(tmp_path):
    source=tmp_path/'source.stl';source.write_bytes(b'mesh')
    d=p.attach_asset(p.create('test',default_scenario()),source,tmp_path)
    target=tmp_path/d['assets'][0]['path'];target.write_bytes(b'tampered')
    with pytest.raises(ValueError,match='Asset changed'):p.save(tmp_path/'p.json',d)
