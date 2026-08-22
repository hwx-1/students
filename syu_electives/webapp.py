from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, EmailStr, Field
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .dashboard_service import DashboardError, DashboardService, ManualLoginRequired
from .edition import EDITION, IS_STUDENT
from .errors import ApiError
from .token_credentials import TokenError, load_embedded_public_key, verify_token


WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

# Token 配置
_TOKEN_SECRET: Optional[bytes] = None
_TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 天


def _get_token_secret() -> bytes:
    """懒加载 token 签名密钥（进程内唯一）。"""
    global _TOKEN_SECRET
    if _TOKEN_SECRET is None:
        _TOKEN_SECRET = secrets.token_bytes(32)
    return _TOKEN_SECRET


def _issue_token(user_id: int) -> str:
    """签发一个带签名和过期时间的访问 token。"""
    issued = int(time.time())
    expires = issued + _TOKEN_TTL_SECONDS
    payload = {"uid": int(user_id), "iat": issued, "exp": expires}
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).rstrip(b"=").decode("ascii")
    signature = hmac.new(_get_token_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
    return f"{payload_b64}.{sig_b64}"


def _parse_token(token: str) -> Optional[Dict[str, Any]]:
    """解析并校验 token，成功返回 payload（含 uid），失败返回 None。"""
    try:
        payload_b64, sig_b64 = token.split(".", 1)
    except (ValueError, AttributeError):
        return None
    expected_sig = hmac.new(
        _get_token_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    try:
        # 补齐 base64 padding
        sig = base64.urlsafe_b64decode(sig_b64 + "=" * (-len(sig_b64) % 4))
    except Exception:
        return None
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        payload_bytes = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if isinstance(exp, (int, float)) and int(exp) < int(time.time()):
        return None
    uid = payload.get("uid")
    if not isinstance(uid, int) or uid <= 0:
        return None
    return payload


class SettingsUpdate(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)
    deadline: str = Field(min_length=1, max_length=32)
    round_id: str = Field(default="", max_length=128)
    min_interval_seconds: float = Field(default=8, ge=5, le=300)
    max_interval_seconds: float = Field(default=12, ge=5, le=600)
    request_spacing_seconds: float = Field(default=1.2, ge=0.5, le=60)
    max_captcha_attempts: int = Field(default=3, ge=1, le=5)


class SiteValidate(BaseModel):
    base_url: str = Field(min_length=4, max_length=512)


class AccountCreate(BaseModel):
    student_id: str = Field(min_length=1, max_length=64)
    label: str = Field(default="", max_length=64)
    password: str = Field(min_length=1, max_length=256)


class AccountUpdate(BaseModel):
    label: Optional[str] = Field(default=None, max_length=64)
    enabled: Optional[bool] = None
    password: str = Field(default="", max_length=256)


class TargetsUpdate(BaseModel):
    teaching_class_ids: List[str] = Field(default_factory=list, max_length=5)


class CaptchaSubmit(BaseModel):
    code: str = Field(min_length=4, max_length=5, pattern=r"^[0-9A-Za-z]+$")


# Auth models -------------------------------------------------------------


class UserRegister(BaseModel):
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_\-]+$")
    password: str = Field(min_length=6, max_length=128)
    # 管理员版为注册令牌（SYU-...）；学生版为课程令牌（SYUC1....，较长）
    token: str = Field(min_length=5, max_length=2048)
    email: str = Field(default="", max_length=128)
    nickname: str = Field(default="", max_length=32)
    terms_accepted: bool = False


class UserLogin(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=6, max_length=128)


class UserProfileUpdate(BaseModel):
    nickname: Optional[str] = Field(default=None, max_length=32)
    email: Optional[str] = Field(default=None, max_length=128)
    password: Optional[str] = Field(default=None, min_length=6, max_length=128)


class AdminTokenCreate(BaseModel):
    uses: int = Field(default=30, ge=1, le=1_000_000)
    note: str = Field(default="", max_length=128)


class AdminUserUpdate(BaseModel):
    uses_left: Optional[int] = Field(default=None, ge=-1, le=1_000_000)
    is_admin: Optional[bool] = None


def _error_response(error: DashboardError) -> JSONResponse:
    payload: Dict[str, Any] = {
        "ok": False,
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
        },
    }
    if isinstance(error, ManualLoginRequired):
        payload["error"].update(
            {
                "image_data_url": error.image_data_url,
                "context": error.context,
                "challenge_id": error.challenge_id,
                "account_id": error.account_id,
                "kind": "login",
            }
        )
    return JSONResponse(payload, status_code=error.status_code)


