"""Dialer (ix_dialer): Twilio browser calling inside the Call Queue session."""
import base64
import hashlib
import hmac
import json
import urllib.parse
from pathlib import Path

import pytest

import ix_call_queue as cq
import ix_dialer as dl

_ROOT = Path(__file__).resolve().parent.parent
SID = "AC" + "a" * 32
AUTH = "b" * 32
BASE = "https://app.example.test"


# ── numbers ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,want", [
    ("(303) 555-0142", "+13035550142"),
    ("303.555.0142 x12", "+13035550142"),
    ("1-303-555-0142", "+13035550142"),
    ("+1 303 555 0142 ext. 4", "+13035550142"),
    ("+44 20 7946 0958", ""),        # other countries refused
    ("900-555-0142", ""),            # premium refused
    ("976-555-0142", ""),
    ("055-555-0142", ""),            # not a NANP area code
    ("555-0142", ""),
    ("", ""),
    (None, ""),
])
def test_normalize_number(raw, want):
    assert dl.normalize_number(raw) == want


def test_pretty_number():
    assert dl.pretty_number("+13035550142") == "(303) 555-0142"


# ── token + signature ─────────────────────────────────────────────────────

def _cfg(**kw):
    c = {dl.K_SID: SID, dl.K_AUTH: AUTH, dl.K_KEY_SID: "SK" + "c" * 32,
         dl.K_KEY_SECRET: "secret123", dl.K_APP: "AP" + "d" * 32,
         dl.K_ID: "ix_" + "e" * 24, dl.K_FROM: "+13035550100"}
    c.update(kw)
    return c


def test_access_token_is_a_signed_voice_grant():
    tok = dl.access_token(_cfg(), now=1_000_000)
    h, p, sig = tok.split(".")
    pad = lambda x: x + "=" * (-len(x) % 4)
    header = json.loads(base64.urlsafe_b64decode(pad(h)))
    payload = json.loads(base64.urlsafe_b64decode(pad(p)))
    assert header == {"alg": "HS256", "typ": "JWT", "cty": "twilio-fpa;v=1"}
    assert payload["iss"] == "SK" + "c" * 32 and payload["sub"] == SID
    assert payload["exp"] == 1_000_000 + dl.TOKEN_TTL
    assert payload["grants"]["identity"] == "ix_" + "e" * 24
    assert payload["grants"]["voice"]["outgoing"]["application_sid"] == "AP" + "d" * 32
    assert payload["grants"]["voice"]["incoming"]["allow"] is False
    want = base64.urlsafe_b64encode(hmac.new(b"secret123", f"{h}.{p}".encode(),
                                             hashlib.sha256).digest()).rstrip(b"=").decode()
    assert sig == want


def test_signature_matches_twilio_reference_example():
    # The test vector from twilio-python's RequestValidator tests.
    url = "https://mycompany.com/myapp.php?foo=1&bar=2"
    params = {"CallSid": "CA1234567890ABCDE", "Caller": "+14158675309",
              "Digits": "1234", "From": "+14158675309", "To": "+18005551212"}
    assert dl.signature_for("12345", url, params) == "RSOYDt4T1cUTdK1PDd93/VVr8B8="
    assert dl.valid_signature("12345", url, params, "RSOYDt4T1cUTdK1PDd93/VVr8B8=")
    assert not dl.valid_signature("12345", url, params, "nope")
    assert not dl.valid_signature("", url, params, "RSOYDt4T1cUTdK1PDd93/VVr8B8=")


# ── webhooks ──────────────────────────────────────────────────────────────

@pytest.fixture
def setup(tmp_path):
    base_dir = tmp_path
    ud = tmp_path / "users" / "rep_at_x_com"
    ud.mkdir(parents=True)
    cfg = _cfg()
    (ud / dl.CONFIG_FILE).write_text(json.dumps(cfg))
    (base_dir / dl.INDEX_FILE).write_text(json.dumps(
        {cfg[dl.K_ID]: {"user_dir": str(ud), "base": BASE}}))
    return base_dir, ud, cfg


def _signed(path, query, params, auth=AUTH):
    url = BASE + path + (f"?{query}" if query else "")
    return dl.signature_for(auth, url, params)


def _voice(base_dir, cfg, to="(303) 555-0142", task="/d/A.json::p@x.com::3", sig=None, **kw):
    params = {"From": "client:" + cfg[dl.K_ID], "To": to, "TaskId": task,
              "CallSid": "CA" + "1" * 32, "AccountSid": SID}
    params.update(kw)
    sig = sig if sig is not None else _signed("/dialer/twilio/voice", "", params)
    return dl.handle_voice(params, "/dialer/twilio/voice", "", sig, base_dir=base_dir)


