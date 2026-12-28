from hashlib import sha256
import json
from pathlib import Path
import sys
from threading import Event, Thread
from types import SimpleNamespace
import pytest

from skyfall.workspace import ProjectWorkspace
from skyfall.redpoint_preparation import RedpointScenarioPreparation, _encoded


@pytest.fixture
def prepared(tmp_path,monkeypatch):
    source=tmp_path/'scenario.json';source.write_bytes(b'{"schema_version":1}')
    w=ProjectWorkspace();w.new('host',tmp_path/'host.json');w.add_native('scenario','REDPOINT',source);w.save()
    session=RedpointScenarioPreparation(w,'scenario')
    def execute(source,destination,*,operation,expected_source_sha256,cancel,pre_launch_guard,on_progress):
        pre_launch_guard();root=Path(destination);(root/'outputs/run').mkdir(parents=True)
        run=b'{"schema_version":1,"state":"prepared"}'
        (root/'outputs/run/run.json').write_bytes(run)
        (root/'outputs/run/model.json').write_bytes(b'{}')
        report=dict(protocol=1,operation=operation,state='completed',cleanup_confirmed=True,
            source_sha256=expected_source_sha256,prepared_run_sha256=sha256(run).hexdigest(),
            report={'output_sha256':{'run/run.json':sha256(run).hexdigest(),'run/model.json':sha256(b'{}').hexdigest()}})
        raw=_encoded(report);(root/'completion.json').write_bytes(raw)
        report['receipt_sha256']=sha256(raw).hexdigest();return report
    def verify(root,*,expected_source_sha256,operation,expected_receipt_sha256,checkpoint=lambda:None):
        checkpoint();raw=(root/'completion.json').read_bytes();assert sha256(raw).hexdigest()==expected_receipt_sha256
        report=json.loads(raw)
        for name,digest in report['report']['output_sha256'].items():
            if sha256((root/'outputs'/name).read_bytes()).hexdigest()!=digest:raise ValueError('Output differs')
        return dict(report,receipt_sha256=expected_receipt_sha256)
    native=SimpleNamespace(OWNED_SCENARIO_PROTOCOL=1,execute_scenario=execute,
        verify_scenario_result=verify,require_owned_scenario=lambda:None)
    monkeypatch.setitem(sys.modules,'redpoint',SimpleNamespace(owned_scenario=native))
    return session,w,source,native


def test_completed_explicit_registration_persists_lineage(prepared):
    session,w,source,native=prepared;before=source.read_bytes();host=w.path.read_bytes()
    result=session.execute(Event())
    assert w.path.read_bytes()==host and source.read_bytes()==before
    assert result['state']=='completed'
    session.validate_delivery();proof=session.verify_registration(Event());assert session.register_and_save(proof)=='registered'
    assert len(w.manifest.native_files)==2 and len(w.manifest.artifacts)==1
    artifact=w.manifest.artifacts[0]
    assert artifact.quality=='unvalidated' and artifact.inputs[0].id=='scenario'
    assert not w.dirty and source.read_bytes()==before
    with pytest.raises(ValueError):session.register_and_save(None)


@pytest.mark.parametrize('change',['cancel','host','source','dirty','revoke','scope'])
def test_stale_or_cancelled_does_not_stage(prepared,change):
    session,w,source,native=prepared;cancel=Event()
    if change=='cancel':cancel.set()
    elif change=='host':w.path.write_bytes(b'{}')
    elif change=='source':source.write_bytes(b'{}')
    elif change=='dirty':w.add_native('another','REDPOINT',source)
    elif change=='revoke':session.revoke()
    else:w.new('other',w.path.with_name('other.json'))
    with pytest.raises((ValueError,InterruptedError)):session.execute(cancel)
    assert not session.directory.exists()


def test_cancel_after_cleanup_retains_pin_not_authority(prepared):
    session,w,source,native=prepared;cancel=Event();run=native.execute_scenario
    def stopped(*args,**kwargs):
        result=run(*args,**kwargs);cancel.set();return result
    native.execute_scenario=stopped
    with pytest.raises(InterruptedError):session.execute(cancel)
    assert (session.directory/'returned-receipt.json').is_file()
    assert session.report is None
    with pytest.raises(ValueError):session.register_and_save(None)


@pytest.mark.parametrize('field,value',[('protocol',True),('cleanup_confirmed',False),('source_sha256','0'*64),('operation','other'),('receipt_sha256','bad')])
def test_unbound_completion_never_registers(prepared,field,value):
    session,w,source,native=prepared;execute=native.execute_scenario
    def changed(*a,**kw):return dict(execute(*a,**kw),**{field:value})
    native.execute_scenario=changed
    with pytest.raises(ValueError):session.execute(Event())
    assert session.report is None and len(w.manifest.artifacts)==0


