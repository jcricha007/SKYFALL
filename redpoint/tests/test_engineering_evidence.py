from redpoint.engineering_evidence import summarize


def test_redpoint_without_workspace_reports_missing_and_unvalidated():
    rows = summarize()
    assert rows[0][1] == "MISSING"
    assert rows[-1][1] == "UNVALIDATED"


def test_handoff_and_screening_do_not_claim_native_flight_completion():
    rows = summarize({"results": {"mass": {"status": "passed"}}})
    assert rows[0][1] == "VERIFIED"
    assert rows[1][1] == "AVAILABLE"
    assert rows[2][1] == "UNKNOWN"
