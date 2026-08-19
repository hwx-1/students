# API 参考

后端 FastAPI 服务（默认 `http://127.0.0.1:8765`）。前端构建产物由 `GET /` 托管。

## 通用约定

### 请求

- 内容类型：`application/json`（除 SSE 与文件下载）。
- 认证：受保护接口需 `Authorization: Bearer <token>`（登录/注册返回）。SSE 接口用 `?token=` 查询参数替代。
- 部分本地写操作要求头 `X-SYU-Client: dashboard`（`local_mutation_guard`）。

### 响应

成功：`{"ok": true, "data": <业务数据>}`

失败：`{"ok": false, "error": {"code": "<错误码>", "message": "<中文提示>"}}`

### 权限级别

| 级别 | 含义 |
|---|---|
| 公开 | 无需登录 |
| 登录 | 需有效令牌（`require_auth`） |
| 配额 | 登录 + 消耗 1 次使用次数；管理员免消耗（`require_quota`） |
| 管理员 | 登录 + `is_admin=1`（`require_admin`） |

---

## 认证 `/api/auth/*`

### POST `/api/auth/register`（公开）

凭管理员令牌注册新用户，成功即视为登录。

请求：

```json
{
  "username": "zhangsan",
  "password": "Abc12345",
  "token": "SYU-XXXXX-XXXXX-XXXXX",
  "nickname": "张三",
  "email": ""
}
```

- `username` 3–32 字符且唯一；`password` ≥6 位；`token` 为管理员生成的注册令牌。

返回：`{"token": "<访问令牌>", "user": {...用户对象}}`

错误：`invalid_token`（403 令牌无效/已用/过期）、`invalid_input`（400 用户名占用等）。

### POST `/api/auth/login`（公开）

请求：`{"username": "...", "password": "..."}`

返回：同注册（`token` + `user`）。错误：`invalid_credentials`（401）。

### GET `/api/auth/me`（公开，带令牌则返回用户）

返回：`{"authenticated": true/false, "user": {...} | null}`

`user` 对象：`id, username, email, nickname, is_admin, uses_left, created_at, updated_at`。

### PUT `/api/auth/profile`（登录）

请求（均可选）：`{"nickname": "...", "email": "...", "password": "新密码"}`

返回：更新后的 `user`。

---

## 状态 `/api/state`

### GET `/api/state?account_id=<id>`（登录）

聚合返回当前用户可见的完整控制台状态（**数据隔离在此生效**）：

```json
{
  "settings": {...全局设置},
  "accounts": [ ...当前用户可见的账号（管理员=全部） ],
  "selected_account_id": 3,
  "workspace": {            // 选中账号的工作区；无可见账号时为 null
    "account": {...},
    "courses": [...],       // 已选课程
    "targets": [...],       // 目标课程（含 priority/status/message）
    "monitor": {...}        // 监控状态机
  },
  "events": [...],          // 仅含可见账号的事件日志
  "challenges": [...]       // 仅含可见账号的验证码任务
}
```

请求的 `account_id` 不在可见集合内时自动回退为首个可见账号。

---

## 管理端 `/api/admin/*`（管理员）

### GET `/api/admin/tokens`

返回令牌列表（倒序）：`id, token, note, uses, created_at, expires_at, used_by, used_at, used_by_username`。

### POST `/api/admin/tokens`

请求：`{"uses": 50, "note": "发给张三"}`（`uses` 1–1000000）

返回：新建的令牌行。生成的令牌形如 `SYU-XXXXX-XXXXX-XXXXX`，一次性使用。

### DELETE `/api/admin/tokens/{token_id}`

删除未使用令牌（已绑定的也可删，仅影响列表）。返回 `{"deleted": true}`；不存在返回 404。

### GET `/api/admin/users`

返回用户列表，每项额外含 `account_count`（其教务账号数）。

### PATCH `/api/admin/users/{user_id}`

请求（均可选）：`{"uses_left": 50, "is_admin": false}`

- `uses_left`：`-1` 表示不限次数，`0` 表示禁用功能。

返回：更新后的 `user`。用户不存在返回 404。

### GET `/api/admin/users/{user_id}/data`

查看该使用者录入的数据，含明文教务密码（从钥匙串按学号读取）：

