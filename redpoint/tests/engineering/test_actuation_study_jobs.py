# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import shutil
import pytest
from test_tvc_assessment import source
from test_actuation_study import plan
from redpoint.engineering.force_actuation import draft_force_actuated_trajectory_definition
from redpoint.engineering.actuation_study_jobs import captured_study_request, ActuationStudyAdapter, read_study_run
from redpoint.engineering.workspace import ProjectWorkspace

def test_cancel_inside_case_and_fingerprint(source, tmp_path):
    from redpoint.engineering.jobs import JobCancelled
    from redpoint.engineering.analysis_contracts import AnalysisRequest
    d = draft_force_actuated_trajectory_definition()
    d['segments'][0]['duration_s'] = 0.1
    req = captured_study_request(source[1], d, plan(), confirmed=True)
    altered = plan()
    altered['maximum_rate_rad_s'] = 1.0
    assert req.input_fingerprint != captured_study_request(source[1], d, altered, confirmed=True).input_fingerprint

    class Context:
        count = 0

        def checkpoint(self):
            self.count += 1
            if self.count >= 8:
                raise JobCancelled('study')

        def progress(self, *args):
            self.checkpoint()
    root = tmp_path / 'cancel'
    root.mkdir()
    with pytest.raises(JobCancelled):
        ActuationStudyAdapter().execute_job(req, root, Context())
    assert not (root / 'study/study.json').exists()
    doc = req.to_document()
    doc['settings']['review_confirmed'] = False
    with pytest.raises(ValueError):
        ActuationStudyAdapter().execute(AnalysisRequest.from_document(doc), root)
