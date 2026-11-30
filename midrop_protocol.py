#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
midrop_protocol.py — 小米妙传/互传 云端文件协议（可移植实现）

目标设备：PC / ESP32 / 任意能发 HTTPS 的设备
不依赖 HyperConnect UI / Electron IPC。

协议链（已实测 2026-09-30）:
  ① 鉴权   passport serviceLogin?sid=miclaw → serviceToken
  ② 上传   POST api.miclaw.xiaomi.net/osbot/attachment/im-files/v1/request-upload
           PUT  <uploadUrl>                    (FDS 签名 URL, body=原始字节)
           GET  .../request-download           → downloadUrl
  ③ 通知   A2A file.transfer (MiTalk/Lyra) 或 业务侧自行推送 downloadUrl

端点对齐 electron-main.js:
  s5r() request-upload   `${apiBase}/osbot/attachment/im-files/v1/request-upload?fileName=&size=`
  a5r() FDS PUT          body=file stream, Content-Length 必填, 响应体=uploadRetInfo
  hLe() request-download `?objectName=&uploadRetInfo=`
  鉴权 Cookie: serviceToken=<sid=miclaw>; cUserId=; userId=

用法:
  python midrop_protocol.py --upload 文件.png
  python midrop_protocol.py --upload 文件.png --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME = os.path.join(HERE, ".runtime")

API_BASE = "https://api.miclaw.xiaomi.net"
IM_FILES = f"{API_BASE}/osbot/attachment/im-files/v1"
UA = "Hyperconnect/2.0.2.524"


def load_auth() -> dict:
    """优先取 refreshAt 较新的凭证（mi_auth --refresh 写 mi_auth.json）。

    2026-10-09 实测修正：agent/MiTalk 链路用 sid=miclaw，
    必须用 miclaw_auth.json 的 serviceToken（200 有效）；
    mi_auth 虽 refreshAt 新但常 401。miclaw 固定优先。
    """
    cands = []
    for fn in ("miclaw_auth.json", "mi_auth.json"):
        p = os.path.join(RUNTIME, fn)
        if os.path.exists(p):
            cands.append((fn, p))
    if not cands:
        raise FileNotFoundError("no auth under .runtime/")
    best, best_ts, best_fn = None, -1, None
    for fn, p in cands:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        ts = int(d.get("refreshAt") or d.get("loginAt") or 0)
        # miclaw = miclaw_auth.json 固定优先（其 serviceToken 对 miclaw 会话有效）
        if fn.startswith("miclaw") and (d.get("serviceToken") or d.get("token")):
            best, best_ts, best_fn = d, ts, fn
            break
        if ts >= best_ts:
            best, best_ts, best_fn = d, ts, fn
    return best


def _cookie(auth: dict) -> str:
    tok = auth.get("serviceToken") or auth.get("token") or ""
    # sid=miclaw 会话除 serviceToken 外还需 phase2 下发的 miclaw_slh/miclaw_ph，
    # 缺这两个时 api.miclaw.xiaomi.net 一律 401（WWW-Authenticate: Basic realm="default"）。
    return "; ".join(x for x in [
        f"serviceToken={tok}" if tok else "",
        f"miclaw_slh={auth['miclaw_slh']}" if auth.get("miclaw_slh") else "",
        f"miclaw_ph={auth['miclaw_ph']}" if auth.get("miclaw_ph") else "",
        f"cUserId={auth.get('cUserId','')}" if auth.get("cUserId") else "",
        f"userId={auth.get('userId','')}" if auth.get("userId") else "",
    ] if x)


def _req(method: str, url: str, auth: dict, body: Optional[bytes] = None,
         headers: Optional[Dict[str, str]] = None,
         timeout: int = 60) -> tuple:
    h = {
        "User-Agent": UA,
        "Cookie": _cookie(auth),
        "Accept": "*/*",
        "Connection": "close",
    }
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def request_upload(auth: dict, file_name: str, size: int) -> Dict[str, str]:
    """POST request-upload → {objectName, uploadUrl}"""
    url = (f"{IM_FILES}/request-upload"
           f"?fileName={urllib.parse.quote(file_name)}&size={size}")
    st, body, _ = _req("POST", url, auth)
    j = json.loads(body.decode("utf-8", "replace"))
    if j.get("code") != 0 or not (j.get("data") or {}).get("uploadUrl"):
        raise RuntimeError(f"request-upload failed: {st} {j}")
    return j["data"]


def fds_put(auth: dict, upload_url: str, data: bytes) -> str:
    """PUT 原始字节到 FDS 签名 URL → uploadRetInfo 字符串"""
    st, body, _ = _req(
        "PUT", upload_url, auth, body=data,
        headers={"Content-Type": "", "Content-Length": str(len(data))},
        timeout=120)
    if st != 200:
        raise RuntimeError(f"FDS PUT failed: {st} {body[:200]!r}")
    return body.decode("utf-8", "replace")