```json
{
  "user": {...},
  "accounts": [
    {
      "student_id": "20239999",
      "label": "主账号",
      "status": "verified",
      "password": "<教务密码明文>",
      "courses": [...已选课程],
      "targets": [...目标课程],
      ...
    }
  ]
}
```

---

## 业务接口

> 以下接口除标注外均需**配额**权限；涉及具体账号的接口均校验归属（非本人账号返回 404 `account_missing`）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查（公开） |
| POST | `/api/settings/validate-url` | 校验教务地址（登录，不耗次数） |
| PUT | `/api/settings` | 保存全局设置 `{base_url, deadline, round_id, min_interval_seconds, max_interval_seconds, request_spacing_seconds, max_captcha_attempts}` |
| POST | `/api/accounts` | 添加教务账号 `{student_id, label, password}`，立即联机验证 |
| POST | `/api/accounts/refresh-all` | 刷新自己全部账号课程 |
| PUT | `/api/accounts/{id}` | 修改账号 `{label?, enabled?, password?}` |
| DELETE | `/api/accounts/{id}` | 删除账号（含本机课程配置与钥匙串密码） |
| POST | `/api/accounts/{id}/verify` | 重新验证登录 |
| POST | `/api/accounts/{id}/courses/refresh` | 刷新该账号课程 |
| PUT | `/api/accounts/{id}/targets` | 整体替换目标：`{"teaching_class_ids": [...]}`（最多 5 门） |
| POST | `/api/accounts/{id}/targets/confirm-remap` | 确认地址变更后的目标重新匹配 |
| POST | `/api/accounts/{id}/monitor/start` | 启动监控 |
| POST | `/api/accounts/{id}/monitor/resume` | 恢复监控（重启后） |
| POST | `/api/accounts/{id}/monitor/stop` | 停止监控 |
| POST | `/api/monitors/start-all` | 启动自己全部账号监控 |
| POST | `/api/monitors/stop-all` | 停止自己全部账号监控 |
| GET | `/api/challenges` | 验证码任务列表（登录；按可见账号过滤） |
| GET | `/api/challenges/{id}` | 任务详情（含图片 base64；校验归属） |
| POST | `/api/challenges/{id}/refresh` | 换一张验证码 |
| POST | `/api/challenges/{id}` | 提交验证码 `{"code": "1234"}` |
| POST | `/api/accounts/{id}/targets/{class_id}/captcha` | 手动为某目标取选课验证码 |
| GET | `/api/accounts/{id}/courses/export` | 导出课程 Excel（登录，不耗次数） |
| GET | `/api/events?token=<jwt>` | SSE 事件流（按可见账号过滤；keepalive 不过滤） |

多数业务接口成功后直接返回**按当前用户过滤后的完整 state**（替代单独查询）。

---

## 错误码速查

| code | HTTP | 含义 |
|---|---|---|
| `unauthorized` | 401 | 未登录或令牌无效/过期 |
| `invalid_token` | 403 | 注册令牌无效、已使用或过期 |
| `quota_exhausted` | 403 | 使用次数已用完，功能禁用 |
| `admin_required` | 403 | 需要管理员权限 |
| `account_missing` | 404 | 账号不存在或无权访问（含访问他人账号） |
| `account_duplicate` | 409 | 学号已存在 |
| `account_limit` | 409 | 超过每用户账号上限（10） |
| `account_locked` | 423 | 账号监控运行中，禁止该操作 |
| `account_unverified` | 409 | 账号未验证登录 |
| `monitor_not_running` | 409 | 没有正在运行的监控可停止 |
| `no_monitor_started` | 409 | 没有账号满足启动条件 |
| `captcha_expired` / `captcha_invalid` | 409 | 验证码过期/错误（均自动换图） |
| `challenge_missing` | 404 | 验证码任务不存在或已完成 |
| `global_settings_locked` | 423 | 监控运行中全局设置锁定 |
| `invalid_input` | 400 | 参数校验失败/用户名占用 |
| `invalid_credentials` | 401 | 用户名或密码错误 |

## 前端路由（hash）

| 路由 | 页面 | 守卫 |
|---|---|---|
| `#/` | 首页门页 | 已登录自动跳 `#/dashboard` |
| `#/login` `#/register` | 登录/注册 | 已登录自动跳 `#/dashboard` |
| `#/dashboard` | 主控制台 | 未登录跳 `#/login` |
| `#/admin` | 管理面板 | 未登录跳 `#/login`；非管理员跳 `#/dashboard` |
