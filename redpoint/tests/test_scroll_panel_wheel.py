from types import SimpleNamespace
from unittest.mock import Mock, call

from redpoint.scroll_panel import ScrollPanel


def test_linux_wheel_scrolls_only_for_panel_children():
    panel = SimpleNamespace(canvas=Mock())
    child = SimpleNamespace(master=panel)
    other = SimpleNamespace(master=None)
    assert ScrollPanel.wheel(panel, SimpleNamespace(widget=child, num=4, delta=0)) == "break"
    assert ScrollPanel.wheel(panel, SimpleNamespace(widget=child, num=5, delta=0)) == "break"
    assert ScrollPanel.wheel(panel, SimpleNamespace(widget=other, num=5, delta=0)) is None
    assert panel.canvas.yview_scroll.call_args_list == [call(-1, "units"), call(1, "units")]


def test_teardown_removes_all_owned_bindings_only_once():
    panel = SimpleNamespace(top=Mock(), wheel_bindings=[("<MouseWheel>", "a"), ("<Button-4>", "b")])
    ScrollPanel.destroyed(panel, SimpleNamespace(widget=object()))
    panel.top.unbind.assert_not_called()
    ScrollPanel.destroyed(panel, SimpleNamespace(widget=panel))
    ScrollPanel.destroyed(panel, SimpleNamespace(widget=panel))
    assert panel.top.unbind.call_args_list == [call("<MouseWheel>", "a"), call("<Button-4>", "b")]
