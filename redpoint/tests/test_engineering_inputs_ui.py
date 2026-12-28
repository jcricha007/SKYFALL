import gc
import json
import threading
import time
import tkinter as tk
from copy import deepcopy
import pytest
from redpoint.aircraft_definition import digest
from redpoint.engineering_inputs_ui import EngineeringInputsEditor, reviewed_candidate
from redpoint.scenario import default_scenario


def test_review_copy_and_guards():
    s = default_scenario(); c = deepcopy(s)
    assert reviewed_candidate(s, digest(s), c) is not c
    for key, match in [({'busy': True}, 'active'), ({'base_digest': 'stale'}, 'changed'), ({'candidate': None}, 'review')]:
        args = dict(current=s, base_digest=digest(s), candidate=c); args.update(key)
        with pytest.raises(ValueError, match=match): reviewed_candidate(**args)


def pump(root, editor):
    deadline = time.monotonic() + 10
    while editor.pending:
        assert time.monotonic() < deadline
        root.update(); time.sleep(.005)


def test_native_review_apply_busy_stale_discard(tmp_path, monkeypatch):
    gc.collect()
    root = tk.Tk(); root.withdraw()
    state = {'scenario': default_scenario(), 'busy': False}; errors = []
    path = tmp_path / 'bundle.json'
    path.write_text(json.dumps(dict(schema_version=1, kind='redpoint-engineering-inputs',
        configuration_id='test', inputs={'structures': {'source': {'status': 'calculated',
        'reference': 'synthetic study'}, 'evidence': 'No flexible dynamics mapping'}})), encoding='utf-8')
    monkeypatch.setattr('redpoint.engineering_inputs_ui.filedialog.askopenfilename', lambda **kw: str(path))
    monkeypatch.setattr('redpoint.engineering_inputs_ui.messagebox.showerror', lambda *a, **kw: errors.append(a[1]))
    try:
        e = EngineeringInputsEditor(root, lambda: state['scenario'], lambda s: state.update(scenario=s), lambda: state['busy'])
        e.load(); pump(root, e)
        assert e.candidate and 'engineering_inputs' not in state['scenario']
        assert 'flexible' in e.report.get('1.0', 'end')
        state['busy'] = True; e.apply()
        assert 'active' in errors[-1] and 'engineering_inputs' not in state['scenario']
        state['busy'] = False; state['scenario']['name'] = 'edited'; e.apply()
        assert 'changed' in errors[-1]
        e.load(); pump(root, e); e.apply()
        assert 'engineering_inputs' in state['scenario'] and e.candidate is None
        before = deepcopy(state['scenario'])
        e.load(); pump(root, e); e.discard()
        assert e.candidate is None and state['scenario'] == before
        state['busy'] = True; e.load()
        assert 'active' in errors[-1] and not e.pending
    finally: root.destroy()


def test_async_discard_and_repeated_import(monkeypatch):
    from redpoint import engineering_inputs
    gc.collect()
    root = tk.Tk(); root.withdraw()
    release = threading.Event(); entered = threading.Event(); calls = []
    def slow(s, b):
        calls.append(threading.current_thread().name); entered.set()
        assert release.wait(5)
        return s
    monkeypatch.setattr(engineering_inputs, 'load_bundle', lambda p: {})
    monkeypatch.setattr(engineering_inputs, 'compile_inputs', slow)
    monkeypatch.setattr(engineering_inputs, 'fidelity_report', lambda s: {})
    monkeypatch.setattr('redpoint.engineering_inputs_ui.filedialog.askopenfilename', lambda **kw: 'unused.json')
    try:
        e = EngineeringInputsEditor(root, default_scenario, lambda s: None)
        e.load(); assert entered.wait(2); e.load()
        marker = []; root.after(0, lambda: marker.append(True)); root.update()
        assert marker == [True] and calls == ['redpoint-input-review']
        e.discard(); release.set(); pump(root, e)
        assert e.candidate is None and not e.report.get('1.0', 'end').strip()
    finally: release.set(); root.destroy()
