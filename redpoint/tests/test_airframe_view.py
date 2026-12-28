from types import SimpleNamespace

from test_desktop import workbench, pump_until
from test_airframe_link import pair
from redpoint.airframe_link import load_pair


def test_view_controls_and_invalidation(workbench, tmp_path):
    app = workbench
    app.show_page('airframe')
    link, viewer = app.airframe_link, app.airframe
    link.receive(dict(project={}, domains=dict(geometry='a'), references={'span_m': 2}, revision='1234', snapshot='a'*64))
    link.results.put((link.generation, load_pair(pair(tmp_path), {}), ''))
    pump_until(app, lambda: hasattr(viewer, 'image'))
    assert '2 m' in viewer.details.get()
    viewer.view('Top')
    viewer.magnify(2)
    assert viewer.pitch == 90 and viewer.zoom == 2
    viewer.start(SimpleNamespace(x=3, y=6))
    viewer.drag(SimpleNamespace(x=25, y=1))
    viewer.end(None)
    assert viewer.yaw != 0
    link.receive(dict(project={}, domains=dict(geometry='b'), references={}, revision='456', snapshot='b'*64))
    pump_until(app, lambda: not viewer.running)
    assert all(viewer.canvas.type(item) != 'image' for item in viewer.canvas.find_all())
    viewer.inputs()
    assert app.configuration.tabs.select() == str(app.configuration.engineering_inputs)
