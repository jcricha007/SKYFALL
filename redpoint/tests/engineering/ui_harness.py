"""Mount migrated UI regressions in the real REDPOINT Engineering window.

These panel tests supply an already received working project at the file-loading
boundary. test_prism_handoff covers the actual producer, import and receipt.
"""
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from redpoint.engineering_ui import EngineeringWindow
from redpoint.engineering.integrated.model import new_project, save_project

APP_DATA_DIRECTORY = Path('.')
PANEL_NAMES = {
    'MissionProfilePanel': 'mission_profile_panel',
    'FlightInputsPanel': 'flight_inputs_panel',
    'MassSizingPanel': 'mass_sizing_panel',
    'MassCasesPanel': 'mass_cases_panel',
    'PropulsionCasesPanel': 'propulsion_cases_panel',
    'PerformanceCasesPanel': 'performance_cases_panel',
    'MissionPerformancePanel': 'mission_panel',
    'PerformanceComparisonPanel': 'performance_comparison_panel',
    'TVCAssessmentPanel': 'tvc_panel',
    'AttitudeResponsePanel': 'attitude_panel',
    'AttitudeControlPanel': 'control_panel',
    'SixDOFPanel': 'six_dof_panel',
    'ActuationStudyPanel': 'actuation_study_panel',
}


class EngineeringTestWindow(EngineeringWindow):
    def __init__(self, parent):
        folder = APP_DATA_DIRECTORY / str(uuid4())
        folder.mkdir(parents=True)
        project = new_project()
        path = save_project(project, folder / 'project.prism')
        with patch('redpoint.engineering_ui.open_workspace', return_value=(
                path, project, {'configuration': {'name': 'baseline'}})):
            super().__init__(parent, workspace=folder)
        # Navigation can insert or reorder panels without silently redirecting
        # a regression to the wrong editor. Require every mounted type once.
        types = [type(panel).__name__ for panel in self.panels]
        assert len(types) == len(PANEL_NAMES) and set(types) == set(PANEL_NAMES)
        for panel in self.panels:
            setattr(self, PANEL_NAMES[type(panel).__name__], panel)
        self.notebook = self.book
        for panel in (self.six_dof_panel, self.actuation_study_panel):
            panel.get_project_identity = lambda: self.project['engineering']['project_id']

    def refresh(self):
        for panel in self.panels:
            panel.refresh_saved()

    def request_close(self, callback):
        parent = self.root.master
        self.close()
        def check():
            if self.closed:
                callback()
            else:
                parent.after(25, check)
        check()
