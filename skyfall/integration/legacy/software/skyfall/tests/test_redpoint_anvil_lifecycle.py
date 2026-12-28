"""Cross-PR lifecycle regression, no Tk, process launch or native app imports."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from skyfall.project_mutations import _journal_check, MutationRefused
from skyfall.project_ui import ProjectWorkbench

PANELS=('anvil_preparation_panel','redpoint_preparation_panel')
ACTIONS=('load_anvil_model','prepare_anvil_model','register_anvil_model','find_anvil_models','recover_anvil_model',
'new_redpoint_demo_scenario','prepare_redpoint_scenario','check_redpoint_engine','register_redpoint_run',
'bind_step_source','reserve_step_attempt','find_step_operations','review_step_operation','retain_step_receipt','accept_step_mesh',
'probe_prometheus_runtime','create_prometheus_study','refresh_prometheus_retained','open_prometheus_retained','save_prometheus_inputs','run_prometheus_study','register_prometheus_receipt')

@pytest.mark.parametrize('panel',PANELS)
@pytest.mark.parametrize('purpose',('save','new','open','accept','remove','prepare_redpoint_scenario','run_prometheus_study'))
def test_each_owner_blocks_cross_application_actions(panel,purpose):
    bench=SimpleNamespace(workspace=SimpleNamespace(path=None))
    for name in PANELS:setattr(bench,name,Mock(running=Mock(return_value=name==panel)))
    with pytest.raises(MutationRefused):_journal_check(bench,purpose)
    getattr(bench,panel).running.return_value=False
    _journal_check(bench,purpose)

@pytest.mark.parametrize('panel',PANELS)
def test_close_waits_for_every_new_panel(panel):
    bench=SimpleNamespace(cad_inspection_panel=None,export_panel=None,whisper_inspection_panel=None,resolve_dirty=Mock(return_value=True))
    for name in PANELS:setattr(bench,name,Mock(can_close=Mock(return_value=name!=panel)))
    assert not ProjectWorkbench.can_close(bench)
    bench.resolve_dirty.assert_not_called()
    getattr(bench,panel).can_close.return_value=True
    assert ProjectWorkbench.can_close(bench)


def test_unmount_retires_every_new_panel_before_frame():
    order=[]
    bench=SimpleNamespace(cad_inspection_panel=None,export_panel=None,whisper_inspection_panel=None,frame=Mock(destroy=lambda:order.append('frame')))
    for name in PANELS:setattr(bench,name,Mock(unmount=lambda n=name:order.append(n)))
    ProjectWorkbench.unmount(bench)
    assert order[-1]=='frame' and set(order[:-1])==set(PANELS)
    assert bench.frame is None