def test_voice_dials_with_caller_id_and_logs_the_call(setup):
    base_dir, ud, cfg = setup
    code, xml = _voice(base_dir, cfg)
    assert code == 200
    assert '<Number>+13035550142</Number>' in xml
    assert 'callerId="+13035550100"' in xml
    assert 'answerOnBridge="true"' in xml
    assert "record=" not in xml                          # recording off by default
    assert f'action="{BASE}/dialer/twilio/dial-done?i={cfg[dl.K_ID]}"' in xml
    calls = json.loads((ud / dl.CALLS_FILE).read_text())
    assert calls["CA" + "1" * 32]["task_id"] == "/d/A.json::p@x.com::3"
    assert calls["CA" + "1" * 32]["to"] == "+13035550142"


def test_voice_refuses_bad_signature_and_unknown_identity(setup):
    base_dir, ud, cfg = setup
    assert _voice(base_dir, cfg, sig="forged")[0] == 403
    params = {"From": "client:ix_" + "z" * 24, "To": "3035550142"}
    assert dl.handle_voice(params, "/dialer/twilio/voice", "", "x", base_dir=base_dir)[0] == 403
    assert not (ud / dl.CALLS_FILE).exists()


def test_voice_refuses_international_and_premium(setup):
    base_dir, ud, cfg = setup
    for bad in ("+44 20 7946 0958", "900-555-0142"):
        code, xml = _voice(base_dir, cfg, to=bad)
        assert code == 200 and "<Dial" not in xml and "<Say>" in xml


def test_voice_records_only_when_turned_on(setup):
    base_dir, ud, cfg = setup
    cfg[dl.K_RECORD] = True
    (ud / dl.CONFIG_FILE).write_text(json.dumps(cfg))
    code, xml = _voice(base_dir, cfg)
    assert 'record="record-from-answer-dual"' in xml
    assert f"{BASE}/dialer/twilio/recording?i=" in xml


def test_daily_cap(setup, monkeypatch):
    base_dir, ud, cfg = setup
    monkeypatch.setattr(dl, "DAILY_CAP", 1)
    assert "<Dial" in _voice(base_dir, cfg)[1]
    assert "<Dial" not in _voice(base_dir, cfg, CallSid="CA" + "2" * 32)[1]


def test_dial_done_and_recording_feed_the_outcome(setup):
    base_dir, ud, cfg = setup
    _voice(base_dir, cfg)
    q = urllib.parse.urlencode({"i": cfg[dl.K_ID]})
    done = {"CallSid": "CA" + "1" * 32, "DialCallStatus": "completed", "DialCallDuration": "192"}
    code, _ = dl.handle_dial_done(done, "/dialer/twilio/dial-done", q,
                                  _signed("/dialer/twilio/dial-done", q, done), base_dir=base_dir)
    assert code == 200
    rec = {"CallSid": "CA" + "1" * 32, "RecordingSid": "RE" + "f" * 32,
           "RecordingDuration": "190", "RecordingStatus": "completed"}
    assert dl.handle_recording(rec, "/dialer/twilio/recording", q,
                               _signed("/dialer/twilio/recording", q, rec), base_dir=base_dir)[0] == 200
    # forged callback changes nothing
    assert dl.handle_dial_done({**done, "DialCallDuration": "1"}, "/dialer/twilio/dial-done", q,
                               "forged", base_dir=base_dir)[0] == 403

    extra = dl.call_extra_for_task(ud, "/d/A.json::p@x.com::3")
    assert extra == {"call_sid": "CA" + "1" * 32, "call_seconds": 192,
                     "call_status": "completed", "recording_sid": "RE" + "f" * 32}
    assert dl.recording_owner_ok(ud, "RE" + "f" * 32)
    assert not dl.recording_owner_ok(ud, "RE" + "0" * 32)

    task = {"id": "/d/A.json::p@x.com::3", "email": "", "channel": "call"}
    outcomes = {}
    r = cq.record_call_outcome(task, "connected", "liked it", outcomes=outcomes,
                               save=lambda o: None, extra={**extra, "junk": 1})
    assert r["call_seconds"] == 192 and r["recording_sid"] == "RE" + "f" * 32
    assert "junk" not in r


# ── connect against a fake Twilio ─────────────────────────────────────────

