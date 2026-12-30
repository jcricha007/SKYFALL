"""Regressions for the desktop palette, instrument legibility and editor stacking."""
from pathlib import Path
from tkinter import ttk

import pytest

from skyfall import branding as b, flight_case as fc, theme
from test_desktop import workbench, pump_until, pose
from test_flight_workspace import mesh, rotor_model


def luminance(color):
    def linear(c):
        value = int(c, 16)/255
        return value/12.92 if value <= .04045 else ((value+.055)/1.055)**2.4
    return sum(linear(color[i:i+2])*weight for i, weight in
               zip((1, 3, 5), (.2126, .7152, .0722)))


@pytest.mark.parametrize("foreground,background", [
    (b.TEXT, b.ACTION), (b.TEXT, b.ACTION_HOVER), (b.TEXT, b.SELECTED),
    (b.ACCENT, b.NAVY), (b.MUTED, b.INSET), (b.MUTED, b.PANEL),
    (b.DISABLED, b.INSET), (b.TEXT, b.GROUND), (b.TEXT, b.SKY),
])
def test_text_contrast(foreground, background):
    assert (luminance(foreground)+.05)/(luminance(background)+.05) >= 4.5


def test_control_states_and_input_labels(workbench):
    desk = workbench.flight_workspace(start_viewer=False)
    style = ttk.Style(workbench.root)
    for state, bg in (((), b.ACTION), (("active",), b.ACTION_HOVER),
                      (("active", "disabled"), b.PANEL)):
        assert style.lookup("Accent.TButton", "background", state) == bg
    assert style.lookup("Treeview", "background", ("selected",)) == b.SELECTED
    assert style.lookup("TNotebook.Tab", "background", ("selected",)) == b.SELECTED
    assert style.lookup("TCombobox", "foreground", ("readonly",)) == b.TEXT
    assert str(desk.table.tag_configure("Missing", "background")) == b.NAVY
    assert "missing" in desk.summary.get() and "fallback" in desk.summary.get()
    assert desk.table.set("0", "state") == "Missing"
    assert not desk.fly.instate(["!disabled"])
    desk.close()


def test_advanced_editors_are_above_split_and_clipped_to_canvas(workbench):
    app = workbench
    desk = app.flight_workspace(start_viewer=False)
    app.root.geometry("1120x760")
    app.root.update()
    desk.page_button.invoke()
    app.root.update()
    children = app.root.winfo_children()
    # These siblings share the top level. Mapping the editor behind the
    # split also reports it as mapped, but leaves an empty black panel.
    assert children.index(app.shell) > children.index(desk.split)
    assert app.editor_body.master is app.editor_canvas
    assert app.editor_canvas.xview()[1] < 1
    for name, button in app.nav_buttons.items():
        button.invoke()
        app.root.update()
        assert app.current_page == name and app.pages[name].winfo_viewable()
        assert desk.dock.winfo_viewable() and desk.panel.winfo_viewable()
    desk.page_button.invoke()
    app.root.update()
    assert desk.table.winfo_viewable() and not app.shell.winfo_viewable()
    desk.close()


def test_completed_study_message_survives_last_flight(workbench, tmp_path, monkeypatch):
    desk = workbench.flight_workspace(start_viewer=False)
    draft = fc.Draft(fc.ROTARY, "Test", mesh(), rotor=rotor_model())
    desk.install(draft)
    desk.built = fc.build(draft, tmp_path/"case", fc.rotary.RELEASE, 1)
    workbench.last_run = desk.run = tmp_path/"prior"
    monkeypatch.setattr("skyfall.flight_workspace.run_path", lambda:tmp_path/"balance")
    desk.hover_balance()
    pump_until(workbench, lambda:not desk.working, 10)
    assert desk.run == workbench.last_run
    assert "Double-click for report" in desk.notice.get()
    assert (desk.study_folder/"balance.json").is_file()
    desk.close()


def test_hud_uses_words_for_high_severity():
    hud = (Path(theme.__file__).parent/"resources"/"native-hud.cpp").read_text(encoding="utf-8")
    assert "ARDUPLANE / ALERT" in hud and "ARDUPLANE / WARNING" in hud
    assert "bUrgent ? DarkInk" in hud and "bUrgent ? White" in hud
    assert "POSE STREAM: STALE" in hud


def test_playback_is_identified_without_a_live_link(workbench):
    app = workbench
    app.task(lambda: app.stop.wait(10), pose_source="recording-replay")
    try:
        app.receive(pose(1))
        pump_until(app, lambda: app.display_pose is not None)
        assert app.status.get() == "REPLAY"
        assert "NO LIVE LINK" in app.mav_status.get()
        assert "recorded poses" in app.director_text.get()
        assert "replay" in app.world_status.get()
    finally:
        app.stop.set()
        pump_until(app, lambda: not app.task_active)
