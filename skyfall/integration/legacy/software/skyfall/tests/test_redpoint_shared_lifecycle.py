"""Cross-PR lifecycle regression, no Tk, process launch or native app imports."""
import ast
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from skyfall.project_mutations import _journal_check, MutationRefused
from skyfall.project_ui import ProjectWorkbench

PANELS=('anvil_preparation_panel','redpoint_preparation_panel','whisper_step_panel','prometheus_study_panel')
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


def test_all_action_allowlists_and_step_journal_actions_survive():
    import skyfall.project_mutations as mutations
    tree=ast.parse(Path(mutations.__file__).read_text())
    sets=[{e.value for e in node.elts} for node in ast.walk(tree) if isinstance(node,ast.Set)]
    assert any(set(ACTIONS)<=values for values in sets)
    assert any({'reserve_step_attempt','retain_step_receipt','accept_step_mesh','save'}<=values for values in sets)


def test_each_mount_and_required_selection_hook_survives():
    import skyfall.project_ui as ui
    tree=ast.parse(Path(ui.__file__).read_text())
    methods={n.name:n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef)}
    for method in ('__init__','mount','can_close','unmount'):
        # Find project workbench specifically; WorkspaceApp also has __init__.
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='ProjectWorkbench')
        node=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==method)
        attrs={n.attr for n in ast.walk(node) if isinstance(n,ast.Attribute)}
        assert set(PANELS)<=attrs
    selection={n.attr for n in ast.walk(methods['inspect_selected']) if isinstance(n,ast.Attribute)}
    assert set(PANELS)-{'prometheus_study_panel'}<=selection
