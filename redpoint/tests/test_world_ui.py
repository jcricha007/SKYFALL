import json
import os
import threading
from pathlib import Path

from redpoint import desktop, world, world_replay, scenario_ui
from test_desktop import workbench, pump_until


def test_environment_presets_edit_save_and_process_only_token(workbench, monkeypatch, tmp_path):
    app = workbench
    form = app.configuration
    monkeypatch.delenv(world.TOKEN_ENV, raising=False)
    monkeypatch.setattr(scenario_ui.simpledialog, 'askstring', lambda *_a, **kw: 'private-ui-token' if kw['show'] == '*' else None)
    for site_id in ('china-lake', 'dix-park'):
        form.choose_site(world.sites()[site_id]['name'])
        assert app.scenario()['world']['site_id'] == site_id
        assert form.site_selector.get() == world.sites()[site_id]['name']
        assert app.scenario()['overrides']['environment']['home'] == world.sites()[site_id]['home']
    form.set_token()
    assert os.environ[world.TOKEN_ENV] == 'private-ui-token'
    assert 'private-ui-token' not in json.dumps(app.scenario())
    form.vars['ellipsoid'].set('72.5')
    assert app.scenario()['world']['origin_height_ellipsoid_m'] == 72.5
    app.show_page('scenario'); form.tabs.select(1); app.root.geometry('1120x760'); app.root.update()
    assert form.tabs.tab(form.tabs.select(), 'text') == 'Environment'
    assert app.world_replay_button['state'] != 'disabled'


def test_unreal_replay_uses_same_worker_stop_and_status_ui(workbench, monkeypatch, tmp_path):
    app = workbench
    entered = threading.Event()
    monkeypatch.setattr(desktop.filedialog, 'askopenfilename', lambda **_: str(tmp_path / 'poses.jsonl'))
    def fake_replay(path, runtime, output, *, stop_event, on_world, **kwargs):
        assert Path(path).name == 'poses.jsonl'
        on_world({'state':'streaming','progress':40})
        entered.set()
        assert stop_event.wait(5)
    monkeypatch.setattr(world_replay, 'replay_in_viewer', fake_replay)
    app.replay_unreal()
    pump_until(app, lambda: entered.is_set() and 'streaming' in app.world_status.get())
    assert app.task_active and str(app.world_replay_button['state']) == 'disabled'
    app.request_stop()
    pump_until(app, lambda: not app.task_active)
    assert str(app.world_replay_button['state']) != 'disabled'
