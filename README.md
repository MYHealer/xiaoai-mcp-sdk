# Xiaoai Private API MCP SDK

[![License: personal study only](LICENSE)](LICENSE)

A small, read-first [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server for Xiaomi's **miclaw agent-api** — the HTTP surface behind "超级小爱" on PC. It lets an MCP client read membership state, browse preset agents, replay earlier sessions and start a new agent conversation, using **your own account** with credentials obtained by QR-code login at runtime.

> **Personal / research project only. Not affiliated with or endorsed by Xiaomi. Commercial use is prohibited.** Use it only with an account you own. You accept all risks and responsibilities.

The documentation layout is inspired by [python-miio](https://github.com/rytilahti/python-miio). Despite the similar audience, this is **not an IoT device-control library**: it does not control smart-home devices or phones.

## Table of contents

- [What this is, and what it is not](#what-this-is-and-what-it-is-not)
- [Installation](#installation)
- [Authentication (QR login)](#authentication-qr-login)
- [Quick start](#quick-start)
- [Tools](#tools)
  - [`xiaoai_user_v2_status`](#xiaoai_user_v2_status)
  - [`xiaoai_agent_catalog`](#xiaoai_agent_catalog)
  - [`xiaoai_agent_sessions`](#xiaoai_agent_sessions)
  - [`xiaoai_cloud_ask`](#xiaoai_cloud_ask)
- [How it works](#how-it-works)
- [Security](#security)
- [Testing](#testing)
- [Troubleshooting](#troubleshooting)
- [Contributing](#contributing)
- [License](#license)
- [Related projects](#related-projects)
- [中文说明](#中文说明)

## What this is, and what it is not

**It is:**

- Four MCP tools, all backed by a single cookie-authenticated HTTP client.
- Three free, read-only tools (status, agent catalog, session replay) and one conversation tool that **may consume membership credit**.
- Runtime-only credentials: no token, cookie, user id, device id or user path is embedded in the source.
- A standard-library client; only the MCP server entry point needs the `mcp` package.

**It is not:**

- An official Xiaomi SDK, and not a replacement for the Xiaomi app.
- A phone-control or smart-home-control bridge: GroupTask phone commands, MiIoT writes, file upload/download and TEE/nonce signing are intentionally absent.
- A credential store for other people's accounts.

If you need to control appliances, use [python-miio](https://github.com/rytilahti/python-miio) or [Home Assistant](https://www.home-assistant.io/).

## Installation

Python 3.9 or newer is required. The client modules (`mi_auth.py`, `xiaoai_auth.py`, `xiaoai_client.py`) use only the standard library; `server.py` needs the `mcp` package.

```bash
git clone https://github.com/MYHealer/xiaoai-mcp-sdk.git
cd xiaoai-mcp-sdk
python -m pip install mcp
```

No account data is needed to install or to run the offline self-test.

## Authentication (QR login)

All credentials come from a one-time QR login with your own Mi Home / Xiaomi account. Nothing is copied from a browser or hardcoded.

```bash
python mi_auth.py
```

Open the QR URL printed by the command (or scan it with the Mi Home / Xiaomi app) and confirm within the displayed window. On success the credentials are written to `.runtime/miclaw_auth.json`, which is excluded by `.gitignore`.

Useful follow-up commands:

```bash
python mi_auth.py --status    # show which fields are set and when they expire (never prints secrets)
python mi_auth.py --refresh   # exchange a still-valid passToken for a fresh serviceToken
python mi_auth.py --ensure    # refresh only if the cached token is close to expiry
```

`serviceToken` expires roughly daily. The SDK refreshes it from the locally stored `passToken` and `ssecurity` when needed; `--refresh` simply lets you do that explicitly.

`deviceId` is derived from the local machine at runtime. Set `XIAOMI_DEVICE_ID` if you want to pin it to a value of your own:

```bash
export XIAOMI_DEVICE_ID=my-own-pc-id       # Windows: set XIAOMI_DEVICE_ID=my-own-pc-id
```

## Quick start

Start the MCP server over stdio:

```bash
python server.py
```

Register it with any MCP client. A generic stdio configuration looks like this — use an absolute path to `server.py`, and a Python interpreter that has `mcp` installed:

```json
{
  "mcpServers": {
    "xiaoai": {
      "command": "python",
      "args": ["/absolute/path/to/xiaoai-mcp-sdk/server.py"]
    }
  }
}
```

Once connected, ask the client to call a tool, for example: "用 xiaoai_user_v2_status 看一下会员状态". The agent-catalog and session-replay tools are free to call; `xiaoai_cloud_ask` starts a real agent session and **may consume membership credit**.

## Tools

| Tool | HTTP surface | Credit | Purpose |
|---|---|---|---|
| `xiaoai_user_v2_status` | `GET /osbot/pc/user/v2/status` | free, read-only | membership tier and used credit |
| `xiaoai_agent_catalog` | `GET /miclaw/pc/agent-api/v2/agents` | free, read-only | preset agents, models, tools, skills |
| `xiaoai_agent_sessions` | `GET .../v2/sessions[/{id}[/events]]` | free, read-only | session list or dialog replay |
| `xiaoai_cloud_ask` | `POST .../v2/sessions` + events | **may spend credit** | ask a preset agent |

### `xiaoai_user_v2_status`

Parameters: `feature_id` (default `"common"`).

```json
{
  "ok": true,
  "status": 200,
  "data": { "levelName": "加强", "usedAmount": 123 },
  "message": "OK",
  "source": "api.miclaw.xiaomi.net /osbot/pc/user/v2/status"
}
```

### `xiaoai_agent_catalog`

Parameters: `include_system` (default `false`; when `true` the agent's system prompt is included).

```json
{
  "ok": true,
  "http": 200,
  "count": 8,
  "agent_types": ["chat"],
  "models": ["deepseek", "phone-mimo", "doubaoseedpro"],
  "tool_type_index": { "builtin:search": ["webpage-assistant"] },
  "agents": [
    { "id": "595534184632", "name": "webpage-assistant", "model": "deepseek",
      "tools": [{ "type": "builtin:search", "name": "", "enabled": true }] }
  ]
}
```

The catalog is a convenient way to discover valid `agent_id` values for `xiaoai_cloud_ask`. The default is `febdfad6c119` (deep-research-assistant).

### `xiaoai_agent_sessions`

Parameters: `session_id` (empty lists sessions), `with_events`, `max_sessions` (default 20), `max_events` (default 50).

List mode returns a compact summary:

```json
{
  "ok": true,
  "http": 200,
  "returned": 3,
  "total_available": 50,
  "states": { "idle": 3 },
  "sessions": [{ "id": "…", "agent_id": "…", "state": "idle", "created_at": "…" }]
}
```

With `session_id` and `with_events=true`, the response additionally contains `events` and a normalized `dialog` array of `{role, text, at}` entries. This is a free way to read back what a previous conversation actually produced.

### `xiaoai_cloud_ask`

Parameters: `question`, `agent_id` (default `febdfad6c119`), `listen_seconds` (default 45), `session_id` (optional; reuses an existing session).

```json
{
  "ok": true,
  "agent_id": "febdfad6c119",
  "session_id": "…",
  "answer": "…",
  "progress": []
}
```

It creates a session (unless `session_id` is given), posts the question as a `user.message` event, then polls events until an `agent.message` arrives or `listen_seconds` elapses. `answer` falls back to an empty string with a `note` if nothing arrives in time — a timeout does **not** necessarily mean the server did not process the question.

## How it works

The miclaw agent-api accepts a cookie only:

```text
Cookie: serviceToken=<token>; cUserId=<id>
```

The QR-login chain is implemented in `mi_auth.py`:

1. `GET /longPolling/loginUrl?...&sid=miclaw` returns a `loginUrl` and a long-poll handle `lp`.
2. Show the QR code; long-polling `lp` returns `passToken`, `ssecurity`, `userId`, `location` and `cUserId`.
3. `GET /pass/serviceLogin` with the `passToken` cookie returns a nonce and a redirect location.
4. `clientSign = base64(SHA1("nonce=<nonce>&<ssecurity>"))`, **URL-encoded** — otherwise `+` becomes a space and the exchange fails.
5. Follow `location?clientSign=...` with redirects disabled and take only the first-hop `serviceToken`.

`uDevId` is derived as `base64(SHA1("<uid>_<deviceId>"))` without padding. The miclaw recipe uses an **underscore**; the micloud variant without it is not interchangeable.

**Never add an `X-E2EE` header.** Accounts without E2EE provisioning switch to an unconfigured branch and answer `服务维护中`. The bundled client never sends that header.

## Security

- No real token, `ssecurity`, `passToken`, cookie, user id, device id, user path or A2A seed is present in the source. Credentials live only in `.runtime/`, excluded by `.gitignore`.
- Every tool result passes through `scrub()`, which recursively removes fields named `serviceToken`, `ssecurity`, `passToken`, `jwt`, `accessToken`, `access_token`, `Cookie` / `cookie`.
- Only your own account should be used. Treat `.runtime/miclaw_auth.json` like a password: do not share or commit it.
- If a real credential is ever committed, revoke/reset it immediately and clean the git history.

Out of scope by design: GroupTask phone control, MiIoT writes, credit-spending media actions, file upload/download, nonce/TEE signing, and any fixed device-id/fid tool.

## Testing

An offline self-test needs no network and no credentials. It checks compilation, the uDevId recipe, cookie construction, absence of `X-E2EE`, recursive scrubbing, fake-HTTP parsing of all read-only tools, and that sources contain no hardcoded secrets or user paths.

```bash
python tests/test_selftest.py
# ALL OK (offline)
```

## Troubleshooting

**`no credentials: run python mi_auth.py` to scan the QR code** — the login step was skipped or `.runtime/miclaw_auth.json` was removed. Run `python mi_auth.py`.

**`credential has no serviceToken`** — the cached file is incomplete. Delete it and log in again.

**Requests return `服务维护中`** — in the original codebase this is caused by an `X-E2EE` header reaching an account without E2EE provisioning. The bundled client omits it; check any local modifications before suspecting the service.

**`ok: false` from `xiaoai_cloud_ask` with a note about the listen window** — no `agent.message` arrived before `listen_seconds`. Retry with a larger window or inspect `progress` / replay the session with `xiaoai_agent_sessions`.

**Membership errors around credit** — compare `usedAmount` via `xiaoai_user_v2_status` before and after calls. Only `xiaoai_cloud_ask` is expected to consume credit; the other three tools are free and read-only.

**`pip install mcp` fails** — use Python 3.9+ and a current pip. The client modules themselves need no third-party packages.

## Contributing

Issues and pull requests are welcome. Please keep changes read-first: no new tool may embed credentials, phone/MiIoT control, or credit-spending actions, and every tool result must pass through `scrub()`. Run `python tests/test_selftest.py` before opening a PR.

## License

Personal study & research only, no commercial use. See [LICENSE](LICENSE).

## Related projects

- [python-miio](https://github.com/rytilahti/python-miio) — Python library and CLI for controlling Xiaomi smart appliances.
- [Home Assistant](https://www.home-assistant.io/) — open-source home automation platform.
- [Model Context Protocol](https://modelcontextprotocol.io/) — the protocol this server implements.

---

## 中文说明

面向小米 **miclaw agent-api**（PC 端「超级小爱」背后的接口）的只读优先 MCP 服务。仅开放四个工具：会员状态、预置 agent 目录、会话回放、agent 对话。

**仅个人学习研究，非小米官方项目，禁止商用；请只使用自己的账号，风险自负。**

### 安装与登录

```bash
git clone https://github.com/MYHealer/xiaoai-mcp-sdk.git
cd xiaoai-mcp-sdk
python -m pip install mcp
python mi_auth.py                 # 米家/小米 App 扫码登录
```

凭据只保存在 `.runtime/miclaw_auth.json`（已被 `.gitignore` 排除）。`python mi_auth.py --status` 只显示字段是否设置与过期时间，不打印密钥；`--refresh` 用 `passToken` 换新 `serviceToken`。`deviceId` 运行时从本机派生，可用环境变量 `XIAOMI_DEVICE_ID` 覆盖。源码中不硬编码任何 token、cookie、用户 ID、设备 ID 或用户路径。

### 启动与接入

```bash
python server.py                  # stdio MCP 服务
```

在 MCP 客户端里用 stdio 方式注册，`command` 指向安装了 `mcp` 的 Python，`args` 指向 `server.py` 的绝对路径：

```json
{
  "mcpServers": {
    "xiaoai": {
      "command": "python",
      "args": ["/absolute/path/to/xiaoai-mcp-sdk/server.py"]
    }
  }
}
```

### 工具

| 工具 | 积分 | 说明 |
|---|---|---|
| `xiaoai_user_v2_status` | 免费只读 | 会员档位 / 已用额度 |
| `xiaoai_agent_catalog` | 免费只读 | 预置 agent、模型、工具、技能 |
| `xiaoai_agent_sessions` | 免费只读 | 会话列表 / 对话回放 |
| `xiaoai_cloud_ask` | **可能消耗积分** | 发起 agent 对话，默认 agent `febdfad6c119` |

三个只读工具可直接调用；`xiaoai_cloud_ask` 会真实建立会话并可能产生积分消耗，超时只代表本轮没等到 `agent.message`，可用 `xiaoai_agent_sessions` 回看。

### 登录链要点

1. `GET /longPolling/loginUrl?...&sid=miclaw` → `loginUrl` + 长轮询 `lp`。
2. 扫码 + 长轮询 `lp` → `passToken` + `ssecurity` + `userId` + `location` + `cUserId`。
3. `GET /pass/serviceLogin`（passToken cookie）→ nonce + location。
4. `clientSign = base64(SHA1("nonce=<nonce>&<ssecurity>"))`，**必须 URL 编码**，否则 `+` 变空格导致失败。
5. 禁重定向访问 `location?clientSign=...`，只取第一跳 `serviceToken`。
6. `uDevId = base64(SHA1("<uid>_<deviceId>"))` 去 padding；miclaw 配方用**下划线**，不要照搬 micloud 无下划线版本。
7. agent-api 只认 Cookie。**绝不能带 `X-E2EE` 头**——未开通 E2EE 的账号会切到未配置分支并返回 `服务维护中`。

### 安全与边界

- 所有返回值经 `scrub()` 递归删除 `serviceToken` / `ssecurity` / `passToken` / `jwt` / `accessToken` / `Cookie` 等敏感字段。
- 不打包：GroupTask 手机控制、米家写操作、积分消耗媒体动作、文件上传下载、nonce/TEE 签名、固定 deviceId/fid 工具。
- 若不慎提交了真实凭据，立即撤销/重置并清理 git 历史。

### 自测

```bash
python tests/test_selftest.py      # ALL OK (offline)，无需网络与凭据
```

### 许可

仅个人学习研究，禁止商用，详见 [LICENSE](LICENSE)。