@pytest.mark.parametrize('target',['intent.json','capsule/outputs/run/run.json','capsule/completion.json'])
def test_output_edit_refuses_registration(prepared,target):
    session,w,source,native=prepared;session.execute(Event());proof=session.verify_registration(Event());before=w.path.read_bytes()
    (session.directory/target).write_bytes(b'{}')
    with pytest.raises(ValueError):session.register_and_save(proof)
    assert w.path.read_bytes()==before and len(w.manifest.native_files)==1


def test_missing_owner_capability_no_staging(prepared):
    session,w,source,native=prepared
    def unavailable():raise RuntimeError('capability unavailable')
    native.require_owned_scenario=unavailable
    with pytest.raises(RuntimeError):session.execute(Event())
    assert not session.directory.exists()


def test_single_use_and_owner_thread(prepared):
    session,w,source,native=prepared;session.execute(Event());proof=session.verify_registration(Event());errors=[]
    def register():
        try:session.register_and_save(proof)
        except Exception as exc:errors.append(exc)
    thread=Thread(target=register);thread.start();thread.join()
    assert len(errors)==1 and isinstance(errors[0],ValueError)
    with pytest.raises(ValueError):session.execute(Event())
    assert len(w.manifest.native_files)==1


def test_constructor_requires_scenario_not_run(prepared):
    session,w,source,native=prepared
    run=source.with_name('run.json');run.write_bytes(b'{}');w.add_native('run','REDPOINT',run);w.save()
    with pytest.raises(ValueError):RedpointScenarioPreparation(w,'run')


def test_failed_completion_is_evidence_not_registration(prepared):
    session,w,source,native=prepared;execute=native.execute_scenario
    def failed(*a,**kw):
        r=execute(*a,**kw);r.pop('receipt_sha256');r['state']='failed';raw=_encoded(r)
        (session.capsule/'completion.json').write_bytes(raw)
        return dict(r,receipt_sha256=sha256(raw).hexdigest())
    native.execute_scenario=failed
    assert session.execute(Event())['state']=='failed'
    with pytest.raises(ValueError):session.register_and_save(None)


def test_import_starts_no_native_dependency():
    import subprocess,os
    result=subprocess.run([sys.executable,'-c',"import sys;import skyfall.redpoint_prepare_ui;assert 'redpoint' not in sys.modules;assert 'oxcart_owned_process' not in sys.modules;assert 'jsbsim' not in sys.modules"],env=os.environ.copy(),capture_output=True,text=True)
    assert result.returncode==0,result.stderr


@pytest.mark.parametrize('when',['before_verification','after_verification'])
@pytest.mark.parametrize('kind',['model_edit','new_file','new_directory'])
def test_companion_drift_refuses_registration(prepared,when,kind):
    session,w,source,native=prepared;session.execute(Event());before=w.path.read_bytes()
    proof=session.verify_registration(Event()) if when=='after_verification' else None
    if kind=='model_edit':(session.capsule/'outputs/run/model.json').write_bytes(b'{"edited":true}')
    elif kind=='new_file':(session.capsule/'outputs/new.txt').write_bytes(b'new')
    else:(session.capsule/'outputs/new-directory').mkdir()
    if when=='before_verification' and kind=='new_directory':
        # Empty directories are not receipt files; capture and bind their identity.
        proof=session.verify_registration(Event())
        (session.capsule/'outputs/new-directory'/'later.txt').write_bytes(b'new')
        with pytest.raises(ValueError):session.register_and_save(proof)
    elif when=='before_verification':
        with pytest.raises(ValueError):session.verify_registration(Event())
    else:
        with pytest.raises(ValueError):session.register_and_save(proof)
    assert w.path.read_bytes()==before and len(w.manifest.artifacts)==0


def test_proof_cancel_and_save_failure_are_not_reusable(prepared,monkeypatch):
    session,w,source,native=prepared;session.execute(Event());proof=session.verify_registration(Event())
    cancel=Event();cancel.set()
    with pytest.raises(InterruptedError):session.verify_registration(cancel)
    with pytest.raises(ValueError):session.register_and_save(proof)
    proof=session.verify_registration(Event());before=w.manifest
    def failed():raise OSError('save failed before writing')
    monkeypatch.setattr(w,'save',failed)
    with pytest.raises(OSError):session.register_and_save(proof)
    assert w.manifest is before
    with pytest.raises(ValueError):session.register_and_save(proof)


def test_cancelled_delivered_proof_cannot_be_saved(prepared):
    session,w,source,native=prepared;session.execute(Event());cancel=Event()
    proof=session.verify_registration(cancel);cancel.set()
    with pytest.raises(ValueError):session.register_and_save(proof)
    assert len(w.manifest.artifacts)==0
