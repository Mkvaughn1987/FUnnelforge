"""CAN-SPAM postal address on server-sent email.

The queued send path (_server_send_one) used to ship the body untouched, so
the address entered in Settings never reached a recipient. These tests pin:

1. the address is read from the sender's Settings at send time, so emails
   queued before it was entered still carry it
2. it prints once, inside </body> for a full document
3. no address in Settings means the body is left alone (never an instance
   default)
"""
import json
import sys
import types

ADDR = "7690 Treeridge Ct, Atlanta, GA 30350"


def _fake_providers(monkeypatch, sent):
    ms = types.ModuleType("ms_email")
    ms.is_configured = lambda: False
    gm = types.ModuleType("gmail_oauth")
    gm.is_configured = lambda: True
    gm.load_tokens = lambda p: {"access_token": "t", "email": "me@x.io",
                                "name": "Me"}
    gm.get_valid_token = lambda p: "t"

    def send_email(**kw):
        sent.append(kw)
        return True, ""
    gm.send_email = send_email
    monkeypatch.setitem(sys.modules, "ms_email", ms)
    monkeypatch.setitem(sys.modules, "gmail_oauth", gm)


def _user_dir(tmp_path, address):
    d = tmp_path / "u"
    d.mkdir()
    (d / "dripdrop_config.json").write_text(
        json.dumps({"company_address": address}), encoding="utf-8")
    return d


def test_append_adds_address_once():
    import flowdrip_app as fa
    out = fa._append_postal_footer("Hi Sam,<br>Body<br>Mike", ADDR)
    assert out.count(ADDR) == 1
    assert out.startswith("Hi Sam,<br>Body<br>Mike")
    assert fa._append_postal_footer(out, ADDR) == out


def test_append_goes_inside_body_of_full_document():
    import flowdrip_app as fa
    doc = "<html><body><table><tr><td>x</td></tr></table></body></html>"
    out = fa._append_postal_footer(doc, ADDR)
    assert out.index(ADDR) < out.lower().index("</body>")
    assert out.endswith("</body></html>")
    assert "text-align:center" in out


def test_append_is_noop_without_address_or_when_already_shown():
    import flowdrip_app as fa
    assert fa._append_postal_footer("Hi<br>there", "") == "Hi<br>there"
    assert fa._append_postal_footer("Hi<br>there", "   ") == "Hi<br>there"
    body = f"Hi<br>Mike<br>{ADDR}"
    assert fa._append_postal_footer(body, ADDR) == body


def test_append_escapes_address():
    import flowdrip_app as fa
    out = fa._append_postal_footer("Hi<br>x", "A & B <Suite 2>")
    assert "A &amp; B &lt;Suite 2&gt;" in out


def test_address_comes_from_settings_then_item(tmp_path):
    import flowdrip_app as fa
    d = _user_dir(tmp_path, ADDR)
    assert fa._sender_postal_address({"company_address": "old"}, d) == ADDR
    (d / "dripdrop_config.json").write_text("{}", encoding="utf-8")
    assert fa._sender_postal_address({"company_address": "old"}, d) == "old"
    assert fa._sender_postal_address({}, d) == ""
    assert fa._sender_postal_address({}, None) == ""


def test_server_send_prints_address_on_item_queued_without_one(
        tmp_path, monkeypatch):
    import flowdrip_app as fa
    sent = []
    _fake_providers(monkeypatch, sent)
    d = _user_dir(tmp_path, ADDR)
    item = {"to": "a@b.com", "subject": "Hello", "is_html": True,
            "body": "Hi Sam,<br>Quick note.<br>Mike", "company_address": ""}
    ok, err = fa._server_send_one(item, d / "dripdrop_config.json", user_dir=d)
    assert ok, err
    assert sent[0]["html_body"].count(ADDR) == 1


def test_server_send_leaves_body_alone_without_address(tmp_path, monkeypatch):
    import flowdrip_app as fa
    sent = []
    _fake_providers(monkeypatch, sent)
    d = _user_dir(tmp_path, "")
    item = {"to": "a@b.com", "subject": "Hello", "is_html": True,
            "body": "Hi Sam,<br>Quick note.<br>Mike"}
    ok, err = fa._server_send_one(item, d / "dripdrop_config.json", user_dir=d)
    assert ok, err
    assert fa._POSTAL_FOOTER_MARK not in sent[0]["html_body"]
    assert "Ontario" not in sent[0]["html_body"]