def test_connect_creates_key_and_app_and_indexes_identity(tmp_path, monkeypatch):
    calls = []

    def fake(method, url, headers, data, timeout):
        calls.append((method, url, data))
        assert headers["Authorization"] == "Basic " + base64.b64encode(
            f"{SID}:{AUTH}".encode()).decode()
        if url.endswith(f"/Accounts/{SID}.json"):
            return 200, json.dumps({"status": "active", "type": "Full"}).encode()
        if "IncomingPhoneNumbers" in url:
            return 200, json.dumps({"incoming_phone_numbers": [
                {"phone_number": "+13035550100", "friendly_name": "Denver",
                 "capabilities": {"voice": True}}]}).encode()
        if "OutgoingCallerIds" in url:
            return 200, json.dumps({"outgoing_caller_ids": [
                {"phone_number": "+17205550199", "friendly_name": "Mike cell"}]}).encode()
        if url.endswith("/Keys.json"):
            return 201, json.dumps({"sid": "SK" + "1" * 32, "secret": "s3cr3t"}).encode()
        if "/Applications.json?" in url:
            return 200, json.dumps({"applications": []}).encode()
        if url.endswith("/Applications.json"):
            assert urllib.parse.parse_qs(data.decode())["VoiceUrl"] == [BASE + "/dialer/twilio/voice"]
            return 201, json.dumps({"sid": "AP" + "1" * 32}).encode()
        return 404, b"{}"

    monkeypatch.setattr(dl, "_transport", fake)
    saved = {}
    ud = tmp_path / "users" / "u"
    res = dl.connect(ud, SID, AUTH, BASE, {}, saved.update, base_dir=tmp_path)
    assert res["ok"] and res["caller_id"] == "+13035550100" and not res["trial"]
    assert [n["number"] for n in res["numbers"]] == ["+13035550100", "+17205550199"]
    assert saved[dl.K_KEY_SECRET] == "s3cr3t" and saved[dl.K_APP] == "AP" + "1" * 32
    assert dl.ready(saved)
    idx = json.loads((tmp_path / dl.INDEX_FILE).read_text())
    assert idx[saved[dl.K_ID]] == {"user_dir": str(ud), "base": BASE}
    st = dl.status(saved)
    assert st["connected"] and AUTH not in json.dumps(st) and "s3cr3t" not in json.dumps(st)

    # Reconnecting the same account keeps the key and identity.
    n_keys = sum(1 for c in calls if c[1].endswith("/Keys.json"))
    res2 = dl.connect(ud, SID, AUTH, BASE, dict(saved), saved.update, base_dir=tmp_path)
    assert res2["ok"]
    assert sum(1 for c in calls if c[1].endswith("/Keys.json")) == n_keys


def test_connect_rejects_bad_input_without_calling_twilio(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "_transport", lambda *a: pytest.fail("should not call Twilio"))
    assert not dl.connect(tmp_path, "nope", AUTH, BASE, {}, {}.update)["ok"]
    assert not dl.connect(tmp_path, SID, "short", BASE, {}, {}.update)["ok"]
    assert not dl.connect(tmp_path, SID, AUTH, "http://localhost:8080", {}, {}.update)["ok"]


def test_connect_error_never_echoes_the_auth_token(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "_transport", lambda *a: (401, json.dumps(
        {"message": f"Authenticate {AUTH}"}).encode()))
    res = dl.connect(tmp_path, SID, AUTH, BASE, {}, {}.update, base_dir=tmp_path)
    assert not res["ok"] and AUTH not in res["error"]


# ── wiring ────────────────────────────────────────────────────────────────

def test_app_wiring():
    src = (_ROOT / "flowdrip_app.py").read_text(encoding="utf-8")
    assert '"twilio_voice.min.js"' in src
    assert "microphone=(self)" in src and "microphone=()" not in src
    assert "media-src 'self' blob: https://sdk.twilio.com" in src
    for route in ("/dialer/twilio/voice", "/dialer/twilio/dial-done",
                  "/dialer/twilio/recording", "/dialer/recording/{rec_sid}.mp3"):
        assert route in src
    assert "_ixd.render_card(s, rf)" in src
    assert (_ROOT / dl.SDK_FILE).stat().st_size > 100_000


def test_boot_js_has_no_line_comments_to_break_when_flattened():
    # _CONTROLLER_JS is joined onto one line; a // comment would swallow the rest.
    assert "//" not in dl._CONTROLLER_JS.replace("https://", "")
    js = dl.boot_js("tok")
    assert "Twilio.Device" in js and '"tok"' in js
