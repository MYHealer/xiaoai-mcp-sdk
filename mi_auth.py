# -*- coding: utf-8 -*-
"""Xiaomi account login helper (SID=miclaw) with automatic token refresh.

This module performs the standard Xiaomi QR login and stores credentials locally
under ``.runtime/miclaw_auth.json``. Nothing is hardcoded: tokens, user ids and
device identifiers are obtained at runtime from the account service or derived
from the local machine.

Usage::

    python mi_auth.py                # QR login with Mi Home / Xiaomi app
    python mi_auth.py --refresh      # force passToken -> serviceToken refresh
    python mi_auth.py --status       # show credential state (never prints tokens)
    python mi_auth.py --ensure       # refresh only if expired

Signing/authentication flow (sid=miclaw):

1. ``/longPolling/loginUrl`` -> QR login URL + long-polling URL.
2. Long poll -> ``passToken`` + ``ssecurity`` + ``userId`` + ``location``.
3. Follow ``location`` -> ``serviceToken`` cookie.
4. ``/pass/serviceLogin`` (passToken cookie) -> nonce + location + ssecurity.
5. ``clientSign = base64(SHA1("nonce=<nonce>&<ssecurity>"))`` -> new serviceToken.

Personal study / research only. See LICENSE.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, ".runtime")
AUTH_FILE = os.path.join(RUNTIME, "miclaw_auth.json")

ACCOUNT_HOST = "https://account.xiaomi.com"
SID = "miclaw"  # passport sid for miclaw / agent-api / statusapi

# serviceToken TTL. ~24h observed; refresh 4h early.
TOKEN_TTL = 20 * 3600

PC_UA = ("APP/Xiaomi miclaw APPV/0.0.1-beta.114+a3e3203f "
         "Chrome/144.0.7559.111")


# ── credential I/O ────────────────────────────────────────────────
def load_auth() -> Dict[str, Any]:
    """Load credentials from the local runtime file (empty dict if absent)."""
    if not os.path.exists(AUTH_FILE):
        return {}
    try:
        with open(AUTH_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_auth(data: Dict[str, Any]) -> None:
    """Persist credentials with 0600-equivalent permissions where possible."""
    os.makedirs(RUNTIME, exist_ok=True)
    with open(AUTH_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    try:
        os.chmod(AUTH_FILE, 0o600)
    except Exception:
        pass


# ── HTTP helpers ──────────────────────────────────────────────────
def _http_get(url: str, cookie: Optional[str] = None,
              timeout: int = 30) -> Tuple[int, str, Any]:
    hdrs = {"User-Agent": PC_UA, "Accept": "*/*"}
    if cookie:
        hdrs["Cookie"] = cookie
    req = urllib.request.Request(url, headers=hdrs, method="GET")

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **kw):
            return None

    op = urllib.request.build_opener(NoRedirect)
    try:
        with op.open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), e.headers
    except Exception as e:
        return 0, f"<{type(e).__name__}: {e}>", {}


def _strip(s: str) -> str:
    return s.split("&&&START&&&", 1)[-1] if "&&&START&&&" in s else s


def _cookies(headers) -> Dict[str, str]:
    out: Dict[str, str] = {}
    try:
        raw = headers.get_all("Set-Cookie") or []
    except Exception:
        raw = []
    for item in raw:
        head = item.split(";")[0].strip()
        if "=" in head:
            k, v = head.split("=", 1)
            out[k.strip()] = v.strip()
    return out


# ── device id (runtime-derived, never hardcoded) ──────────────────
def _machine_id() -> str:
    import subprocess
    for cmd in (
        ["wmic", "bios", "get", "serialnumber"],
        ["powershell", "-NoProfile", "-Command",
         "(Get-CimInstance -ClassName Win32_BIOS).SerialNumber"],
    ):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 errors="replace", timeout=20).stdout
            for ln in out.splitlines():
                ln = ln.strip()
                if ln and not re.match(r"^serialnumber$", ln, re.I):
                    return ln
        except Exception:
            continue
    return ""


def _get_device_id() -> str:
    """Return a stable local device id; override with XIAOMI_DEVICE_ID."""
    override = os.environ.get("XIAOMI_DEVICE_ID", "").strip()
    if override:
        return override
    mid = _machine_id()
    if not mid or len(mid) < 4:
        return "pc_probe"
    return "pc_" + hashlib.md5(mid.encode("utf-8")).hexdigest()


def _udevid(uid: str, devid: str) -> str:
    """miclaw uDevId recipe: sha1("<uid>_<deviceId>"), base64, no padding."""
    return base64.b64encode(
        hashlib.sha1(f"{uid}_{devid}".encode()).digest()
    ).decode().rstrip("=")


# ── QR login ──────────────────────────────────────────────────────
def login_qr(timeout: int = 300) -> Optional[Dict[str, Any]]:
    """Print a QR URL, wait for scan, persist credentials. Returns auth dict."""
    params = {
        "_qrsize": "480",
        "qs": urllib.parse.quote(f"?sid={SID}&_json=true"),
        "callback": "",
        "_hasLogo": "false", "sid": SID, "serviceParam": "",
        "_locale": "zh_CN", "_dc": str(int(time.time() * 1000)),
    }
    url = f"{ACCOUNT_HOST}/longPolling/loginUrl?" + \
          "&".join(f"{k}={v}" for k, v in params.items())
    print("[login] getting login URL...")
    st, body, _ = _http_get(url, timeout=15)
    if st != 200:
        print(f"[login] FAIL: HTTP {st}")
        return None
    parsed = json.loads(_strip(body))
    login_url = parsed.get("loginUrl", "")
    lp_url = parsed.get("lp", "")
    if not login_url or not lp_url:
        print("[login] FAIL: no loginUrl/lp")
        return None

    print("\n[login] Open this link on your phone and scan the QR code "
          "with the Mi Home / Xiaomi app:")
    print(f"  {login_url}\n")
    print(f"[login] Waiting for scan ({timeout}s timeout)...")
    st2, body2, hdrs2 = _http_get(lp_url, timeout=timeout)
    if st2 != 200:
        print(f"[login] FAIL: HTTP {st2}")
        return None

    data = json.loads(_strip(body2))
    pt = data.get("passToken", "")
    ssec = data.get("ssecurity", "")
    uid = str(data.get("userId", ""))
    loc = data.get("location", "")
    cid = data.get("cUserId", "")
    if not pt or not ssec or not uid:
        print("[login] FAIL: incomplete data")
        return None
    print(f"[login] OK passToken len={len(pt)} ssecurity len={len(ssec)}")

    stok = ""
    sc = {}
    if loc:
        _, _, hdrs3 = _http_get(loc.replace("\\/", "/"), timeout=15)
        sc = _cookies(hdrs3)
        stok = sc.get("serviceToken", "") or sc.get(f"{SID}_serviceToken", "")
        if not cid:
            cid = sc.get("cUserId", "")
    if not stok:
        stok = pt
    print(f"[login] OK serviceToken len={len(stok)}")

    # sid=miclaw session cookies: api.miclaw.xiaomi.net needs these in addition
    # to serviceToken; without them the im-files / file-transfer surface returns 401.
    slh = sc.get("miclaw_slh", "")
    ph = sc.get("miclaw_ph", "")
    auth = {
        "passToken": pt, "ssecurity": ssec, "userId": uid,
        "cUserId": cid, "serviceToken": stok, "deviceId": _get_device_id(),
        "loginAt": int(time.time()), "refreshAt": int(time.time()),
        "miclaw_slh": slh, "miclaw_ph": ph,
    }
    save_auth(auth)
    print(f"[login] Saved to {AUTH_FILE}")
    return auth


# ── passToken -> serviceToken refresh ─────────────────────────────
def refresh_token(auth: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if auth is None:
        auth = load_auth()
    pt = auth.get("passToken", "")
    uid = str(auth.get("userId", ""))
    cid = auth.get("cUserId", "")
    devid = auth.get("deviceId", "") or _get_device_id()
    if not pt or not uid:
        print("[refresh] FAIL: missing passToken/userId, need QR login")
        return None

    cookie = "; ".join([
        f"passToken={pt}", f"userId={uid}", f"cUserId={cid}",
        f"deviceId={devid}", f"uDevId={_udevid(uid, devid)}",
        "uLocale=zh_CN", "pass_ua=pc",
    ])
    url1 = (f"{ACCOUNT_HOST}/pass/serviceLogin"
            f"?_locale=zh_CN&_snsNone=true&sid={SID}&_json=true")
    print("[refresh] Phase1: serviceLogin...")
    st1, body1, hdrs1 = _http_get(url1, cookie=cookie, timeout=30)
    if st1 != 200:
        print(f"[refresh] FAIL: Phase1 HTTP {st1}")
        return None
    try:
        j1 = json.loads(_strip(body1))
    except Exception as e:
        print(f"[refresh] FAIL: Phase1 JSON: {e}")
        return None
    if j1.get("code", -1) != 0:
        print(f"[refresh] FAIL: Phase1 code={j1.get('code')}")
        return None

    loc = j1.get("location", "")
    ssec = j1.get("ssecurity", "") or auth.get("ssecurity", "")
    nonce = str(j1.get("nonce", ""))
    sc1 = _cookies(hdrs1)
    new_cid = sc1.get("cUserId", "") or j1.get("cUserId", "") or cid

    raw = f"nonce={nonce}" + (f"&{ssec}" if ssec else "")
    cs = base64.b64encode(hashlib.sha1(raw.encode()).digest()).decode()
    sep = "&" if "?" in loc else "?"
    url2 = f"{loc}{sep}clientSign={urllib.parse.quote(cs, safe='')}"
    print("[refresh] Phase2: get serviceToken...")
    st2, _, hdrs2 = _http_get(url2, timeout=30)
    if st2 != 200:
        print(f"[refresh] FAIL: Phase2 HTTP {st2}")
        return None
    sc2 = _cookies(hdrs2)
    new_tok = sc2.get("serviceToken") or sc2.get(f"{SID}_serviceToken")
    if not new_tok:
        print("[refresh] FAIL: no serviceToken in Phase2")
        return None

    auth.update({
        "serviceToken": new_tok, "ssecurity": ssec,
        "cUserId": new_cid, "deviceId": devid, "refreshAt": int(time.time()),
        "miclaw_slh": sc2.get("miclaw_slh", ""),
        "miclaw_ph": sc2.get("miclaw_ph", ""),
    })
    save_auth(auth)
    print("[refresh] Credentials saved")
    return auth


# ── auto refresh ──────────────────────────────────────────────────
def is_token_valid(auth: Dict[str, Any]) -> bool:
    ra = auth.get("refreshAt", 0)
    return bool(ra) and (time.time() - ra) < TOKEN_TTL


def get_credentials() -> Optional[Dict[str, str]]:
    """Return valid credentials; auto-refresh when expired."""
    auth = load_auth()
    if not auth.get("serviceToken"):
        print("[auth] no credentials, need QR login")
        return None
    if not is_token_valid(auth):
        print("[auth] token expired, refreshing...")
        auth = refresh_token(auth)
        if not auth:
            return None
    return {
        "token": auth["serviceToken"], "ssecurity": auth.get("ssecurity", ""),
        "userId": auth.get("userId", ""), "cUserId": auth.get("cUserId", ""),
    }


def ensure_valid() -> bool:
    return get_credentials() is not None


# ── CLI ───────────────────────────────────────────────────────────
def _status() -> None:
    auth = load_auth()
    if not auth:
        print("No credentials. Run: python mi_auth.py")
        return
    for k in ("userId", "cUserId", "deviceId"):
        print(f"{k:14s} {auth.get(k, '')}")
    st = auth.get("serviceToken", "")
    pt = auth.get("passToken", "")
    print(f"{'serviceToken':14s} {'set len=' + str(len(st)) if st else '(empty)'}")
    print(f"{'passToken':14s} {'set len=' + str(len(pt)) if pt else '(empty)'}")
    print(f"{'ssecurity':14s} {'set' if auth.get('ssecurity') else '(empty)'}")
    for k in ("miclaw_slh", "miclaw_ph"):
        v = auth.get(k, "")
        print(f"{k:14s} {'set len=' + str(len(v)) if v else '(empty)'}")
    for k in ("loginAt", "refreshAt"):
        ts = auth.get(k, 0)
        if ts:
            age = (time.time() - ts) / 3600
            print(f"{k:14s} {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ts))} ({age:.1f}h ago)")
    print(f"{'status':14s} {'valid' if is_token_valid(auth) else 'EXPIRED'}")


def main() -> int:
    a = sys.argv[1:]
    if "--status" in a:
        _status()
        return 0
    if "--refresh" in a:
        return 0 if refresh_token() else 1
    if "--ensure" in a:
        ok = ensure_valid()
        print(f"credentials {'valid' if ok else 'INVALID'}")
        return 0 if ok else 1
    return 0 if login_qr() else 1


if __name__ == "__main__":
    sys.exit(main())
