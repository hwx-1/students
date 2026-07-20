from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .dashboard_service import DashboardError, DashboardService, ManualLoginRequired
from .errors import ApiError


WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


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

    @app.middleware("http")
    async def local_mutation_guard(request: Request, call_next):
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

    @app.get("/api/state")
    def state(account_id: Optional[int] = Query(default=None, ge=1)):
        return {"ok": True, "data": dashboard.get_state(account_id)}

    @app.post("/api/settings/validate-url")
    def validate_url(payload: SiteValidate):
        return {"ok": True, "data": dashboard.validate_site(payload.base_url)}

    @app.put("/api/settings")
    def save_settings(payload: SettingsUpdate):
        return {"ok": True, "data": dashboard.save_settings(payload.model_dump())}

    @app.post("/api/accounts")
    def add_account(payload: AccountCreate):
        return {
            "ok": True,
            "data": dashboard.add_account(payload.student_id, payload.label, payload.password),
        }

    @app.post("/api/accounts/refresh-all")
    def refresh_all_accounts():
        return {"ok": True, "data": dashboard.refresh_all_accounts()}

    @app.put("/api/accounts/{account_id}")
    def update_account(account_id: int, payload: AccountUpdate):
        return {
            "ok": True,
            "data": dashboard.update_account(
                account_id,
                label=payload.label,
                enabled=payload.enabled,
                password=payload.password,
            ),
        }

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int):
        return {"ok": True, "data": dashboard.delete_account(account_id)}

    @app.post("/api/accounts/{account_id}/verify")
    def verify_account(account_id: int):
        return {"ok": True, "data": dashboard.verify_account(account_id)}

    @app.post("/api/accounts/{account_id}/courses/refresh")
    def refresh_courses(account_id: int):
        return {"ok": True, "data": dashboard.refresh_account_courses(account_id)}

    @app.put("/api/accounts/{account_id}/targets")
    def update_targets(account_id: int, payload: TargetsUpdate):
        return {
            "ok": True,
            "data": dashboard.replace_targets(account_id, payload.teaching_class_ids),
        }

    @app.post("/api/accounts/{account_id}/targets/confirm-remap")
    def confirm_target_remaps(account_id: int):
        return {"ok": True, "data": dashboard.confirm_target_remaps(account_id)}

    @app.post("/api/accounts/{account_id}/monitor/start")
    def start_monitor(account_id: int):
        return {"ok": True, "data": dashboard.start_account_monitor(account_id, resume=False)}

    @app.post("/api/accounts/{account_id}/monitor/resume")
    def resume_monitor(account_id: int):
        return {"ok": True, "data": dashboard.start_account_monitor(account_id, resume=True)}

    @app.post("/api/accounts/{account_id}/monitor/stop")
    def stop_monitor(account_id: int):
        return {"ok": True, "data": dashboard.stop_account_monitor(account_id)}

    @app.post("/api/monitors/start-all")
    def start_all_monitors():
        return {"ok": True, "data": dashboard.start_all_monitors()}

    @app.post("/api/monitors/stop-all")
    def stop_all_monitors():
        return {"ok": True, "data": dashboard.stop_all_monitors()}

    @app.get("/api/challenges")
    def challenges():
        return {"ok": True, "data": dashboard.list_challenges()}

    @app.get("/api/challenges/{challenge_id}")
    def challenge(challenge_id: str):
        return {"ok": True, "data": dashboard.get_challenge(challenge_id)}

    @app.post("/api/challenges/{challenge_id}/refresh")
    def refresh_challenge(challenge_id: str):
        return {"ok": True, "data": dashboard.refresh_challenge(challenge_id)}

    @app.post("/api/challenges/{challenge_id}")
    def submit_challenge(challenge_id: str, payload: CaptchaSubmit):
        return {"ok": True, "data": dashboard.submit_challenge(challenge_id, payload.code)}

    @app.post("/api/accounts/{account_id}/targets/{teaching_class_id}/captcha")
    def selection_captcha(account_id: int, teaching_class_id: str):
        return {
            "ok": True,
            "data": dashboard.create_selection_challenge(account_id, teaching_class_id),
        }

    @app.get("/api/events")
    def events():
        def encode_events():
            for event in dashboard.stream_events():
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
    def export_courses(account_id: int):
        descriptor, raw_path = tempfile.mkstemp(prefix="syu-courses-", suffix=".xlsx")
        os.close(descriptor)
        path = dashboard.export_courses(account_id, Path(raw_path))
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
