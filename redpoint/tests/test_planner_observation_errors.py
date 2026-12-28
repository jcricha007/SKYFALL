from types import SimpleNamespace

import psutil
import pytest

from redpoint.sitl_link import PlannerLink


def test_tcp_table_failure_is_unavailable_then_recovers(monkeypatch):
    unavailable = [True]
    peer = ('127.0.0.1', 41000)
    endpoint = ('127.0.0.1', 5762)
    def process(pid):
        def connections(kind):
            if unavailable[0]:
                raise RuntimeError('GetExtendedTcpTable failed')
            return [SimpleNamespace(laddr=peer if pid == 101 else endpoint,
                raddr=endpoint if pid == 101 else peer, status=psutil.CONN_ESTABLISHED)]
        return SimpleNamespace(pid=pid, children=lambda recursive: [],
            is_running=lambda: True, net_connections=connections)
    monkeypatch.setattr(psutil, 'Process', process)
    link = PlannerLink(SimpleNamespace(pid=101, poll=lambda: None),
                       SimpleNamespace(pid=102, poll=lambda: None))
    observation = link.change()
    assert observation['state'] == 'observation-unavailable'
    assert observation['planner_socket_pid'] is None
    assert observation['sitl_socket_pid'] is None
    unavailable[0] = False
    link.next_check = 0
    assert link.change()['state'] == 'tcp-established'
    unavailable[0] = True
    link.next_check = 0
    observation = link.change()
    assert observation['state'] == 'observation-unavailable'
    assert observation['planner_socket_pid'] is None


def test_unrelated_runtime_error_is_not_hidden(monkeypatch):
    def connections(kind):
        raise RuntimeError('unexpected programming error')
    monkeypatch.setattr(psutil, 'Process', lambda pid: SimpleNamespace(
        pid=pid, children=lambda recursive: [], net_connections=connections))
    link = PlannerLink(SimpleNamespace(pid=101, poll=lambda: None),
                       SimpleNamespace(pid=102, poll=lambda: None))
    with pytest.raises(RuntimeError, match='unexpected programming error'):
        link.change()
