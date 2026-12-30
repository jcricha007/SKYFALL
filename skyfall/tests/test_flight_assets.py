from copy import deepcopy
import json

import pytest

from skyfall import flight_assets as fa, flight_case as fc, rotary
from skyfall import aircraft_project as project, valinor_bundle as bundle
from skyfall.scenario import default_scenario
from skyfall.valinor_live import Editor
from test_desktop import workbench, pump_until
from test_flight_workspace import mesh, rotor_model
from test_helix_properties import design
from skyfall.helix_revision import design_document


def test_two_cases_round_trip_and_identity(tmp_path):
    source = design()
    helix = design_document(source["project"],source["references"])
    fixed = fc.Draft(fc.FIXED,"Fixed",mesh()).with_helix(helix)
    fixed.scenario["viewer_command"] = ["never-include"]
    heli = fc.Draft(fc.ROTARY,"Rotor",mesh(),rotor=rotor_model())
    doc = project.create("Save both",default_scenario())
    for d,mode in ((fixed,fc.MISSION),(heli,rotary.RELEASE)):
        case = fc.build(d,tmp_path/d.name,mode,3,allow_estimates=True)
        before = doc["revision"]
        doc = fa.attach(doc,tmp_path,case,d)
        assert doc["revision"]==before+1
        assert fa.attach(doc,tmp_path,case,d)==doc
    path = tmp_path/"two.skyflight"
    meta = bundle.pack(doc,tmp_path,path)
    assert meta["assets"]==4 and b"never-include" not in path.read_bytes()
    other = tmp_path/"elsewhere"
    restored,check = bundle.unpack(path,other,expected=meta["sha256"])
    assert meta==check
    d,mode,duration = fa.restore(restored,other,fc.FIXED)
    assert d.helix==fixed.helix and mode==fc.MISSION and duration==3
    with pytest.raises(ValueError,match="EDF"):
        fc.build(d,tmp_path/"again",mode,duration)
    d,mode,duration = fa.restore(restored,other,fc.ROTARY)
    assert d.mesh==heli.mesh and d.rotor==heli.rotor and mode==rotary.RELEASE
    with pytest.raises(ValueError,match="design changed"):
        fa.restore(project.revise(doc,design=dict(doc["design"],sha256="a"*64)),other,fc.FIXED)
    (other/restored["assets"][0]["path"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError,match="Asset changed"):
        fa.restore(restored,other,fc.FIXED)


@pytest.mark.parametrize("bad",[{"viewer_command":[]},{"arg":"C:/local/engine"},
                               {"arg":"/opt/state"},{"extra":[{"ion_token":"never"}]}])
def test_no_machine_configuration(bad):
    with pytest.raises(ValueError):
        fa.portable(bad)


def test_reject_inconsistent_registration_and_wrong_project(tmp_path):
    d = fc.Draft(fc.ROTARY,"Rotor",mesh(),rotor=rotor_model())
    doc = project.create("Test",default_scenario())
    with pytest.raises(ValueError,match="Expected one"):
        fa.restore(doc,tmp_path,fc.ROTARY)
    case = fc.build(d,tmp_path/"case",rotary.RELEASE,1)
    doc = fa.attach(doc,tmp_path,case,d)
    raw = json.loads((tmp_path/doc["assets"][0]["path"]).read_bytes())
    for change in ({"cg_mm":[0,0,0]},{"mesh_sha256":"b"*64},{"estimated_unvalidated":False}):
        bad = deepcopy(raw)
        bad["case"].update(change)
        with pytest.raises(ValueError):
            fa.reconstruct(doc,bad,d.mesh,fc.ROTARY)
    with pytest.raises(ValueError,match="another project"):
        fa.restore(dict(doc,id="elsewhere"),tmp_path,fc.ROTARY)


def test_editor_sync_includes_review_and_restore_is_not_armed(workbench,tmp_path):
    app = workbench
    desk = app.flight_workspace(start_viewer=False)
    session = Editor(app,tmp_path,tmp_path)
    def request(action,**params):
        return session.handle(dict(id=session.request+1,action=action,**params),
                              lambda fn,*args:fn(*args))
    request("open",name="Review")
    draft = fc.Draft(fc.ROTARY,"Rotor",mesh(),rotor=rotor_model())
    desk.switch(fc.ROTARY,load_default=False)
    desk.install(draft)
    desk.built = fc.build(draft,tmp_path/"case",rotary.CLIMB,3)
    desk.pin_to_project()
    assert session.busy()
    pump_until(app,lambda:not desk.working)
    assert len(app.aircraft_project.document["assets"])==2, desk.notice.get()
    result = request("sync")
    assert result["dirty"] and result["summary"]["assets"]==2
    request("ack",sha256=result["summary"]["sha256"])
    desk.install(fc.Draft(fc.ROTARY))
    desk.restore_from_project()
    pump_until(app,lambda:not desk.working)
    assert desk.draft.rotor==draft.rotor,desk.notice.get()
    assert not desk.built and not desk.accept.get() and not desk.planner.get()
    assert not desk.viewer.thread and not app.task_active
    assert not request("sync")["dirty"]