def create_app(service: Optional[DashboardService] = None) -> FastAPI:
    dashboard = service or DashboardService()
    app = FastAPI(
        title="沈大 · 课巡",
        description="沈阳大学公选课多账号本地监控控制台",
        version="0.3.0",
        docs_url=None,
        redoc_url=None,
    )
    app.state.dashboard = dashboard
    app.add_event_handler("shutdown", dashboard.shutdown)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["127.0.0.1", "localhost", "testserver"],
    )

    auth_scheme = HTTPBearer(auto_error=False)

    async def get_current_user(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(auth_scheme),
    ) -> Optional[Dict[str, Any]]:
        if not credentials:
            return None
        token = credentials.credentials
        payload = _parse_token(token)
        if payload is None:
            return None
        return dashboard.db.get_user(int(payload["uid"]))

    async def require_auth(
        user: Optional[Dict[str, Any]] = Depends(get_current_user),
    ) -> Dict[str, Any]:
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "ok": False,
                    "error": {
                        "code": "unauthorized",
                        "message": "请先登录或注册账号",
                    },
                },
            )
        return user

    async def require_admin(
        user: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        if not int(user.get("is_admin") or 0):
            raise DashboardError(
                "需要管理员权限", code="admin_required", status_code=403
            )
        return user

    async def require_quota(
        user: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        """功能操作前校验并消耗一次使用次数（管理员不限）。

        学生版不使用操作次数制——课次经济取而代之（选课成功才扣课次），
        因此此处直接放行。
        """
        if IS_STUDENT:
            return user
        if not int(user.get("is_admin") or 0):
            left = int(user.get("uses_left") or 0)
            if left <= 0:
                raise DashboardError(
                    "使用次数已用完，功能已被禁用，请联系管理员获取新的令牌或充值次数",
                    code="quota_exhausted",
                    status_code=403,
                )
            user = dashboard.db.consume_user_use(int(user["id"]))
        return user

    @app.middleware("http")
    async def local_mutation_guard(request: Request, call_next):
        # 注册和登录也需要放行 mutation 标识检查（或保持原有逻辑）
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("X-SYU-Client") != "dashboard":
                return JSONResponse(
                    {
                        "ok": False,
                        "error": {
                            "code": "local_client_required",
                            "message": "请求缺少本地控制台标识",
                        },
                    },
                    status_code=403,
                )
        return await call_next(request)

    @app.exception_handler(DashboardError)
    async def dashboard_error_handler(_request: Request, exc: DashboardError):
        return _error_response(exc)

    @app.exception_handler(ApiError)
    async def upstream_error_handler(_request: Request, exc: ApiError):
        return _error_response(
            DashboardError(str(exc), "upstream_unavailable", status_code=502)
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError):
        return JSONResponse(
            {
                "ok": False,
                "error": {
                    "code": "validation_error",
                    "message": "输入内容格式不正确",
                    "details": exc.errors(),
                },
            },
            status_code=422,
        )

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "syu-electives-dashboard", "version": "0.3.0"}

    @app.get("/api/meta")
    def meta():
        """版本与构建信息（前端据此切换学生版/管理员版界面）。"""
        return {
            "ok": True,
            "data": {
                "version": "0.3.0",
                "edition": EDITION,
                "is_student": IS_STUDENT,
            },
        }

    # Auth routes -------------------------------------------------------------

    @app.post("/api/auth/register")
    def register(payload: UserRegister):
        if IS_STUDENT:
            # 学生版：凭课程令牌（Ed25519 签名凭据）注册。
            # 令牌决定课次数量并绑定学号，防伪造、防转借。
            if not payload.terms_accepted:
                raise DashboardError(
                    "请先阅读并勾选《使用须知》后再注册",
                    code="terms_required",
                    status_code=400,
                )
            try:
                token_payload = verify_token(load_embedded_public_key(), payload.token)
            except TokenError as exc:
                raise DashboardError(
                    str(exc), code="invalid_token", status_code=403
                )
            nonce_ref = "token:{}".format(token_payload["nonce"])
            if dashboard.db.is_course_token_activated(nonce_ref):
                raise DashboardError(
                    "该课程令牌已被激活使用，如有疑问请联系管理员",
                    code="invalid_token",
                    status_code=403,
                )
            try:
                user = dashboard.db.create_user(
                    username=payload.username,
                    password=payload.password,
                    email=payload.email,
                    nickname=payload.nickname,
                    uses_left=-1,  # 学生版不设操作次数限制，课次制取而代之
                    terms_accepted=True,
                    bound_student_id=token_payload["sid"],
                )
            except ValueError as exc:
                raise DashboardError(
                    str(exc), code="invalid_input", status_code=400
                )
            # 课次入账（按 nonce 幂等，重试/刷新不会重复发放）
            dashboard.db.grant_course_credits(
                int(user["id"]),
                token_payload["courses"],
                ref=nonce_ref,
                note="课程令牌激活（绑定学号 {}）".format(token_payload["sid"]),
            )
            token = _issue_token(int(user["id"]))
            return {"ok": True, "data": {"token": token, "user": user}}
        # 管理员版：校验注册令牌
        token_row = dashboard.db.validate_registration_token(payload.token)
        if token_row is None:
            raise DashboardError(
                "注册令牌无效或已被使用",
                code="invalid_token",
                status_code=403,
            )
        granted_uses = int(token_row.get("uses") or 30)
        try:
            user = dashboard.db.create_user(
                username=payload.username,
                password=payload.password,
                email=payload.email,
                nickname=payload.nickname,
                uses_left=granted_uses,
                terms_accepted=payload.terms_accepted,
            )
        except ValueError as exc:
            raise DashboardError(
                str(exc), code="invalid_input", status_code=400
            )
        # 消费令牌
        dashboard.db.consume_registration_token(payload.token, int(user["id"]))
        token = _issue_token(int(user["id"]))
        return {"ok": True, "data": {"token": token, "user": user}}

    @app.post("/api/auth/login")
    def login(payload: UserLogin):
        user = dashboard.db.verify_user_password(payload.username, payload.password)
        if user is None:
            raise DashboardError(
                "用户名或密码错误",
                code="invalid_credentials",
                status_code=401,
            )
        token = _issue_token(int(user["id"]))
        return {"ok": True, "data": {"token": token, "user": user}}

    @app.get("/api/auth/me")
    def me(current_user: Optional[Dict[str, Any]] = Depends(get_current_user)):
        if current_user is None:
            return {"ok": True, "data": {"authenticated": False, "user": None}}
        return {"ok": True, "data": {"authenticated": True, "user": current_user}}

    @app.put("/api/auth/profile")
    def update_profile(
        payload: UserProfileUpdate,
        current_user: Dict[str, Any] = Depends(require_auth),
    ):
        try:
            user = dashboard.db.update_user(
                int(current_user["id"]),
                email=payload.email,
                nickname=payload.nickname,
                password=payload.password,
            )
        except ValueError as exc:
            raise DashboardError(str(exc), code="invalid_input", status_code=400)
        return {"ok": True, "data": {"user": user}}

    @app.get("/api/state")
    def state(
        account_id: Optional[int] = Query(default=None, ge=1),
        user: Dict[str, Any] = Depends(require_auth),
    ):
        return {"ok": True, "data": dashboard.get_state(account_id, user)}

    @app.get("/api/credits")
    def credits(user: Dict[str, Any] = Depends(require_auth)):
        """课次余额与流水（学生版课次经济；管理员版同样可用）。"""
        uid = int(user["id"])
        return {
            "ok": True,
            "data": {
                "balance": dashboard.db.get_credit_balance(uid),
                "ledger": dashboard.db.list_credit_ledger(uid),
            },
        }

    # Admin routes（学生版不注册——构建期裁剪，而非隐藏）--------------------------

    if not IS_STUDENT:

        @app.get("/api/admin/tokens")
        def admin_list_tokens(admin: Dict[str, Any] = Depends(require_admin)):
            return {"ok": True, "data": dashboard.db.list_registration_tokens()}

        @app.post("/api/admin/tokens")
        def admin_create_token(
            payload: AdminTokenCreate, admin: Dict[str, Any] = Depends(require_admin)
        ):
            row = dashboard.db.create_registration_token(note=payload.note, uses=payload.uses)
            return {"ok": True, "data": row}

        @app.delete("/api/admin/tokens/{token_id}")
        def admin_delete_token(token_id: int, admin: Dict[str, Any] = Depends(require_admin)):
            deleted = dashboard.db.delete_registration_token(token_id)
            if not deleted:
                raise DashboardError("令牌不存在", code="not_found", status_code=404)
            return {"ok": True, "data": {"deleted": True}}

        @app.get("/api/admin/users")
        def admin_list_users(admin: Dict[str, Any] = Depends(require_admin)):
            return {"ok": True, "data": dashboard.db.list_users()}

        @app.patch("/api/admin/users/{user_id}")
        def admin_update_user(
            user_id: int,
            payload: AdminUserUpdate,
            admin: Dict[str, Any] = Depends(require_admin),
        ):
            try:
                if payload.uses_left is not None:
                    dashboard.db.set_user_uses_left(user_id, payload.uses_left)
                if payload.is_admin is not None:
                    dashboard.db.set_user_admin(user_id, payload.is_admin)
                user = dashboard.db.get_user(user_id)
            except ValueError as exc:
                raise DashboardError(str(exc), code="not_found", status_code=404)
            return {"ok": True, "data": user}

        @app.get("/api/admin/users/{user_id}/data")
        def admin_user_data(user_id: int, admin: Dict[str, Any] = Depends(require_admin)):
            """查看某个使用者录入的信息：学号、教务密码、选课与目标课程。"""
            user = dashboard.db.get_user(user_id)
            if user is None:
                raise DashboardError("用户不存在", code="not_found", status_code=404)
            accounts = [
                account
                for account in dashboard.db.list_accounts()
                if account.get("user_id") == user_id
            ]
            for account in accounts:
                try:
                    account["password"] = dashboard.credentials.get(str(account["student_id"])) or ""
                except Exception:
                    account["password"] = ""
                courses = dashboard.db.list_account_courses(int(account["id"]))
                account["courses"] = [
                    course.model_dump() if hasattr(course, "model_dump") else course
                    for course in courses
                ]
                account["targets"] = dashboard.db.list_account_targets(int(account["id"]))
            return {"ok": True, "data": {"user": user, "accounts": accounts}}

    # Functional routes（需消耗使用次数）----------------------------------------

    @app.post("/api/settings/validate-url")
    def validate_url(payload: SiteValidate):
        return {"ok": True, "data": dashboard.validate_site(payload.base_url)}

    @app.put("/api/settings")
    def save_settings(
        payload: SettingsUpdate, user: Dict[str, Any] = Depends(require_quota)
    ):
        return {"ok": True, "data": dashboard.save_settings(payload.model_dump(), user)}

    @app.post("/api/accounts")
    def add_account(payload: AccountCreate, user: Dict[str, Any] = Depends(require_quota)):
        if IS_STUDENT:
            uid = int(user["id"])
            existing = [
                account
                for account in dashboard.db.list_accounts()
                if account.get("user_id") == uid
            ]
            if existing:
                raise DashboardError(
                    "学生版仅支持绑定一个教务账号",
                    code="account_limit",
                    status_code=403,
                )
            bound = str(user.get("bound_student_id") or "").strip()
            if bound and payload.student_id.strip() != bound:
                raise DashboardError(
                    "教务账号学号必须与课程令牌绑定的学号（{}）一致".format(bound),
                    code="student_id_mismatch",
                    status_code=403,
                )
        return {
            "ok": True,
            "data": dashboard.add_account(
                payload.student_id, payload.label, payload.password,
                user_id=int(user["id"]), user=user,
            ),
        }

    @app.post("/api/accounts/refresh-all")
    def refresh_all_accounts(user: Dict[str, Any] = Depends(require_quota)):
        return {"ok": True, "data": dashboard.refresh_all_accounts(user)}

    @app.put("/api/accounts/{account_id}")
    def update_account(
        account_id: int, payload: AccountUpdate, user: Dict[str, Any] = Depends(require_quota)
    ):
        dashboard.require_account_access(account_id, user)
        return {
            "ok": True,
            "data": dashboard.update_account(
                account_id,
                label=payload.label,
                enabled=payload.enabled,
                password=payload.password,
                user=user,
            ),
        }

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {"ok": True, "data": dashboard.delete_account(account_id, user)}

    @app.post("/api/accounts/{account_id}/verify")
    def verify_account(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {"ok": True, "data": dashboard.verify_account(account_id, user)}

    @app.post("/api/accounts/{account_id}/courses/refresh")
    def refresh_courses(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {"ok": True, "data": dashboard.refresh_account_courses(account_id, user)}

    @app.put("/api/accounts/{account_id}/targets")
    def update_targets(
        account_id: int, payload: TargetsUpdate, user: Dict[str, Any] = Depends(require_quota)
    ):
        dashboard.require_account_access(account_id, user)
        if IS_STUDENT:
            # 课次制：成功才扣，余额流转。进行中的目标数不得超过余额，
            # 否则排名靠后的目标注定无法兑现。
            balance = dashboard.db.get_credit_balance(int(user["id"]))
            if len(payload.teaching_class_ids) > balance:
                raise DashboardError(
                    "课次余额不足：当前剩余 {} 课次，最多可设置 {} 个目标课程。"
                    "选课成功才会扣除课次，失败不扣。".format(balance, balance),
                    code="credit_exhausted",
                    status_code=403,
                )
        return {
            "ok": True,
            "data": dashboard.replace_targets(account_id, payload.teaching_class_ids, user),
        }

    @app.post("/api/accounts/{account_id}/targets/confirm-remap")
    def confirm_target_remaps(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {"ok": True, "data": dashboard.confirm_target_remaps(account_id, user)}

    @app.post("/api/accounts/{account_id}/monitor/start")
    def start_monitor(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {
            "ok": True,
            "data": dashboard.start_account_monitor(account_id, resume=False, user=user),
        }

    @app.post("/api/accounts/{account_id}/monitor/resume")
    def resume_monitor(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {
            "ok": True,
            "data": dashboard.start_account_monitor(account_id, resume=True, user=user),
        }

    @app.post("/api/accounts/{account_id}/monitor/stop")
    def stop_monitor(account_id: int, user: Dict[str, Any] = Depends(require_quota)):
        dashboard.require_account_access(account_id, user)
        return {"ok": True, "data": dashboard.stop_account_monitor(account_id, user)}

    @app.post("/api/monitors/start-all")
    def start_all_monitors(user: Dict[str, Any] = Depends(require_quota)):
        return {"ok": True, "data": dashboard.start_all_monitors(user)}

    @app.post("/api/monitors/stop-all")
    def stop_all_monitors(user: Dict[str, Any] = Depends(require_quota)):
        return {"ok": True, "data": dashboard.stop_all_monitors(user)}

    @app.get("/api/challenges")
    def challenges(user: Dict[str, Any] = Depends(require_auth)):
        return {"ok": True, "data": dashboard.list_challenges(user)}

    @app.get("/api/challenges/{challenge_id}")
    def challenge(challenge_id: str, user: Dict[str, Any] = Depends(require_auth)):
        return {"ok": True, "data": dashboard.get_challenge(challenge_id, user)}

    @app.post("/api/challenges/{challenge_id}/refresh")
    def refresh_challenge(challenge_id: str, user: Dict[str, Any] = Depends(require_quota)):
        return {"ok": True, "data": dashboard.refresh_challenge(challenge_id, user)}

    @app.post("/api/challenges/{challenge_id}")
    def submit_challenge(
        challenge_id: str, payload: CaptchaSubmit, user: Dict[str, Any] = Depends(require_quota)
    ):
        return {"ok": True, "data": dashboard.submit_challenge(challenge_id, payload.code, user)}

    @app.post("/api/accounts/{account_id}/targets/{teaching_class_id}/captcha")
    def selection_captcha(
        account_id: int, teaching_class_id: str, user: Dict[str, Any] = Depends(require_quota)
    ):
        return {
            "ok": True,
            "data": dashboard.create_selection_challenge(account_id, teaching_class_id, user),
        }

    @app.get("/api/events")
    def events(token: Optional[str] = Query(default=None)):
        """SSE 事件流。EventSource 无法携带 Authorization 头，改用 token 查询参数。"""
        payload = _parse_token(token or "")
        user = (
            dashboard.db.get_user(int(payload["uid"])) if payload is not None else None
        )
        visible_ids = dashboard._visible_account_ids(user) if user is not None else None

        def encode_events():
            for event in dashboard.stream_events():
                if visible_ids is not None and event.get("event_type") != "keepalive":
                    account_id = event.get("account_id")
                    if account_id is None:
                        data = event.get("data")
                        if isinstance(data, dict):
                            account_id = data.get("account_id")
                    if account_id is not None and int(account_id) not in visible_ids:
                        continue
                yield "event: update\ndata: {}\n\n".format(
                    json.dumps(event, ensure_ascii=False)
                )

        return StreamingResponse(
            encode_events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get("/api/accounts/{account_id}/courses/export")
    def export_courses(
        account_id: int, user: Dict[str, Any] = Depends(require_auth)
    ):
        descriptor, raw_path = tempfile.mkstemp(prefix="syu-courses-", suffix=".xlsx")
        os.close(descriptor)
        path = dashboard.export_courses(account_id, Path(raw_path), user)
        return FileResponse(
            path,
            filename="沈阳大学公选课.xlsx",
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            background=BackgroundTask(lambda: path.unlink(missing_ok=True)),
        )

    if WEB_DIST.exists():
        assets = WEB_DIST / "assets"
        if assets.exists():
            app.mount("/assets", StaticFiles(directory=assets), name="assets")

        @app.get("/{full_path:path}")
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API route not found")
            candidate = (WEB_DIST / full_path).resolve()
            if full_path and candidate.is_file() and WEB_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(WEB_DIST / "index.html")

    else:

        @app.get("/", response_class=HTMLResponse)
        def missing_frontend():
            return """
            <!doctype html><html lang="zh-CN"><meta charset="utf-8">
            <title>沈大 · 课巡</title>
            <body style="font-family:system-ui;padding:48px;background:#f5f2ea;color:#17211d">
            <h1>前端尚未构建</h1><p>请先在 web 目录运行 npm run build。</p></body></html>
            """

    return app
