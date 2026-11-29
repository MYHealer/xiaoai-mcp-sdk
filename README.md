# Xiaoai Private API MCP SDK / 小爱私有 API MCP SDK

> 中文说明见下文；English version follows below.

A clean, read-first Python MCP server for the Xiaomi **miclaw** agent-api
(the surface behind "超级小爱" on PC). It exposes only four whitelisted tools:
membership status, preset agent catalog, session replay, and agent chat.

**License: [Personal study & research only, no commercial use](LICENSE).**

> ⚠️ **Personal learning / research only. Commercial use is strictly prohibited.**
> Use only with your own account. You assume all risks and legal responsibilities.

---

## English

### Why this repo

The original internal MCP implementation carries a lot of account-bound state
(A2A seeds, phone/PC device names, Windows user paths, fixed device ids) and
control-plane capabilities (GroupTask phone control, MiIoT writes, credit-consuming
media actions, file upload/download, TEE signing). **None of that is bundled here.**

Everything credential-related is obtained at runtime:

- **QR login** (`python mi_auth.py`) with the Mi Home / Xiaomi app — no hardcoded
  `serviceToken`, `passToken`, `ssecurity`, cookie, user id or device id.
- `passToken → serviceToken` renewal is derived from the locally stored auth file;
  `deviceId` / `uDevId` are derived from the local machine or `XIAOMI_DEVICE_ID`.
- Credentials live only in `.runtime/` (excluded by `.gitignore`).

### Install & run

```bash
pip install mcp
python mi_auth.py                 # scan QR with Mi Home / Xiaomi app
python server.py                  # stdio MCP server
```

Offline self-test (no network, no credentials):

```bash
python tests/test_selftest.py
```

### Tools (whitelist)

| Tool | Surface | Credit |
|---|---|---|
| `xiaoai_user_v2_status` | `GET /osbot/pc/user/v2/status` — membership / used amount | free, read-only |
| `xiaoai_agent_catalog` | `GET /miclaw/pc/agent-api/v2/agents` — preset agents, models, tools | free, read-only |
| `xiaoai_agent_sessions` | `GET .../v2/sessions[/{id}[/events]]` — session list / dialog replay | free, read-only |
| `xiaoai_cloud_ask` | `POST .../v2/sessions` + events — agent conversation | **MAY SPEND credit** |

Not exposed: GroupTask phone control, MiIoT writes, credit-spending media actions,
file upload/download, nonce/TEE signing, or any fixed device-id/fid tool.

### Login chain (SID=miclaw)

1. `GET /longPolling/loginUrl?...&sid=miclaw` → `loginUrl` + long-poll `lp`.
2. Show the QR, long-poll `lp` → `passToken` + `ssecurity` + `userId` +
   `location` + `cUserId`.
3. Follow `location` → `serviceToken` cookie.
4. Renewal: `GET /pass/serviceLogin` (passToken cookie) → nonce + location;
   `clientSign = base64(SHA1("nonce=<nonce>&<ssecurity>"))`, **URL-encoded**;
   follow `location?clientSign=...` with redirects disabled and take only the
   first-hop `serviceToken`.
5. `uDevId = base64(SHA1("<uid>_<deviceId>"))` without padding (the miclaw recipe
   uses an **underscore** — do not copy the micloud variant).

★ The agent-api is Cookie-only. **Never send an `X-E2EE` header** — accounts
without E2EE provisioning then switch to an unprovisioned branch and answer
`服务维护中`.

### Security notes

- No token / ssecurity / passToken / cookie / user path is hardcoded.
- `.runtime/` is excluded by `.gitignore`; credential files are never committed.
- All results pass through `scrub()` before return, so secret fields are dropped.
- If a real credential is ever committed, revoke/reset it and clean history.

---

## 中文

一个干净、只读优先的 Python MCP 服务，面向小米 **miclaw** agent-api（PC 端「超级小爱」
背后的接口）。仅开放四个白名单工具：会员状态、预置 agent 目录、会话回放、agent 对话。

**许可证：[仅个人学习研究，禁止商用](LICENSE)。**

### 为什么要做这个干净版

原始内部 MCP 实现携带大量账号绑定状态（A2A seed、手机/PC 设备名、Windows 用户路径、
固定 deviceId）以及控制面能力（GroupTask 手机控制、米家写操作、积分消耗媒体动作、
文件上传下载、TEE 签名）。**这些一律不打包。**

所有凭据都在运行时获取：

- **扫码登录**（`python mi_auth.py`），用米家/小米 App 扫码——不硬编码任何
  `serviceToken`、`passToken`、`ssecurity`、cookie、用户 ID 或设备 ID。
- `passToken → serviceToken` 续登从本地凭据文件派生；`deviceId`/`uDevId` 从本机
  派生或用 `XIAOMI_DEVICE_ID` 覆盖。
- 凭据只存在本地 `.runtime/`（已被 `.gitignore` 排除）。

### 安装与运行

```bash
pip install mcp
python mi_auth.py                 # 米家/小米 App 扫码登录
python server.py                  # stdio MCP 服务
```

离线自测（无网络、无凭据）：

```bash
python tests/test_selftest.py
```

### 工具白名单

| 工具 | 接口 | 积分 |
|---|---|---|
| `xiaoai_user_v2_status` | `GET /osbot/pc/user/v2/status` — 会员档位 / 已用额度 | 免费只读 |
| `xiaoai_agent_catalog` | `GET /miclaw/pc/agent-api/v2/agents` — 预置 agent、模型、工具 | 免费只读 |
| `xiaoai_agent_sessions` | `GET .../v2/sessions[/{id}[/events]]` — 会话列表 / 对话回放 | 免费只读 |
| `xiaoai_cloud_ask` | `POST .../v2/sessions` + events — agent 对话 | **可能消耗会员积分** |

不开放：GroupTask 手机控制、米家写操作、积分消耗媒体动作、文件上传下载、
nonce/TEE 签名，以及任何固定 deviceId/fid 的工具。

### 登录链（SID=miclaw）

1. `GET /longPolling/loginUrl?...&sid=miclaw` → `loginUrl` + 长轮询 `lp`。
2. 展示二维码，长轮询 `lp` → `passToken` + `ssecurity` + `userId` +
   `location` + `cUserId`。
3. 访问 `location` → `serviceToken` cookie。
4. 续登：`GET /pass/serviceLogin`（passToken cookie）→ nonce + location；
   `clientSign = base64(SHA1("nonce=<nonce>&<ssecurity>"))`，**必须 URL 编码**；
   禁重定向访问 `location?clientSign=...`，只取第一跳的 `serviceToken`。
5. `uDevId = base64(SHA1("<uid>_<deviceId>"))` 去 padding（miclaw 配方用**下划线**，
   不要照搬 micloud 的无下划线版本）。

★ agent-api 只认 Cookie。**绝不能带 `X-E2EE` 头**——未开通 E2EE 的账号会切到
未配置分支并返回 `服务维护中`。

### 安全说明

- 不硬编码任何 token / ssecurity / passToken / cookie / 用户路径。
- `.runtime/` 已被 `.gitignore` 排除，凭据文件绝不入库。
- 所有返回值经 `scrub()` 处理，敏感字段会被递归删除。
- 若不慎提交了真实凭据，请立即撤销/重置并清理历史。
