"""Dialer: call from the browser through the user's own Twilio account.

Inside the Call Queue session (ix_call_queue) every number gets a Call
button. The rep talks through their headset; the browser holds the call
(Twilio Voice JS SDK, vendored as twilio_voice.min.js). Hang up, mute and a
keypad for phone menus sit in a bar above the person. "Dial the next person
when I log an outcome" turns the session into a power dialer.

Setup is two pasted values on Settings > Email & AI Setup: the Twilio
Account SID and Auth Token. connect() then does the Twilio side itself:
checks the account, lists the numbers it can call from, creates an API key
for browser tokens and points a TwiML App ("inboxslide dialer") at this
server. A team can share one Twilio account; each user gets their own key,
their own identity and their own caller ID.

How a call flows:
  browser  -> device.connect({To, TaskId})        (token from access_token)
  Twilio   -> POST /dialer/twilio/voice           (voice_twiml: <Dial>)
  Twilio   -> POST /dialer/twilio/dial-done?i=..  (status + seconds)
  Twilio   -> POST /dialer/twilio/recording?i=..  (only when recording is on)
Every webhook is checked against X-Twilio-Signature with that user's Auth
Token. The call is logged in the user's dialer_calls.json keyed by CallSid,
and the outcome the rep logs picks up the call's seconds and recording
(call_extra_for_task).

Guard rails: US/Canada numbers only, never 900/976, a daily cap per user,
recording OFF by default (consent laws differ by state).

Credentials live in the user's dripdrop_config.json and are never logged
or shown back. Never `import flowdrip_app` at module level (see _ff()).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape as _xesc, quoteattr as _xattr

API = "https://api.twilio.com/2010-04-01"
APP_NAME = "inboxslide dialer"
CONFIG_FILE = "dripdrop_config.json"
CALLS_FILE = "dialer_calls.json"
INDEX_FILE = "dialer_index.json"        # in the shared data root
SDK_FILE = "twilio_voice.min.js"        # vendored @twilio/voice-sdk 2.19.0
TOKEN_TTL = 4 * 3600
DAILY_CAP = 600
MAX_CALLS_KEPT = 5000

K_SID = "twilio_account_sid"
K_AUTH = "twilio_auth_token"
K_KEY_SID = "twilio_api_key_sid"
K_KEY_SECRET = "twilio_api_key_secret"
K_APP = "twilio_app_sid"
K_FROM = "twilio_caller_id"
K_NUMBERS = "twilio_numbers"
K_TRIAL = "twilio_trial"
K_ID = "dialer_identity"
K_RECORD = "dialer_record"              # default off
K_BASE = "dialer_base_url"
SECRET_KEYS = (K_AUTH, K_KEY_SECRET)
ALL_KEYS = (K_SID, K_AUTH, K_KEY_SID, K_KEY_SECRET, K_APP, K_FROM, K_NUMBERS,
            K_TRIAL, K_ID, K_RECORD, K_BASE)

_lock = threading.Lock()


def _ff():
    for name in ("flowdrip_app", "__main__"):
        m = sys.modules.get(name)
        if m is not None and hasattr(m, "_BASE_DATA_DIR") and hasattr(m, "C"):
            return m
    import flowdrip_app as m  # standalone/test fallback
    return m


# ── Numbers ──────────────────────────────────────────────────────────────

_EXT = re.compile(r"\s*(?:x|ext\.?|extension|#)\s*\d+\s*$", re.I)
_BLOCKED_AREA = {"900", "976"}


def normalize_number(raw) -> str:
    """A US/Canada number in E.164 (+1XXXXXXXXXX), or "" when it isn't one
    we will dial. Extensions are dropped; 900/976 and other countries are
    refused."""
    s = _EXT.sub("", str(raw or "")).strip()
    if not s:
        return ""
    digits = re.sub(r"\D", "", s)
    if s.startswith("+") and not digits.startswith("1"):
        return ""
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        return ""
    area, exch = digits[:3], digits[3:6]
    if area[0] in "01" or exch[0] in "01" or area in _BLOCKED_AREA:
        return ""
    return "+1" + digits


def pretty_number(e164) -> str:
    d = re.sub(r"\D", "", str(e164 or ""))[-10:]
    if len(d) != 10:
        return str(e164 or "")
    return f"({d[:3]}) {d[3:6]}-{d[6:]}"


# ── Tokens and signatures ────────────────────────────────────────────────

def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def access_token(cfg, now=None, ttl=TOKEN_TTL) -> str:
    """A Twilio Voice access token (HS256 JWT) for outgoing calls only."""
    now = int(now if now is not None else time.time())
    key_sid, key_secret = cfg.get(K_KEY_SID), cfg.get(K_KEY_SECRET)
    header = {"alg": "HS256", "typ": "JWT", "cty": "twilio-fpa;v=1"}
    payload = {
        "jti": f"{key_sid}-{now}",
        "iss": key_sid,
        "sub": cfg.get(K_SID),
        "iat": now,
        "exp": now + int(ttl),
        "grants": {
            "identity": cfg.get(K_ID),
            "voice": {"incoming": {"allow": False},
                      "outgoing": {"application_sid": cfg.get(K_APP)}},
        },
    }
    signing = (_b64u(json.dumps(header, separators=(",", ":")).encode()) + "."
               + _b64u(json.dumps(payload, separators=(",", ":")).encode()))
    sig = hmac.new(str(key_secret).encode(), signing.encode(), hashlib.sha256).digest()
    return signing + "." + _b64u(sig)


def signature_for(auth_token, url, params) -> str:
    """Twilio's X-Twilio-Signature: HMAC-SHA1 of the URL plus every POST
    param (sorted by name, name then value), base64."""
    data = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    mac = hmac.new(str(auth_token).encode(), data.encode("utf-8"), hashlib.sha1)
    return base64.b64encode(mac.digest()).decode("ascii")


def valid_signature(auth_token, url, params, signature) -> bool:
    if not auth_token or not signature:
        return False
    return hmac.compare_digest(signature_for(auth_token, url, params), str(signature))


# ── Twilio REST ──────────────────────────────────────────────────────────

def _default_transport(method, url, headers, data, timeout):
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


_transport = _default_transport


def _twilio(sid, auth, method, path, form=None, raw=False, timeout=20):
    url = API + path if path.startswith("/") else path
    basic = base64.b64encode(f"{sid}:{auth}".encode()).decode()
    headers = {"Authorization": "Basic " + basic, "Accept": "application/json"}
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    status, body = _transport(method, url, headers, data, timeout)
    if raw:
        return status, body
    try:
        js = json.loads(body.decode("utf-8") or "{}") if body else {}
    except Exception:
        js = {}
    if status >= 400:
        msg = js.get("message") or f"HTTP {status}"
        raise RuntimeError(f"Twilio said: {msg}")
    return js


def _numbers(sid, auth) -> list:
    """Numbers the account can show as caller ID: ones it owns, then
    verified caller IDs (e.g. the rep's own cell)."""
    out, seen = [], set()
    owned = _twilio(sid, auth, "GET", f"/Accounts/{sid}/IncomingPhoneNumbers.json?PageSize=200")
    for n in owned.get("incoming_phone_numbers") or []:
        num = n.get("phone_number")
        if num and num not in seen and (n.get("capabilities") or {}).get("voice", True):
            seen.add(num)
            out.append({"number": num, "label": n.get("friendly_name") or "", "kind": "owned"})
    ver = _twilio(sid, auth, "GET", f"/Accounts/{sid}/OutgoingCallerIds.json?PageSize=200")
    for n in ver.get("outgoing_caller_ids") or []:
        num = n.get("phone_number")
        if num and num not in seen:
            seen.add(num)
            out.append({"number": num, "label": n.get("friendly_name") or "", "kind": "verified"})
    return out


def _ensure_app(sid, auth, voice_url, app_sid=""):
    """The TwiML App the browser dials through, pointed at voice_url.
    Reuses the one saved for this user, then one with our name on the
    account (teammates share it), else creates it."""
    form = {"VoiceUrl": voice_url, "VoiceMethod": "POST", "FriendlyName": APP_NAME}
    if app_sid:
        try:
            return _twilio(sid, auth, "POST", f"/Accounts/{sid}/Applications/{app_sid}.json",
                           form)["sid"]
        except Exception:
            pass
    q = urllib.parse.urlencode({"FriendlyName": APP_NAME})
    found = _twilio(sid, auth, "GET", f"/Accounts/{sid}/Applications.json?{q}")
    for a in found.get("applications") or []:
        if a.get("voice_url") == voice_url:
            return a["sid"]
    return _twilio(sid, auth, "POST", f"/Accounts/{sid}/Applications.json", form)["sid"]


# ── Files ────────────────────────────────────────────────────────────────

def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def _index_path(base_dir=None) -> Path:
    return Path(base_dir if base_dir is not None else _ff()._BASE_DATA_DIR) / INDEX_FILE


def read_config(user_dir) -> dict:
    return _read_json(Path(user_dir) / CONFIG_FILE, {})


def ready(cfg) -> bool:
    return all(cfg.get(k) for k in (K_SID, K_AUTH, K_KEY_SID, K_KEY_SECRET, K_APP,
                                    K_ID, K_FROM))


def lookup(identity, base_dir=None):
    """(user_dir, cfg, entry) for a dialer identity, or (None, None, None)."""
    if not identity or not re.fullmatch(r"ix_[A-Za-z0-9_]{8,64}", identity):
        return None, None, None
    entry = _read_json(_index_path(base_dir), {}).get(identity)
    if not entry:
        return None, None, None
    ud = Path(entry["user_dir"])
    cfg = read_config(ud)
    if cfg.get(K_ID) != identity:
        return None, None, None
    return ud, cfg, entry


# ── Connect / settings ───────────────────────────────────────────────────

def connect(user_dir, account_sid, auth_token, base_url, cfg, save_cfg,
            base_dir=None) -> dict:
    """Check the account, list caller IDs, make the API key + TwiML App,
    save it all. Returns {"ok", "numbers", "caller_id", "trial"} or
    {"ok": False, "error"}."""
    sid = (account_sid or "").strip()
    auth = (auth_token or "").strip()
    base = (base_url or "").rstrip("/")
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", sid):
        return {"ok": False, "error": "The Account SID starts with AC and is 34 characters."}
    if not re.fullmatch(r"[0-9a-fA-F]{32}", auth):
        return {"ok": False, "error": "The Auth Token is 32 letters and numbers."}
    if not base.startswith("https://") or "localhost" in base or "127.0.0.1" in base:
        return {"ok": False, "error": "Twilio has to reach this app over https. "
                                      "Connect from the live site, not a local copy."}
    try:
        acct = _twilio(sid, auth, "GET", f"/Accounts/{sid}.json")
        if (acct.get("status") or "active") != "active":
            return {"ok": False, "error": f"That Twilio account is {acct.get('status')}."}
        numbers = _numbers(sid, auth)
        same_account = cfg.get(K_SID) == sid
        key_sid, key_secret = cfg.get(K_KEY_SID), cfg.get(K_KEY_SECRET)
        if not (same_account and key_sid and key_secret):
            key = _twilio(sid, auth, "POST", f"/Accounts/{sid}/Keys.json",
                          {"FriendlyName": "inboxslide dialer"})
            key_sid, key_secret = key["sid"], key["secret"]
        app_sid = _ensure_app(sid, auth, base + "/dialer/twilio/voice",
                              cfg.get(K_APP) if same_account else "")
    except Exception as ex:
        return {"ok": False, "error": str(ex).replace(auth, "****")}

    identity = cfg.get(K_ID) or ("ix_" + secrets.token_hex(12))
    caller = cfg.get(K_FROM) if same_account else ""
    if caller not in {n["number"] for n in numbers}:
        caller = numbers[0]["number"] if numbers else ""
    trial = (acct.get("type") or "").lower() == "trial"
    save_cfg({K_SID: sid, K_AUTH: auth, K_KEY_SID: key_sid, K_KEY_SECRET: key_secret,
              K_APP: app_sid, K_ID: identity, K_FROM: caller or None,
              K_NUMBERS: numbers, K_TRIAL: trial, K_BASE: base})
    with _lock:
        ip = _index_path(base_dir)
        idx = _read_json(ip, {})
        idx[identity] = {"user_dir": str(user_dir), "base": base}
        _write_json(ip, idx)
    return {"ok": True, "numbers": numbers, "caller_id": caller, "trial": trial}


def disconnect(user_dir, cfg, save_cfg, base_dir=None) -> None:
    """Forget the account. The API key is deleted at Twilio (best effort)."""
    sid, auth, key = cfg.get(K_SID), cfg.get(K_AUTH), cfg.get(K_KEY_SID)
    if sid and auth and key:
        try:
            _twilio(sid, auth, "DELETE", f"/Accounts/{sid}/Keys/{key}.json", raw=True)
        except Exception:
            pass
    ident = cfg.get(K_ID)
    save_cfg({k: None for k in ALL_KEYS if k != K_RECORD})
    if ident:
        with _lock:
            ip = _index_path(base_dir)
            idx = _read_json(ip, {})
            if idx.pop(ident, None) is not None:
                _write_json(ip, idx)


def status(cfg) -> dict:
    """What Settings and the connector may see. No secrets."""
    return {
        "connected": ready(cfg),
        "caller_id": cfg.get(K_FROM) or "",
        "numbers": [n.get("number") for n in cfg.get(K_NUMBERS) or []],
        "trial": bool(cfg.get(K_TRIAL)),
        "record": bool(cfg.get(K_RECORD)),
    }


# ── Call log ─────────────────────────────────────────────────────────────

def _calls(user_dir) -> dict:
    return _read_json(Path(user_dir) / CALLS_FILE, {})


def _update_call(user_dir, call_sid, **fields):
    if not call_sid:
        return
    with _lock:
        p = Path(user_dir) / CALLS_FILE
        calls = _read_json(p, {})
        rec = calls.get(call_sid) or {}
        rec.update({k: v for k, v in fields.items() if v not in (None, "")})
        calls[call_sid] = rec
        if len(calls) > MAX_CALLS_KEPT:
            for k in sorted(calls, key=lambda k: calls[k].get("at", ""))[:len(calls) - MAX_CALLS_KEPT]:
                calls.pop(k, None)
        _write_json(p, calls)


def calls_today(user_dir, today=None) -> int:
    today = today or datetime.now().date().isoformat()
    return sum(1 for c in _calls(user_dir).values() if str(c.get("at", "")).startswith(today))


def call_extra_for_task(user_dir, task_id) -> dict:
    """The newest dialer call for this task, as fields for its outcome
    record: call_sid, call_seconds, call_status, recording_sid."""
    best = None
    for sid, c in _calls(user_dir).items():
        if c.get("task_id") == task_id and (best is None or c.get("at", "") > best[1].get("at", "")):
            best = (sid, c)
    if not best:
        return {}
    sid, c = best
    out = {"call_sid": sid}
    if c.get("seconds") is not None:
        out["call_seconds"] = int(c["seconds"])
    if c.get("status"):
        out["call_status"] = c["status"]
    if c.get("recording_sid"):
        out["recording_sid"] = c["recording_sid"]
    return out


def recording_owner_ok(user_dir, recording_sid) -> bool:
    return any(c.get("recording_sid") == recording_sid for c in _calls(user_dir).values())


def fetch_recording(cfg, recording_sid):
    """(status, mp3 bytes) from Twilio."""
    if not re.fullmatch(r"RE[0-9a-fA-F]{32}", recording_sid or ""):
        return 404, b""
    sid = cfg.get(K_SID)
    return _twilio(sid, cfg.get(K_AUTH), "GET",
                   f"/Accounts/{sid}/Recordings/{recording_sid}.mp3", raw=True, timeout=60)


# ── Webhooks ─────────────────────────────────────────────────────────────

def _twiml(body="") -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?><Response>{body}</Response>'


def _say(text) -> str:
    return _twiml(f"<Say>{_xesc(text)}</Say>")


def handle_voice(params, url_path, query, signature, base_dir=None, today=None):
    """POST /dialer/twilio/voice. Returns (http_status, twiml)."""
    identity = str(params.get("From", "")).removeprefix("client:")
    ud, cfg, entry = lookup(identity, base_dir)
    if not ud:
        return 403, _say("This dialer is not connected.")
    url = entry["base"] + url_path + (f"?{query}" if query else "")
    if not valid_signature(cfg.get(K_AUTH), url, params, signature):
        return 403, _twiml()
    to = normalize_number(params.get("To"))
    if not to:
        return 200, _say("That number can't be dialed from here. Only US and Canada numbers.")
    if calls_today(ud, today) >= DAILY_CAP:
        return 200, _say("You have reached today's call limit.")
    caller = cfg.get(K_FROM)
    if not caller:
        return 200, _say("Pick a caller ID in Settings first.")
    q = urllib.parse.urlencode({"i": identity})
    base = entry["base"]
    attrs = {
        "callerId": caller, "answerOnBridge": "true", "timeout": "30", "timeLimit": "7200",
        "action": f"{base}/dialer/twilio/dial-done?{q}", "method": "POST",
    }
    if cfg.get(K_RECORD):
        attrs.update({
            "record": "record-from-answer-dual",
            "recordingStatusCallback": f"{base}/dialer/twilio/recording?{q}",
            "recordingStatusCallbackMethod": "POST",
            "recordingStatusCallbackEvent": "completed",
        })
    _update_call(ud, params.get("CallSid"), to=to, task_id=str(params.get("TaskId", ""))[:300],
                 at=datetime.now().replace(microsecond=0).isoformat(), status="dialing",
                 caller_id=caller)
    a = " ".join(f"{k}={_xattr(v)}" for k, v in attrs.items())
    return 200, _twiml(f"<Dial {a}><Number>{_xesc(to)}</Number></Dial>")


def _checked(params, url_path, query, signature, base_dir):
    ident = (urllib.parse.parse_qs(query or "").get("i") or [""])[0]
    ud, cfg, entry = lookup(ident, base_dir)
    if not ud:
        return None
    url = entry["base"] + url_path + (f"?{query}" if query else "")
    if not valid_signature(cfg.get(K_AUTH), url, params, signature):
        return None
    return ud


def handle_dial_done(params, url_path, query, signature, base_dir=None):
    """POST /dialer/twilio/dial-done: the <Dial> finished."""
    ud = _checked(params, url_path, query, signature, base_dir)
    if not ud:
        return 403, _twiml()
    secs = params.get("DialCallDuration")
    _update_call(ud, params.get("CallSid"), status=params.get("DialCallStatus") or "completed",
                 seconds=int(secs) if str(secs or "").isdigit() else 0,
                 ended=datetime.now().replace(microsecond=0).isoformat())
    return 200, _twiml()


def handle_recording(params, url_path, query, signature, base_dir=None):
    """POST /dialer/twilio/recording: a recording is ready."""
    ud = _checked(params, url_path, query, signature, base_dir)
    if not ud:
        return 403, ""
    if params.get("RecordingStatus", "completed") == "completed":
        secs = params.get("RecordingDuration")
        _update_call(ud, params.get("CallSid"), recording_sid=params.get("RecordingSid"),
                     recording_seconds=int(secs) if str(secs or "").isdigit() else None)
    return 200, ""


# ── Browser side ─────────────────────────────────────────────────────────

# One controller per page (window.ixDial). Python re-renders the session
# after every outcome; paint() re-finds the bar by class, so the live call
# and its timer survive the re-render.
_CONTROLLER_JS = r"""
(function(){
if (window.ixDial) return;
const D = {device:null, call:null, token:null, muted:false, started:0, label:'',
           queued:null, qTimer:null, tick:null, last:''};
function q(c){ return document.querySelector('.'+c); }
function fmt(s){ s=Math.max(0,Math.floor(s)); return Math.floor(s/60)+':'+String(s%60).padStart(2,'0'); }
D.paint = function(){
  const st=q('ixd-status'), tm=q('ixd-timer'), incall=q('ixd-incall'), mute=q('ixd-mute');
  if(!st) return;
  let txt='Ready', col='';
  if (D.call) {
    const s = D.call.status();
    if (s==='open') { txt='On the call with '+D.label; col='good'; }
    else { txt='Calling '+D.label+'...'; col='warn'; }
  } else if (D.queued) { txt='Next call: '+D.queued.label; col='warn'; }
  else if (D.last) { txt=D.last; }
  st.textContent = txt; st.dataset.tone = col;
  tm.textContent = (D.call && D.call.status()==='open') ? fmt((Date.now()-D.started)/1000) : '';
  if (incall) incall.style.display = (D.call || D.queued) ? 'flex' : 'none';
  if (mute) mute.textContent = D.muted ? 'Unmute' : 'Mute';
};
D.setToken = function(t){
  D.token = t;
  if (!window.Twilio || !Twilio.Device) return;
  if (D.device) { try { D.device.updateToken(t); } catch(e){} return; }
  D.device = new Twilio.Device(t, {codecPreferences:['opus','pcmu'], closeProtection:true, logLevel:'warn'});
  D.device.on('error', e => { D.last = 'Dialer error: '+(e && e.message || e); D.paint(); });
};
D.call = null;
D.dial = async function(number, taskId, label){
  if (!D.device) { D.last='Dialer is still loading. Try again in a second.'; D.paint(); return; }
  if (D.call) return;
  D.queued = null; clearTimeout(D.qTimer);
  D.label = label || number; D.muted = false; D.last = '';
  try {
    D.call = await D.device.connect({params:{To:number, TaskId:taskId||''}});
  } catch(e) { D.last='Could not start the call: '+(e && e.message || e); D.call=null; D.paint(); return; }
  D.call.on('accept', () => { D.started = Date.now(); D.paint(); });
  const end = (why) => {
    const secs = D.started ? (Date.now()-D.started)/1000 : 0;
    D.last = why + (secs ? ' after '+fmt(secs) : '');
    D.call = null; D.started = 0; D.muted = false; D.paint();
    if (D.queued) { D.qTimer = setTimeout(() => { const n=D.queued; if(n){ D.queued=null; D.dial(n.number,n.taskId,n.label);} }, 1500); D.paint(); }
  };
  D.call.on('disconnect', () => end('Call ended'));
  D.call.on('cancel', () => end('Call cancelled'));
  D.call.on('reject', () => end('Call rejected'));
  D.call.on('error', (e) => end('Call failed: '+(e && e.message || e)));
  D.paint();
};
D.dialWhenFree = function(number, taskId, label){
  if (!D.call) { D.qTimer = setTimeout(() => D.dial(number, taskId, label), 900); D.queued={number,taskId,label}; D.paint(); return; }
  D.queued = {number, taskId, label}; D.paint();
};
D.hangup = function(){ D.queued=null; clearTimeout(D.qTimer); if (D.call) D.call.disconnect(); D.paint(); };
D.toggleMute = function(){ if(!D.call) return; D.muted=!D.muted; D.call.mute(D.muted); D.paint(); };
D.digit = function(d){ if (D.call) D.call.sendDigits(String(d)); };
D.busy = function(){ return !!D.call; };
D.tick = setInterval(D.paint, 1000);
window.ixDial = D;
})();
"""


def boot_js(token: str) -> str:
    """JS that loads the SDK once, starts the controller once, and hands
    it a fresh token. Safe to run on every render."""
    tok = json.dumps(token)
    return (
        "(async () => {"
        "if (!(window.Twilio && Twilio.Device)) {"
        "  if (!window.__ixSdk) window.__ixSdk = new Promise((res, rej) => {"
        "    const s = document.createElement('script');"
        f"    s.src = '/static/{SDK_FILE}?v=2.19.0'; s.onload = res; s.onerror = rej;"
        "    document.head.appendChild(s); });"
        "  try { await window.__ixSdk; } catch (e) { return; }"
        "}"
        + _CONTROLLER_JS.replace("\n", " ") +
        f"window.ixDial.setToken({tok}); window.ixDial.paint();"
        "})();"
    )


def dial_js(number, task_id, label, when_free=False) -> str:
    fn = "dialWhenFree" if when_free else "dial"
    return (f"window.ixDial && window.ixDial.{fn}({json.dumps(number)}, "
            f"{json.dumps(task_id)}, {json.dumps(label)});")


def render_bar(s, cfg):
    """The call bar above the person: status, timer, hang up, mute, keypad.
    Returns True when the dialer is live for this user."""
    if not ready(cfg):
        return False
    from nicegui import ui
    ff = _ff()
    C = ff.C
    tint = ff._tint
    js = ui.run_javascript
    with ui.element("div").style(
            f"display:flex;align-items:center;gap:12px;flex-wrap:wrap;"
            f"background:{C['card']};border:1px solid {C['border']};border-radius:10px;"
            f"padding:10px 14px;margin-bottom:14px;"):
        ui.label("☎").style(f"font-size:16px;color:{C['call_col']};")
        ui.label("Ready").classes("ixd-status").style(
            f"font-size:13px;font-weight:700;color:{C['text_l']};min-width:0;")
        ui.label("").classes("ixd-timer").style(
            f"font-size:13px;font-weight:700;color:{C['good']};font-variant-numeric:tabular-nums;")
        ui.label("From " + pretty_number(cfg.get(K_FROM))).style(
            f"font-size:11px;color:{C['muted']};margin-left:auto;")
        with ui.element("div").classes("ixd-incall").style(
                "display:none;gap:6px;align-items:center;flex-wrap:wrap;width:100%;"):
            btn = (f"padding:6px 12px;border-radius:7px;font-size:12px;font-weight:700;"
                   f"cursor:pointer;font-family:inherit;")
            with ui.element("button").style(
                    btn + f"background:{C['danger']};color:#fff;border:none;"
                    ).props('type="button"').on("click", lambda: js("window.ixDial && ixDial.hangup()")):
                ui.label("Hang up").style("pointer-events:none;")
            with ui.element("button").classes("ixd-mute").style(
                    btn + f"background:{tint(C['muted'], '18')};color:{C['text_l']};"
                    f"border:1px solid {C['border']};").props('type="button"').on(
                    "click", lambda: js("window.ixDial && ixDial.toggleMute()")):
                ui.label("Mute").style("pointer-events:none;")
            ui.label("Keypad").style(f"font-size:11px;color:{C['muted']};margin-left:8px;")
            for d in "123456789*0#":
                with ui.element("button").style(
                        f"width:28px;height:28px;border-radius:6px;font-size:12px;font-weight:700;"
                        f"cursor:pointer;background:{C['surface']};color:{C['text_l']};"
                        f"border:1px solid {C['border']};font-family:inherit;padding:0;"
                        ).props('type="button"').on(
                        "click", lambda _d=d: js(f"window.ixDial && ixDial.digit('{_d}')")):
                    ui.label(d).style("pointer-events:none;")
    if cfg.get(K_TRIAL):
        ui.label("Twilio trial account: you can only call numbers verified in Twilio, and "
                 "they hear a trial message first. Upgrade in Twilio to call anyone.").style(
            f"font-size:11px;color:{C['warn']};margin:-8px 0 12px;")
    try:
        js(boot_js(access_token(cfg)))
    except Exception:
        pass
    return True


# ── The Settings card ────────────────────────────────────────────────────

def _public_base() -> str:
    import os
    env = (os.getenv("DRIPDROP_PUBLIC_URL") or "").rstrip("/")
    if env:
        return env
    try:
        from nicegui import ui
        req = ui.context.client.request
        host = req.headers.get("x-forwarded-host") or req.headers.get("host") or ""
        host = host.split(",")[0].strip()
        if host and not host.startswith(("localhost", "127.")):
            return "https://" + host
        return "http://" + host
    except Exception:
        return ""


def render_card(s, rf):
    """Dialer card on Settings > Email & AI Setup (ThriveModal only)."""
    from nicegui import ui
    import asyncio
    ff = _ff()
    C = ff.C
    cfg = ff.load_config()
    info = status(cfg)
    card = (f"background:{C['card']};border:1px solid {C['border']};"
            f"border-radius:12px;padding:18px;margin-top:16px;max-width:720px;")
    small = f"font-size:12px;color:{C['muted']};line-height:1.5;"

    def _save_cfg(updates):
        c = ff.load_config()
        for k, v in updates.items():
            if v is None:
                c.pop(k, None)
            else:
                c[k] = v
        ff.save_config(c)

    with ui.element("div").style(card):
        with ui.element("div").style("display:flex;align-items:center;gap:8px;margin-bottom:4px;"):
            ui.label("Dialer").style(
                f"font-size:13px;font-weight:700;color:{C['text_l']};font-family:'Nunito',sans-serif;")
            if info["connected"]:
                ui.label("CONNECTED").style(
                    f"font-size:10px;font-weight:800;color:{C['good']};"
                    f"background:{ff._tint(C['good'], '20')};padding:3px 9px;"
                    f"border-radius:99px;letter-spacing:0.6px;")
        ui.label("Call from the browser in the My Day calling session, with a headset. "
                 "Calls run through your own Twilio account, about 2 cents a minute in the US.").style(
            small + "margin-bottom:10px;")

        if not info["connected"]:
            ui.label("In Twilio (console.twilio.com), copy the Account SID and Auth Token from "
                     "Account Info. Buy a local number there or verify your cell so people "
                     "see a real caller ID.").style(small + "margin-bottom:8px;")
            sid_in = ui.input("Account SID").props("dense outlined").classes("fd-input").style(
                "width:100%;max-width:420px;")
            tok_in = ui.input("Auth Token", password=True, password_toggle_button=True).props(
                "dense outlined").classes("fd-input").style("width:100%;max-width:420px;margin-top:6px;")

            async def _connect():
                base = _public_base()
                ud = ff._user_dir()
                c0 = ff.load_config()
                ui.notify("Connecting to Twilio...")
                res = await asyncio.to_thread(connect, ud, sid_in.value, tok_in.value, base,
                                              c0, _save_cfg)
                if res.get("ok"):
                    msg = "Dialer connected."
                    if not res.get("numbers"):
                        msg += " Add a number in Twilio, then reconnect to pick a caller ID."
                    ui.notify(msg, type="positive")
                    rf()
                else:
                    ui.notify(res.get("error") or "Could not connect.", type="negative")
            with ui.element("button").classes("fd-pb").style(
                    "padding:8px 16px;font-size:12px;margin-top:10px;").on("click", _connect):
                ui.label("Connect Twilio")
            return

        nums = cfg.get(K_NUMBERS) or []
        if nums:
            opts = {n["number"]: f"{pretty_number(n['number'])}"
                    + (f"  {n['label']}" if n.get("label") and n["label"] != n["number"] else "")
                    + ("  (verified)" if n.get("kind") == "verified" else "")
                    for n in nums}

            def _pick(e):
                _save_cfg({K_FROM: e.value})
                ui.notify("Caller ID saved.")
            ui.select(opts, value=cfg.get(K_FROM) if cfg.get(K_FROM) in opts else None,
                      label="Caller ID people see", on_change=_pick).props(
                "dense outlined").style("width:100%;max-width:420px;")
        else:
            ui.label("This Twilio account has no number yet. Buy one or verify your cell in "
                     "Twilio, then press Refresh numbers.").style(f"font-size:12px;color:{C['warn']};")
        if info["trial"]:
            ui.label("Trial account: only numbers verified in Twilio can be called.").style(
                f"font-size:12px;color:{C['warn']};margin-top:6px;")

        def _rec(e):
            _save_cfg({K_RECORD: bool(e.value) or None})
        ui.switch("Record calls", value=info["record"], on_change=_rec).props("dense").style(
            "font-size:12px;margin-top:8px;")
        ui.label("Some states require everyone on the call to agree to a recording. "
                 "If you turn this on, tell people at the start of the call.").style(small)

        async def _refresh():
            c0 = ff.load_config()
            res = await asyncio.to_thread(connect, ff._user_dir(), c0.get(K_SID), c0.get(K_AUTH),
                                          c0.get(K_BASE) or _public_base(), c0, _save_cfg)
            ui.notify("Numbers refreshed." if res.get("ok") else res.get("error"),
                      type="positive" if res.get("ok") else "negative")
            rf()

        async def _disconnect():
            c0 = ff.load_config()
            await asyncio.to_thread(disconnect, ff._user_dir(), c0, _save_cfg)
            ui.notify("Dialer disconnected.")
            rf()
        with ui.element("div").style("display:flex;gap:8px;margin-top:12px;"):
            with ui.element("button").classes("fd-gb").style(
                    "padding:7px 14px;font-size:12px;").on("click", _refresh):
                ui.label("Refresh numbers")
            with ui.element("button").classes("fd-gb").style(
                    "padding:7px 14px;font-size:12px;").on("click", _disconnect):
                ui.label("Disconnect")