def request_download(auth: dict, object_name: str,
                     upload_ret_info: str) -> str:
    """GET request-download → downloadUrl"""
    url = (f"{IM_FILES}/request-download"
           f"?objectName={urllib.parse.quote(object_name)}"
           f"&uploadRetInfo={urllib.parse.quote(upload_ret_info)}")
    st, body, _ = _req("GET", url, auth)
    j = json.loads(body.decode("utf-8", "replace"))
    if j.get("code") != 0:
        raise RuntimeError(f"request-download failed: {st} {j}")
    du = (j.get("data") or {}).get("downloadUrl")
    if not du:
        raise RuntimeError(f"no downloadUrl: {j}")
    return du


# ──────────────────────────────────────────────────────────────
# osbot 用户/客户端面（免费只读；与 im-files 同鉴权 cookie）
# ──────────────────────────────────────────────────────────────
OSBOT_API = f"{API_BASE}/osbot/api"


def check_whitelist(auth: Optional[dict] = None,
                    biz_id: str = "xiaoai_pc",
                    feature_id: str = "common") -> Dict[str, Any]:
    """POST /osbot/api/user/v2/check-whitelist  白名单校验（免费只读）

    源: osbot user API（PC 端 HyperConnect/小爱 PC 同 cookie）
    body: {"bizId": "<biz>", "featureId": "<feature>"}
    → 200 {"mid":"2287884510","deviceModel":""}
    ★ 多种 bizId/featureId 组合均通（xiaoai_pc/common·websearch·im、miclaw、osbot）
    ★ GET → 405 Method not allowed
    ★ 不烧会员额度；cookie 缺 _ph/_slh 也不影响本端点
    """
    auth = auth or load_auth()
    body = json.dumps({"bizId": biz_id or "xiaoai_pc",
                       "featureId": feature_id or "common"},
                      ensure_ascii=False).encode("utf-8")
    st, raw, _ = _req(
        "POST", f"{OSBOT_API}/user/v2/check-whitelist", auth, body=body,
        headers={"Content-Type": "application/json"}, timeout=15)
    try:
        js = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        js = {"_raw": raw[:400].decode("utf-8", "replace")}
    return {"_http": st, "body": js}


def user_control(auth: Optional[dict] = None) -> Dict[str, Any]:
    """GET /osbot/api/client/v2/user/control  用户控制开关（免费只读）

    → 200 {}（schema 宽松空壳；服务端当前无下发字段）
    ★ POST/PUT → 405 Method not allowed
    """
    auth = auth or load_auth()
    st, raw, _ = _req("GET", f"{OSBOT_API}/client/v2/user/control", auth,
                      timeout=15)
    try:
        js = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        js = {"_raw": raw[:400].decode("utf-8", "replace")}
    return {"_http": st, "body": js}


def device_info(auth: Optional[dict] = None,
                locale: str = "zh_CN") -> Dict[str, Any]:
    """GET /osbot/api/user/v2/logged-in/device-info?locale=  设备信息（边界）

    → 400 {"message":"unknown device"}（差设备注册；deviceId/did/deviceModel 头/参均不认）
    记边界，MCP 层只回状态码+message。
    """
    auth = auth or load_auth()
    url = f"{OSBOT_API}/user/v2/logged-in/device-info?locale={urllib.parse.quote(locale)}"
    st, raw, _ = _req("GET", url, auth, timeout=15)
    try:
        js = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        js = {"_raw": raw[:400].decode("utf-8", "replace")}
    return {"_http": st, "body": js}


OSBOT_PC = f"{API_BASE}/osbot/pc"


def trace_token_status(auth: Optional[dict] = None,
                       biz_id: str = "xiaoai_pc",
                       feature_id: str = "common") -> Dict[str, Any]:
    """GET /osbot/pc/trace/v2/token/refresh?bizId=&featureId=&isFirstQuery=false
    Hera/trace JWT 刷新（PC 免费面，2026-10-27 asar main.js 钉死）。

    → 200 {code:0, data:{expires_at, jwt_token, app_id}, message:"OK"}
    ★ 只回安全字段（expires_at / app_id / token_len / token_head），**jwt_token 不外传**。
    ★ POST → 400 {code:405} Method not allowed（只 GET）。
    用途：探测 PC Hera trace 通道存活与 app_id 绑定（非会员额度）。
    """
    auth = auth or load_auth()
    q = (f"?bizId={urllib.parse.quote(biz_id or 'xiaoai_pc')}"
         f"&featureId={urllib.parse.quote(feature_id or 'common')}"
         f"&isFirstQuery=false")
    st, raw, _ = _req("GET", f"{OSBOT_PC}/trace/v2/token/refresh{q}", auth,
                      timeout=15)
    try:
        js = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return {"_http": st, "body": {"_raw": raw[:400].decode("utf-8", "replace")}}
    data = js.get("data") or {}
    jwt = str(data.get("jwt_token") or "")
    return {
        "_http": st,
        "code": js.get("code"),
        "message": js.get("message"),
        "app_id": data.get("app_id"),
        "expires_at": data.get("expires_at"),
        "token_len": len(jwt),
        "token_head": jwt[:18] + "..." if len(jwt) > 18 else jwt,
        "has_token": bool(jwt),
        "source": "GET /osbot/pc/trace/v2/token/refresh",
    }


