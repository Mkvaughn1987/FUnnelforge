"""Settings > Company Profile: unsaved edits survive a re-render.

The page promises "one click saves every section", but switching sections in
the left sidebar (and a photo upload, a logo upload, Apply Crop) calls rf(),
which rebuilt every input from disk. Anything typed in one section was gone
as soon as another was opened, so Save Profile only saved the section on
screen (Mike, 2026-12-07). These tests render the real page body twice in a
real NiceGUI client and save from the second render.
"""
import json
import sys
import pathlib
from types import SimpleNamespace

import pytest

EMAIL = "tester@example.com"


@pytest.fixture
def fa(with_user, monkeypatch):
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    import flowdrip_app as fa
    users = {EMAIL: {"name": "Old Name", "phone": "111"}}
    monkeypatch.setattr(fa, "_load_users", lambda: users)
    monkeypatch.setattr(fa, "_save_users", lambda u: None)
    monkeypatch.setattr(fa, "_get_user_record",
                        lambda e: dict(users.get((e or "").lower(), {})))

    def _upd(email, *, name=None, phone=None, **_kw):
        users[email]["name"] = name
        users[email]["phone"] = phone
    monkeypatch.setattr(fa, "_update_user_profile", _upd)
    monkeypatch.setattr(fa, "_get_user_photo_path", lambda e: None)
    monkeypatch.setattr(fa, "_LOCKED_PLAYBOOK", fa.PLAYBOOK_THRIVEMODAL)
    monkeypatch.setattr(fa.ui, "notify", lambda *a, **k: None)
    monkeypatch.setattr(fa.app.storage.__class__, "user",
                        property(lambda self: {}), raising=False)
    fa._users = users
    return fa


def _render(fa, s):
    """Render the profile body in a fresh client; return (refs, save)."""
    from nicegui import Client
    from nicegui.page import page
    client = Client(page("/_t"), request=None)
    with client.content:
        fa._p_profile_body(s, lambda: None)
    refs, save = None, None
    for el in client.elements.values():
        for lst in getattr(el, "_event_listeners", {}).values():
            h = getattr(lst, "handler", None)
            if getattr(h, "__name__", "") == "_save_all_profile":
                save = h
                names = h.__code__.co_freevars
                refs = h.__closure__[names.index("_refs")].cell_contents
    assert save is not None, "Save Profile button not found"
    return refs, save


def test_edits_in_every_section_survive_a_section_switch_and_save(fa):
    s = SimpleNamespace(_user_email=EMAIL, _profile_section="personal")
    refs, _save = _render(fa, s)
    pb_key = next(iter(refs["pb_fields"]))

    refs["user_name"].value = "New Name"
    refs["co_name"].value = "Acme Co"
    refs["nl_note"].value = "My note"
    refs["sig"].value = "Best,\nMe"
    refs["pb_fields"][pb_key].value = "playbook edit"

    # Sidebar click: section changes and the whole body is rebuilt.
    s._profile_section = "email_sig"
    refs2, save2 = _render(fa, s)
    assert refs2["user_name"] is not refs["user_name"]
    assert refs2["user_name"].value == "New Name"
    assert refs2["co_name"].value == "Acme Co"
    assert refs2["nl_note"].value == "My note"
    assert refs2["sig"].value == "Best,\nMe"
    assert refs2["pb_fields"][pb_key].value == "playbook edit"

    save2()
    cfg = fa.load_config()
    assert fa._users[EMAIL]["name"] == "New Name"
    assert cfg["company_name"] == "Acme Co"
    assert cfg["newsletter_personal_note"] == "My note"
    assert cfg[pb_key] == "playbook edit"
    assert fa._user_sig_path().read_text(encoding="utf-8") == "Best,\nMe"
    # Saved: the unsaved-edit cache is spent.
    assert s._profile_draft == {}


def test_clearing_a_field_survives_too(fa):
    cfg = fa.load_config()
    cfg["newsletter_personal_note"] = "saved note"
    fa.save_config(cfg)
    s = SimpleNamespace(_user_email=EMAIL, _profile_section="newsletter")
    refs, _ = _render(fa, s)
    assert refs["nl_note"].value == "saved note"
    refs["nl_note"].value = ""
    refs2, save2 = _render(fa, s)
    assert refs2["nl_note"].value == ""
    save2()
    assert fa.load_config()["newsletter_personal_note"] == ""


def test_added_custom_playbook_section_survives(fa):
    s = SimpleNamespace(_user_email=EMAIL, _profile_section="playbook")
    refs, _ = _render(fa, s)
    assert refs["pb_custom"] == []
    s._profile_draft["pb_custom"] = [{"title": "Objections", "body": "Too pricey"}]
    refs2, save2 = _render(fa, s)
    assert [(r["title"].value, r["body"].value) for r in refs2["pb_custom"]] == [
        ("Objections", "Too pricey")]
    save2()
    assert fa.load_config()["tm_custom_sections"] == [
        {"title": "Objections", "body": "Too pricey"}]


def test_leaving_the_page_discards_unsaved_edits(fa):
    import inspect
    src = inspect.getsource(fa.render_page)
    assert 'page not in ("company_profile", "timezone")' in src
    assert "s._profile_draft = {}" in src
