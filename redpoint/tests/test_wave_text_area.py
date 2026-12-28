from redpoint import theme


def test_text_area_allows_local_layout_override(monkeypatch):
    def pretend_text(parent, **options):
        return parent, options

    monkeypatch.setattr(theme.tk, "Text", pretend_text)
    parent = object()
    target, options = theme.text_area(parent, padx=4, bg="white", state="disabled")
    assert target is parent
    assert options["padx"] == 4
    assert options["bg"] == "white"
    assert options["state"] == "disabled"
    assert options["fg"] == theme.TEXT
    assert theme.text_area(parent)[1]["padx"] == 14