def upload_file(path: str, auth: Optional[dict] = None) -> Dict[str, Any]:
    """完整上传链。返回 {fileName, size, objectName, uploadRetInfo, downloadUrl}"""
    auth = auth or load_auth()
    data = open(path, "rb").read()
    name = os.path.basename(path)
    size = len(data)
    up = request_upload(auth, name, size)
    ret = fds_put(auth, up["uploadUrl"], data)
    du = request_download(auth, up["objectName"], ret)
    return {
        "fileName": name,
        "size": size,
        "sha256_head": hashlib.sha256(data[:4096]).hexdigest()[:16],
        "objectName": up["objectName"],
        "uploadRetInfo": ret,
        "downloadUrl": du,
    }


# ──────────────────────────────────────────────────────────────
# A2A file.transfer 消息（通知侧，供 MiTalk/Lyra 传输）
# ──────────────────────────────────────────────────────────────
FILE_TRANSFER_METHOD = "file.transfer"
FILE_TRANSFER_PHASES = (
    "notify", "notify-ack", "uploading", "uploaded",
    "downloading", "downloaded", "completed", "cancelled",
    "cleanup-completed", "error",
)


def _msg_id() -> str:
    """$j() = msg-${Date.now()}-${random36.slice(2,8)}"""
    import random
    import time
    tail = "".join(random.choices("abcdefghijklmnopqrstuvwxyz0123456789", k=6))
    return f"msg-{int(time.time() * 1000)}-{tail}"


def _meta(extra: dict | None = None) -> dict:
    """QEe(e) = {sendAt: ISO, ...e}；Oj 筛 pulledByRemoteControl/originSessionId/originMessageId"""
    from datetime import datetime, timezone
    out = {"sendAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"}
    if extra:
        for k in ("pulledByRemoteControl", "originSessionId", "originMessageId"):
            if extra.get(k):
                out[k] = extra[k]
        for k in ("taskResultKind", "taskResultError"):
            if k in extra:
                out[k] = extra[k]
    return out


def _ok(data: dict) -> dict:
    """bEe(e) = {code:0, error_message:"", data:e}"""
    return {"code": 0, "error_message": "", "data": data}


def build_file_transfer_notify(task_id: str, context_id: str, files: list,
                               meta: dict | None = None) -> dict:
    """镜像 bTt()：phase=notify，role=user，synccall（无 isResult）"""
    msg_id = _msg_id()
    return {
        "kind": "rpc/synccall",
        "message": {
            "kind": "message",
            "role": "user",
            "parts": [],
            "messageId": msg_id,
            "contextId": context_id,
            "metadata": _meta(meta),
            "taskId": task_id,
        },
        "rpccallMethod": FILE_TRANSFER_METHOD,
        "rpccallParams": {"phase": "notify", "files": files},
    }


def build_file_transfer_notify_ack(task_id: str, context_id: str,
                                   origin_message_id: str,
                                   accepted: bool = True) -> dict:
    """镜像 Wci()/IEe()：phase=notify-ack，role=agent，rpc/synccall + isResult:true"""
    msg_id = _msg_id()
    return {
        "kind": "rpc/synccall",
        "message": {
            "kind": "message",
            "role": "agent",
            "parts": [],
            "messageId": msg_id,
            "contextId": context_id,
            "metadata": _meta(),
            "taskId": task_id,
        },
        "rpccallMethod": FILE_TRANSFER_METHOD,
        "rpccallParams": {
            "result": _ok({"phase": "notify-ack", "accepted": bool(accepted)}),
        },
        "originMessageId": origin_message_id,
        "isResult": True,
    }


def build_file_transfer_phase(task_id: str, context_id: str, phase: str,
                              params: dict | None = None,
                              meta: dict | None = None) -> dict:
    """镜像 IS()：通用 rpc/call phase 信封（uploading/uploaded/downloading/...）"""
    if phase not in FILE_TRANSFER_PHASES:
        raise ValueError(f"phase must be one of {FILE_TRANSFER_PHASES}, got {phase!r}")
    msg_id = _msg_id()
    payload = dict(params or {})
    payload["phase"] = phase
    return {
        "kind": "rpc/call",
        "message": {
            "kind": "message",
            "role": "agent",
            "parts": [],
            "messageId": msg_id,
            "taskId": task_id,
            "contextId": context_id,
            "metadata": _meta(meta),
        },
        "rpccallMethod": FILE_TRANSFER_METHOD,
        "rpccallParams": payload,
    }


