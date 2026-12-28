from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from redpoint.desktop import Workbench


def test_log_discards_only_overflow_and_restores_read_only():
    log = Mock()
    log.index.return_value = "2004.0"
    log.yview.return_value = (0.9, 1.0)
    footer = Mock()
    workbench = SimpleNamespace(log=log, footer=footer)
    Workbench.log_event(workbench, "new heading\nlast line")
    log.insert.assert_called_once_with("end", "new heading\nlast line\n")
    log.delete.assert_called_once_with("1.0", "4.0")
    log.see.assert_called_once_with("end")
    assert [call.kwargs["state"] for call in log.configure.call_args_list] == ["normal", "disabled"]
    footer.set.assert_called_once_with("new heading")


def test_failed_insert_restores_read_only():
    log = Mock()
    log.yview.return_value = (0.0, 1.0)
    log.insert.side_effect = RuntimeError("widget error")
    with pytest.raises(RuntimeError, match="widget error"):
        Workbench.log_event(SimpleNamespace(log=log, footer=Mock()), "message")
    log.configure.assert_called_with(state="disabled")


def test_new_output_does_not_jump_a_reader_back_to_the_end():
    log = Mock()
    log.index.return_value = "31.0"
    log.yview.return_value = (0.2, 0.4)
    footer = Mock()
    Workbench.log_event(SimpleNamespace(log=log, footer=footer), "new output")
    assert log.method_calls[0] == call.yview()
    log.insert.assert_called_once_with("end", "new output\n")
    log.see.assert_not_called()
    log.delete.assert_not_called()
    log.configure.assert_called_with(state="disabled")
    footer.set.assert_called_once_with("new output")


def test_log_batch_preserves_lines_and_displays_newest_event_heading():
    log, footer = Mock(), Mock()
    log.index.return_value = "5.0"
    log.yview.return_value = (0.5, 1.0)
    Workbench.log_event(SimpleNamespace(log=log, footer=footer),
                        "first\nsecond\nsecond line", latest="second\nsecond line")
    log.insert.assert_called_once_with("end", "first\nsecond\nsecond line\n")
    footer.set.assert_called_once_with("second")
