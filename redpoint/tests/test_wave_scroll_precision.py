from types import SimpleNamespace
from unittest.mock import Mock

from redpoint.scroll_panel import ScrollPanel


def test_fractional_notches_accumulate_only_inside_panel():
    panel = SimpleNamespace(canvas=Mock(), _wheel_remainder=0, _wheel_quantum=120)
    child = SimpleNamespace(master=panel)
    for delta in (30, 30, 60):
        assert ScrollPanel.wheel(panel, SimpleNamespace(widget=child, delta=delta)) == "break"
    panel.canvas.yview_scroll.assert_called_once_with(-1, "units")
    outsider = SimpleNamespace(master=None)
    assert ScrollPanel.wheel(panel, SimpleNamespace(widget=outsider, delta=120)) is None
    panel.canvas.yview_scroll.assert_called_once()


def test_reversal_and_platform_unit_events():
    panel = SimpleNamespace(canvas=Mock(), _wheel_remainder=60, _wheel_quantum=120)
    ScrollPanel.wheel(panel, SimpleNamespace(widget=panel, delta=-120))
    panel.canvas.yview_scroll.assert_called_once_with(1, "units")
    panel.canvas.yview_scroll.reset_mock()
    panel._wheel_quantum = 1
    ScrollPanel.wheel(panel, SimpleNamespace(widget=panel, delta=2))
    ScrollPanel.wheel(panel, SimpleNamespace(widget=panel, num=5))
    assert [call.args for call in panel.canvas.yview_scroll.call_args_list] == [(-2, "units"), (1, "units")]