def build_file_transfer_uploading(task_id: str, context_id: str,
                                  progress: list, files: list | None = None,
                                  meta: dict | None = None) -> dict:
    """镜像 kTt()：phase=uploading, progress:[{name,percent,bytesTransferred}]"""
    p: dict = {"progress": progress}
    if files is not None:
        p["files"] = files
    return build_file_transfer_phase(task_id, context_id, "uploading", p, meta)


def build_file_transfer_uploaded(task_id: str, context_id: str,
                                 files: list | None = None,
                                 meta: dict | None = None) -> dict:
    """镜像 Uci()：phase=uploaded（files 可选，含 cloudUrl 时由调用方塞入）"""
    p: dict = {}
    if files is not None:
        p["files"] = files
    return build_file_transfer_phase(task_id, context_id, "uploaded", p, meta)


def build_file_transfer_downloading(task_id: str, context_id: str,
                                    progress: list, files: list | None = None) -> dict:
    """镜像 RTt()：phase=downloading"""
    p: dict = {"progress": progress}
    if files is not None:
        p["files"] = files
    return build_file_transfer_phase(task_id, context_id, "downloading", p)


def build_file_transfer_downloaded(task_id: str, context_id: str,
                                   progress: list | None = None,
                                   files: list | None = None) -> dict:
    """phase=downloaded（进度 100% 收尾帧）"""
    p: dict = {}
    if progress is not None:
        p["progress"] = progress
    if files is not None:
        p["files"] = files
    return build_file_transfer_phase(task_id, context_id, "downloaded", p)


def build_file_transfer_completed(task_id: str, context_id: str,
                                  kind: str, files: list | None = None,
                                  error: dict | None = None,
                                  output: dict | None = None) -> dict:
    """镜像 xj()：phase=completed；meta 透传 taskResultKind/taskResultError"""
    p: dict = {"kind": kind}
    if files is not None:
        p["files"] = files
    if error is not None:
        p["error"] = error
    if output is not None:
        p["output"] = output
    meta: dict = {"taskResultKind": kind}
    if error is not None:
        meta["taskResultError"] = error
    return build_file_transfer_phase(task_id, context_id, "completed", p, meta)


def _bt_paths(file_paths: list) -> list:
    """BTt(paths) = [{path, name}]"""
    out = []
    for t in file_paths:
        norm = str(t).replace("\\", "/")
        name = [x for x in norm.split("/") if x]
        out.append({"path": t, "name": name[-1] if name else t})
    return out


def build_file_transfer_cancelled(task_id: str, context_id: str,
                                  file_paths: list) -> dict:
    """镜像 Lj()：phase=cancelled；files=BTt(path[]) → {path,name}"""
    return build_file_transfer_phase(task_id, context_id, "cancelled",
                                     {"files": _bt_paths(file_paths)})


def build_file_transfer_cleanup(task_id: str, context_id: str,
                                file_paths: list) -> dict:
    """镜像 Hci()：phase=cleanup-completed"""
    return build_file_transfer_phase(task_id, context_id, "cleanup-completed",
                                     {"files": _bt_paths(file_paths)})


def build_file_transfer_error(task_id: str, context_id: str, error: dict,
                              meta: dict | None = None) -> dict:
    """镜像 PR()：phase=error"""
    return build_file_transfer_phase(task_id, context_id, "error", {"error": error}, meta)



def build_mitalk_image_msg(mid: str, device_id: str, target_device_id: str,
                           file_name: str, cloud_url: str, size: int,
                           md5: str = "", mime: str = "image/png") -> dict:
    """MiTalk Image 消息（chatSendMsg），from=to=自身 mid，目标在 message_config"""
    return {
        "from": mid,
        "to": mid,
        "msg_type": "Image",
        "msg_body": "",
        "msg_ext": {
            "mimeType": mime,
            "url": cloud_url,
            "width": 0,
            "height": 0,
            "size": size,
            "is_original": True,
            "md5": md5 or "",
            "file_name": file_name,
            "biz_ext": {},
            "message_config": {
                "from_device_id": device_id,
                "to_device_id_list": [target_device_id],
            },
        },
        "cid": 0,
        "resend": False,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Xiaomi midrop cloud file protocol")
    ap.add_argument("--upload", metavar="FILE")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not args.upload:
        ap.print_help()
        return 0
    r = upload_file(args.upload)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(f"OK {r['fileName']} {r['size']}B")
        print(f"  objectName  = {r['objectName']}")
        print(f"  downloadUrl = {r['downloadUrl']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
