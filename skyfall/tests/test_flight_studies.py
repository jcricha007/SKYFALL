import csv
from copy import deepcopy
import json
import threading

import pytest

from skyfall import flight_case as fc, rotary, studies as st
from test_flight_workspace import mesh, rotor_model


def test_draws_are_seeded_and_bounded():
    assert st.plan(fc.FIXED,8)==st.plan(fc.FIXED,8)
    assert st.plan(fc.FIXED,9)!=st.plan(fc.FIXED,8)
    assert all(.95<=r["mass_factor"]<=1.05 for r in st.plan(fc.ROTARY,1,100))
    for n in (-1, True, 101):
        with pytest.raises(ValueError):
            st.plan(fc.FIXED,1,n)


def test_unassisted_limits_and_cancellation(tmp_path):
    d = fc.Draft(fc.ROTARY,mesh=mesh(),rotor=rotor_model())
    c = fc.build(d,tmp_path/"case",rotary.CLIMB,2)
    before = deepcopy(c.verify())
    r = st.run(c,tmp_path/"first",samples=0)
    assert c.verify()==before
    assert r["state"]=="partial" and r["accuracy"]=="estimated-unvalidated"
    assert not r["results"][0]["assisted"]
    assert any(x.get("reason") for x in r["results"])
    assert r["results"][-1]["event_applied"]
    assert r["results"][-1]["trace_sha256"]!=r["results"][0]["trace_sha256"]
    stop = threading.Event()
    stop.set()
    assert st.run(c,tmp_path/"second",samples=0,stop=stop)["state"]=="cancelled"
    assert all("delta" not in x for x in st.compare(tmp_path/"first",tmp_path/"second")["changes"])
    with pytest.raises(FileExistsError):
        st.run(c,tmp_path/"first",samples=0)


def test_jsbsim_response_and_reference(tmp_path):
    pytest.importorskip("jsbsim")
    c = fc.build(fc.Draft(fc.FIXED,mesh=mesh()),tmp_path/"case",fc.TRIM,1,allow_estimates=True)
    folder = tmp_path/"study"
    r = st.run(c,folder,samples=1,seed=42)
    by_id = {item["id"]:item for item in r["results"]}
    assert r["fallback"] and len(by_id)==12
    assert by_id["baseline"]["status"]=="complete"
    assert by_id["baseline"]["final_speed_mps"]>by_id["throttle-cut"]["final_speed_mps"]
    assert by_id["pitch-doublet"]["peak_rate_deg_s"]>by_id["baseline"]["peak_rate_deg_s"]
    assert all(not any(x.get("delta",{}).values()) for x in st.compare(folder,folder)["changes"])
    ref = tmp_path/"reference.csv"
    with (folder/"baseline.csv").open() as stream:
        a,b = list(csv.DictReader(stream))[:2]
    first, second = float(a["speed_mps"]),float(b["speed_mps"])
    ref.write_text(f"time_s,speed_mps\n0,{first+2}\n.01,{(first+second)/2+2}\n")
    values = st.correlate(folder,"baseline",ref)["channels"]["speed_mps"]
    assert values["rmse"]==pytest.approx(2) and values["bias"]==pytest.approx(-2)
    for text in ("time_s,speed_mps\n0,1\n0,2","time_s,pitch_deg\n0,1\n5,2","t,v\n0,0"):
        ref.write_text(text)
        with pytest.raises(ValueError):
            st.correlate(folder,"baseline",ref)
    (folder/"baseline.csv").write_bytes(b"")
    with pytest.raises(ValueError,match="intact"):
        st.correlate(folder,"baseline",ref)
    report = json.loads((folder/"report.json").read_bytes())
    report["planned"].pop()
    other = tmp_path/"other"
    other.mkdir()
    (other/"report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError,match="plan"):
        st.compare(folder,other)
