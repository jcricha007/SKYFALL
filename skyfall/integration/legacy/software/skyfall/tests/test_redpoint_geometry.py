from unittest.mock import Mock

from skyfall.reactive_workflow import ReactiveWorkflow


def test_redpoint_shares_then_exports_only_when_visible():
    workflow = ReactiveWorkflow(None, None, None, Mock())
    workflow.design = dict(revision='r1', domains=dict(geometry='g1'))
    workflow.states = dict(HELIX={}, REDPOINT={})
    workflow.send = Mock(return_value='transfer')
    workflow.dispatch()
    assert workflow.send.call_args.args == ('REDPOINT', 'share')
    workflow.states['REDPOINT']['installed'] = workflow.design
    workflow.send.reset_mock()
    workflow.dispatch()
    workflow.send.assert_not_called()
    workflow.select('REDPOINT')
    workflow.dispatch()
    assert workflow.send.call_args.args == ('HELIX', 'export')
    assert workflow.send.call_args.kwargs['target'] == 'REDPOINT'
    workflow.states['HELIX']['export'] = dict(id='transfer', path='aircraft.step')
    workflow.dispatch()
    assert workflow.send.call_args.args == ('REDPOINT', 'update')
    assert workflow.send.call_args.kwargs['geometry'] == 'aircraft.step'
    assert workflow.send.call_args.kwargs['rerun'] is False
    workflow.states['REDPOINT']['geometry'] = 'g1'
    workflow.send.reset_mock()
    workflow.dispatch()
    workflow.dispatch()
    workflow.send.assert_not_called()
