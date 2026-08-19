from __future__ import annotations

import base64
import queue
import random
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Set

from .client import QiangzhiClient, normalize_base_url
from .config import AppConfig, CredentialStore, PollSettings, TargetSpec
from .database import DashboardDatabase, utc_now
from .errors import ApiError, AuthenticationError, CaptchaError, ConfigurationError, SessionExpired
from .exporter import export_excel
from .models import Course, SelectionResult, find_conflicts, normalize_text
from .monitor import (
    ALREADY_SELECTED_TOKENS,
    CAPTCHA_TOKENS,
    FULL_TOKENS,
    PERMANENT_TOKENS,
    SESSION_TOKENS,
    TRANSIENT_TOKENS,
)
from .notify import notify
from .ocr import CaptchaSolver


ACTIVE_MONITOR_STATES = {
    "running",
    "waiting_manual_login",
    "backing_off",
    "stopping",
}
MAX_ACCOUNTS = 10
BACKOFF_SECONDS = (5.0, 10.0, 20.0, 60.0)
VERIFY_RETRY_DELAY_SECONDS = 30.0


class DashboardError(Exception):
    def __init__(
        self,
        message: str,
        code: str = "dashboard_error",
        status_code: int = 400,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}


class ManualLoginRequired(DashboardError):
    def __init__(
        self,
        image_data_url: str,
        context: str,
        challenge_id: str,
        account_id: int,
        message: str = "需要人工输入登录验证码",
    ) -> None:
        super().__init__(message, code="manual_login_required", status_code=409)
        self.image_data_url = image_data_url
        self.context = context
        self.challenge_id = challenge_id
        self.account_id = account_id


def _course_dict(course: Course) -> Dict[str, Any]:
    return {
        "teaching_class_id": course.teaching_class_id,
        "course_code": course.course_code,
        "name": course.name,
        "credits": course.credits,
        "hours": course.hours,
        "teacher": course.teacher,
        "schedule": course.schedule,
        "location": course.location,
        "campus": course.campus,
        "capacity": course.capacity,
        "enrolled": course.enrolled,
        "remaining": course.remaining,
        "conflict_message": course.conflict_message,
        "restriction_message": course.restriction_message,
        "category": course.category,
        "nature": course.nature,
        "selectable": not bool(course.conflict_message or course.restriction_message),
        "arrangements": list(course.arrangements),
    }


def _mask_student_id(student_id: str) -> str:
    value = str(student_id or "")
    if len(value) <= 2:
        return "*" * len(value)
    if len(value) <= 6:
        return value[:1] + "*" * (len(value) - 2) + value[-1:]
    return value[:2] + "*" * (len(value) - 4) + value[-2:]


class EventBus:
    def __init__(self) -> None:
        self._subscribers: Set[queue.Queue] = set()
        self._lock = threading.Lock()

    def publish(self, event: Dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(event)
            except queue.Full:
                try:
                    subscriber.get_nowait()
                    subscriber.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass

    def subscribe(self) -> queue.Queue:
        subscriber: queue.Queue = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(subscriber)


@dataclass
class AccountRuntime:
    account_id: int
    stop_event: threading.Event = field(default_factory=threading.Event)
    login_ready: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    thread: Optional[threading.Thread] = None
    client: Optional[QiangzhiClient] = None
    authenticated_client: Optional[QiangzhiClient] = None


@dataclass
class ManualChallenge:
    challenge_id: str
    account_id: int
    kind: str
    context: str
    image: bytes
    created_monotonic: float
    client: Optional[QiangzhiClient] = None
    teaching_class_id: str = ""


class DashboardService:
    def __init__(
        self,
        database: Optional[DashboardDatabase] = None,
        config_path: Optional[Path] = None,
    ) -> None:
        self.db = database or DashboardDatabase()
        self.config_path = config_path or Path(__file__).resolve().parent.parent / "config.yaml"
        self.db.migrate_config(self.config_path)
        self.db.migrate_to_multi_account()
        self.credentials = CredentialStore()
        self.events = EventBus()
        self._solver: Optional[CaptchaSolver] = None
        self._service_lock = threading.RLock()
        self._runtimes: Dict[int, AccountRuntime] = {}
        self._challenges: Dict[str, ManualChallenge] = {}
        self._caffeinate: Optional[subprocess.Popen] = None

        interrupted = self.db.interrupt_active_account_monitors()
        for account_id in interrupted:
            self._emit(
                "warning",
                "monitor_interrupted",
                "检测到上次监控意外中断，请人工恢复",
                account_id=account_id,
            )

    @property
    def solver(self) -> CaptchaSolver:
        if self._solver is None:
            self._solver = CaptchaSolver()
        return self._solver

    def _emit(
        self,
        level: str,
        event_type: str,
        message: str,
        data: Optional[Dict[str, Any]] = None,
        account_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        payload = dict(data or {})
        if account_id is not None:
            payload.setdefault("account_id", account_id)
        event = self.db.add_event(level, event_type, message, payload, account_id=account_id)
        self.events.publish(event)
        return event

    def stream_events(self) -> Generator[Dict[str, Any], None, None]:
        subscriber = self.events.subscribe()
        try:
            while True:
                try:
                    yield subscriber.get(timeout=15)
                except queue.Empty:
                    yield {"event_type": "keepalive", "created_at": utc_now()}
        finally:
            self.events.unsubscribe(subscriber)

    def _require_account(self, account_id: int) -> Dict[str, Any]:
        account = self.db.get_account(account_id)
        if account is None:
            raise DashboardError("账号不存在", "account_missing", 404)
        return account

    @staticmethod
    def _user_is_admin(user: Optional[Dict[str, Any]]) -> bool:
        return bool(user is not None and int(user.get("is_admin") or 0))

    def _visible_accounts(self, user: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """返回指定用户可见的教务账号（管理员可见全部，普通用户仅自己的）。"""
        accounts = self.db.list_accounts()
        if self._user_is_admin(user):
            return accounts
        uid = int(user["id"]) if user else -1
        return [
            account for account in accounts
            if account.get("user_id") is not None and int(account["user_id"]) == uid
        ]

    def _visible_account_ids(self, user: Optional[Dict[str, Any]] = None) -> set:
        return {int(account["id"]) for account in self._visible_accounts(user)}

    def require_account_access(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """校验用户对账号的访问权限：不存在或非本人（且非管理员）则报错。"""
        account = self._require_account(account_id)
        if not self._user_is_admin(user):
            uid = int(user["id"]) if user else -1
            owner = account.get("user_id")
            if owner is None or int(owner) != uid:
                # 统一按不存在处理，避免泄露他人账号是否存在
                raise DashboardError("账号不存在", "account_missing", 404)
        return account

    def _runtime(self, account_id: int) -> AccountRuntime:
        with self._service_lock:
            runtime = self._runtimes.get(account_id)
            if runtime is None:
                runtime = AccountRuntime(account_id=account_id)
                self._runtimes[account_id] = runtime
            return runtime

    def _account_is_active(self, account_id: int) -> bool:
        return self.db.get_account_monitor(account_id).get("status") in ACTIVE_MONITOR_STATES

    def _any_monitor_active(self) -> bool:
        return any(
            account.get("monitor_status") in ACTIVE_MONITOR_STATES
            for account in self.db.list_accounts()
        )

    def _global_config(self, account: str = "validation", require_deadline: bool = False) -> AppConfig:
        values = self.db.get_settings()
        config = AppConfig(
            account=account,
            base_url=str(values.get("base_url") or "").rstrip("/"),
            round_id=str(values.get("round_id") or "").strip(),
            deadline_text=str(values.get("deadline") or "").strip(),
            timezone=str(values.get("timezone") or "Asia/Shanghai"),
            verify_tls=bool(values.get("verify_tls", True)),
            poll=PollSettings(
                min_interval_seconds=float(values.get("min_interval_seconds", 8)),
                max_interval_seconds=float(values.get("max_interval_seconds", 12)),
                request_spacing_seconds=float(values.get("request_spacing_seconds", 1.2)),
                max_captcha_attempts=int(values.get("max_captcha_attempts", 3)),
            ),
        )
        config.validate()
        if require_deadline:
            if config.deadline <= datetime.now(config.deadline.tzinfo):
                raise DashboardError("截止时间已经过去，请先修改", "deadline_expired")
        return config

    def _account_config(self, account_id: int, require_deadline: bool = False) -> AppConfig:
        account = self._require_account(account_id)
        return self._global_config(str(account["student_id"]), require_deadline=require_deadline)

    def _password(self, account: Dict[str, Any]) -> str:
        try:
            password = self.credentials.get(str(account["student_id"]))
        except ConfigurationError as exc:
            raise DashboardError(str(exc), "credential_store_error", 500) from exc
        if not password:
            raise DashboardError("请先保存该账号的教务系统密码", "password_missing")
        return password

    # Global settings and shared site ----------------------------------------

    def validate_site(self, value: str) -> Dict[str, str]:
        if self._any_monitor_active():
            raise DashboardError("仍有账号正在监控，停止后才能检测网址", "global_settings_locked", 423)
        settings = self.db.get_settings()
        try:
            return QiangzhiClient.probe(
                normalize_base_url(value),
                verify_tls=bool(settings.get("verify_tls", True)),
            )
        except ApiError as exc:
            raise DashboardError(str(exc), "site_validation_failed", 422) from exc

    def save_settings(self, values: Dict[str, Any], user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._any_monitor_active():
            raise DashboardError("仍有账号正在监控，停止后才能修改全局设置", "global_settings_locked", 423)
        allowed = {
            "base_url",
            "deadline",
            "round_id",
            "min_interval_seconds",
            "max_interval_seconds",
            "request_spacing_seconds",
            "max_captcha_attempts",
        }
        updates = {key: value for key, value in values.items() if key in allowed}
        current = self.db.get_settings()
        old_url = normalize_base_url(str(current.get("base_url") or ""))
        candidate_url = normalize_base_url(str(updates.get("base_url", old_url)))
        url_changed = candidate_url != old_url
        if url_changed:
            detection = self.validate_site(candidate_url)
            updates.update(
                {
                    "base_url": detection["base_url"],
                    "login_base_url": detection["login_base_url"],
                    "site_name": detection["site_name"],
                    "site_prefix": detection["site_prefix"],
                    "url_validated_at": utc_now(),
                }
            )
        else:
            updates["base_url"] = candidate_url
        combined = dict(current)
        combined.update(updates)
        try:
            AppConfig(
                account="validation",
                base_url=str(combined.get("base_url") or ""),
                round_id=str(combined.get("round_id") or ""),
                deadline_text=str(combined.get("deadline") or ""),
                timezone=str(combined.get("timezone") or "Asia/Shanghai"),
                verify_tls=bool(combined.get("verify_tls", True)),
                poll=PollSettings(
                    min_interval_seconds=float(combined.get("min_interval_seconds", 8)),
                    max_interval_seconds=float(combined.get("max_interval_seconds", 12)),
                    request_spacing_seconds=float(combined.get("request_spacing_seconds", 1.2)),
                    max_captcha_attempts=int(combined.get("max_captcha_attempts", 3)),
                ),
            ).validate()
        except (ConfigurationError, TypeError, ValueError) as exc:
            raise DashboardError(str(exc), "invalid_settings") from exc
        self.db.set_settings(updates)
        if url_changed:
            self.db.mark_all_targets_needs_remap()
            self._clear_all_challenges()
            self._emit(
                "warning",
                "site_url_changed",
                "共享选课中心网址已更新；旧目标需要刷新并确认匹配",
            )
        else:
            self._emit("info", "settings_saved", "全局监控设置已保存")
        return self.get_state(user=user)

    # Accounts ---------------------------------------------------------------

    def add_account(
        self,
        student_id: str,
        label: str,
        password: str,
        user_id: Optional[int] = None,
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        student_id = str(student_id or "").strip()
        if not student_id or not password:
            raise DashboardError("学号和密码不能为空", "account_fields_missing")
        own_accounts = [
            account
            for account in self.db.list_accounts()
            if account.get("user_id") is not None
            and user_id is not None
            and int(account["user_id"]) == int(user_id)
        ]
        label = str(label or "").strip() or "账号 {}".format(len(own_accounts) + 1)
        if len(own_accounts) >= MAX_ACCOUNTS:
            raise DashboardError("最多只能添加 {} 个账号".format(MAX_ACCOUNTS), "account_limit", 409)
        if self.db.get_account_by_student_id(student_id):
            raise DashboardError("该学号已经存在", "account_duplicate", 409)
        try:
            account = self.db.create_account(student_id, label, status="pending", user_id=user_id)
        except sqlite3.IntegrityError as exc:
            raise DashboardError("该学号已经存在", "account_duplicate", 409) from exc
        try:
            self.credentials.set(student_id, password)
        except ConfigurationError as exc:
            self.db.delete_account(int(account["id"]))
            raise DashboardError(str(exc), "credential_store_error", 500) from exc
        account_id = int(account["id"])
        self._emit("info", "account_added", "已添加账号，正在验证登录", account_id=account_id)
        try:
            return self.verify_account(account_id, user)
        except ApiError as exc:
            self._emit(
                "warning",
                "account_pending",
                "教务系统暂时不可访问，账号已保存为待验证：{}".format(exc),
                account_id=account_id,
            )
            return self.get_state(account_id, user)

    def update_account(
        self,
        account_id: int,
        label: Optional[str] = None,
        enabled: Optional[bool] = None,
        password: str = "",
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        account = self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("该账号正在监控，停止后才能修改", "account_locked", 423)
        updates: Dict[str, Any] = {}
        if label is not None:
            clean_label = str(label).strip()
            if not clean_label:
                raise DashboardError("账号备注不能为空", "label_missing")
            updates["label"] = clean_label
        if enabled is not None:
            updates["enabled"] = int(enabled)
        if updates:
            self.db.update_account(account_id, **updates)
        if password:
            try:
                self.credentials.set(str(account["student_id"]), password)
            except ConfigurationError as exc:
                raise DashboardError(str(exc), "credential_store_error", 500) from exc
            self.db.update_account(account_id, status="pending", last_verified_at="")
            return self.verify_account(account_id, user)
        self._emit("info", "account_updated", "账号设置已更新", account_id=account_id)
        return self.get_state(account_id, user)

    def verify_account(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        account = self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("该账号正在监控", "account_locked", 423)
        config = self._account_config(account_id)
        client = self._auto_login_client(account, config, "verify")
        client.close()
        self.db.update_account(
            account_id,
            status="verified",
            last_verified_at=utc_now(),
        )
        self._emit("success", "account_verified", "账号登录验证成功", account_id=account_id)
        return self.get_state(account_id, user)

    def delete_account(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        account = self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("请先停止该账号的监控", "account_locked", 423)
        self._clear_account_challenges(account_id)
        try:
            self.credentials.delete(str(account["student_id"]))
        except Exception:
            pass
        self.db.delete_account(account_id)
        self._emit("warning", "account_deleted", "账号及其本地课程配置已删除")
        return self.get_state(user=user)

    # Login and course refresh ------------------------------------------------

    @staticmethod
    def _image_data_url(image: bytes) -> str:
        return "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")

    def _new_client(self, config: AppConfig) -> QiangzhiClient:
        settings = self.db.get_settings()
        return QiangzhiClient(
            config.base_url,
            login_base_url=str(settings.get("login_base_url") or config.base_url),
            verify_tls=config.verify_tls,
        )

    def _auto_login_client(
        self,
        account: Dict[str, Any],
        config: AppConfig,
        context: str,
    ) -> QiangzhiClient:
        client = self._new_client(config)
        password = self._password(account)
        try:
            client.login(
                str(account["student_id"]),
                password,
                self.solver,
                max_ocr_attempts=config.poll.max_captcha_attempts,
                allow_manual=False,
            )
            return client
        except AuthenticationError as exc:
            message = str(exc)
            if any(token in message for token in ("密码错误", "密码不正确", "账号不存在", "用户不存在")):
                client.close()
                self.db.update_account(int(account["id"]), status="pending", last_verified_at="")
                raise DashboardError(message, "credentials_invalid", 401) from exc
            raise self._prepare_login_challenge(int(account["id"]), client, context) from exc
        except Exception:
            client.close()
            raise

    def _prepare_login_challenge(
        self,
        account_id: int,
        client: QiangzhiClient,
        context: str,
    ) -> ManualLoginRequired:
        image = client.fetch_login_captcha()
        challenge = ManualChallenge(
            challenge_id=uuid.uuid4().hex,
            account_id=account_id,
            kind="login",
            context=context,
            image=image,
            created_monotonic=time.monotonic(),
            client=client,
        )
        with self._service_lock:
            for challenge_id, existing in list(self._challenges.items()):
                if existing.account_id == account_id and existing.kind == "login":
                    self._challenges.pop(challenge_id, None)
                    if existing.client is not client and existing.client is not None:
                        existing.client.close()
            self._challenges[challenge.challenge_id] = challenge
        self._emit(
            "warning",
            "manual_login_required",
            "登录验证码需要人工输入",
            {"challenge_id": challenge.challenge_id, "context": context},
            account_id,
        )
        account = self._require_account(account_id)
        notify("{} 需要登录验证码".format(account["label"]), "请回到课巡页面处理")
        return ManualLoginRequired(
            self._image_data_url(image),
            context,
            challenge.challenge_id,
            account_id,
        )

    def _fetch_with_client(
        self,
        account_id: int,
        client: QiangzhiClient,
        config: AppConfig,
    ) -> List[Course]:
        selection_round = client.choose_round(config.round_id)
        client.enter_round(selection_round.round_id)
        courses = client.fetch_courses(page_size=200)
        self.db.save_account_courses(account_id, courses)
        self.db.set_account_monitor(account_id, round_id=selection_round.round_id)
        self.db.update_account(account_id, round_name=selection_round.name)
        self._migrate_legacy_targets(account_id, courses)
        self._emit(
            "success",
            "courses_refreshed",
            "已解析 {} 个公选课教学班".format(len(courses)),
            {"course_count": len(courses)},
            account_id,
        )
        return courses

    def _migrate_legacy_targets(self, account_id: int, courses: List[Course]) -> None:
        if self.db.list_account_targets(account_id):
            return
        settings = self.db.get_settings()
        raw_targets = settings.get("legacy_targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            return
        first_account = self.db.list_accounts()[0] if self.db.list_accounts() else None
        if not first_account or int(first_account["id"]) != account_id:
            return
        matches: List[str] = []
        for raw in raw_targets[:5]:
            if not isinstance(raw, dict):
                continue
            target = TargetSpec(
                course_code=str(raw.get("course_code") or "").strip(),
                teacher=str(raw.get("teacher") or "").strip(),
                schedule=str(raw.get("schedule") or "").strip(),
            )
            found = [course for course in courses if course.key == target.key]
            if len(found) == 1:
                matches.append(found[0].teaching_class_id)
        if matches:
            self.db.replace_account_targets(account_id, matches)
            self._emit(
                "info",
                "legacy_targets_migrated",
                "已迁移 {} 门原有目标课程".format(len(matches)),
                account_id=account_id,
            )
        self.db.set_settings({"legacy_targets": []})

    def refresh_account_courses(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        account = self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("该账号正在监控，停止后才能刷新课程", "account_locked", 423)
        if account["status"] != "verified":
            raise DashboardError("请先验证该账号登录", "account_unverified", 409)
        config = self._account_config(account_id)
        client = self._auto_login_client(account, config, "refresh")
        try:
            self._fetch_with_client(account_id, client, config)
        finally:
            client.close()
        return self.get_state(account_id, user)

    def refresh_all_accounts(self, user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._any_monitor_active():
            raise DashboardError("仍有账号正在监控", "global_settings_locked", 423)
        spacing = float(self.db.get_setting("request_spacing_seconds", 1.2))
        accounts = [
            account for account in self._visible_accounts(user) if account["enabled"]
        ]
        for index, account in enumerate(accounts):
            account_id = int(account["id"])
            if account["status"] != "verified":
                continue
            try:
                self.refresh_account_courses(account_id)
            except ManualLoginRequired:
                continue
            except DashboardError as exc:
                self._emit(
                    "warning",
                    "refresh_skipped",
                    "刷新失败：{}".format(exc),
                    account_id=account_id,
                )
            if index < len(accounts) - 1:
                time.sleep(max(0.5, spacing))
        return self.get_state(user=user)

    # Targets ----------------------------------------------------------------

    def replace_targets(
        self,
        account_id: int,
        teaching_class_ids: List[str],
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("该账号正在监控，停止后才能修改目标", "account_locked", 423)
        if len(teaching_class_ids) > 5:
            raise DashboardError("每个账号最多选择 5 门课程", "target_limit")
        if len(teaching_class_ids) != len(set(teaching_class_ids)):
            raise DashboardError("目标课程不能重复", "target_duplicate")
        courses: List[Course] = []
        for teaching_class_id in teaching_class_ids:
            course = self.db.get_account_course(account_id, teaching_class_id)
            if course is None:
                raise DashboardError("目标课程不存在或已失效", "course_missing")
            if course.conflict_message or course.restriction_message:
                raise DashboardError(
                    "{}：{}".format(
                        course.name,
                        course.conflict_message or course.restriction_message,
                    ),
                    "course_blocked",
                )
            courses.append(course)
        conflicts = find_conflicts(courses)
        if conflicts:
            left, right = conflicts[0]
            raise DashboardError(
                "{} 与 {} 上课时间冲突".format(left.name, right.name),
                "target_time_conflict",
            )
        try:
            self.db.replace_account_targets(account_id, teaching_class_ids)
        except ValueError as exc:
            raise DashboardError(str(exc), "course_missing") from exc
        self._emit(
            "info",
            "targets_updated",
            "已更新 {} 门目标课程".format(len(teaching_class_ids)),
            account_id=account_id,
        )
        return self.get_state(account_id, user)

    def confirm_target_remaps(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        self._require_account(account_id)
        if self._account_is_active(account_id):
            raise DashboardError("该账号正在监控", "account_locked", 423)
        count = self.db.confirm_account_remaps(account_id)
        if count == 0:
            raise DashboardError("没有可确认的精确匹配目标", "remap_empty", 409)
        self._emit(
            "success",
            "targets_remapped",
            "已确认 {} 门旧目标的精确匹配".format(count),
            account_id=account_id,
        )
        return self.get_state(account_id, user)

    def _target_payloads(self, account_id: int) -> List[Dict[str, Any]]:
        payloads: List[Dict[str, Any]] = []
        for item in self.db.list_account_targets(account_id):
            payload = _course_dict(item["course"])
            payload.update(
                {
                    "priority": item["priority"],
                    "status": item["status"],
                    "message": item["message"],
                    "updated_at": item["updated_at"],
                    "active": item["active"],
                }
            )
            payloads.append(payload)
        return payloads

    # Manual challenges ------------------------------------------------------

    def _challenge_summary(self, challenge: ManualChallenge, include_image: bool = False) -> Dict[str, Any]:
        account = self.db.get_account(challenge.account_id)
        course = (
            self.db.get_account_course(challenge.account_id, challenge.teaching_class_id)
            if challenge.teaching_class_id
            else None
        )
        payload: Dict[str, Any] = {
            "challenge_id": challenge.challenge_id,
            "account_id": challenge.account_id,
            "account_label": str(account["label"] if account else "已删除账号"),
            "masked_student_id": _mask_student_id(str(account["student_id"] if account else "")),
            "kind": challenge.kind,
            "context": challenge.context,
            "teaching_class_id": challenge.teaching_class_id,
            "course_name": course.name if course else "",
            "expires_in_seconds": max(
                0,
                int(120 - (time.monotonic() - challenge.created_monotonic)),
            ),
        }
        if include_image:
            payload["image_data_url"] = self._image_data_url(challenge.image)
        return payload

    def list_challenges(self, user: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        visible_ids = self._visible_account_ids(user) if user is not None else None
        with self._service_lock:
            challenges = list(self._challenges.values())
        result = [
            self._challenge_summary(item)
            for item in challenges
            if visible_ids is None or int(item.account_id) in visible_ids
        ]
        existing_selection = {
            (item["account_id"], item["teaching_class_id"])
            for item in result
            if item["kind"] == "selection"
        }
        for account in self._visible_accounts(user):
            account_id = int(account["id"])
            for target in self.db.list_account_targets(account_id):
                course = target["course"]
                key = (account_id, course.teaching_class_id)
                if target["status"] == "waiting_manual" and key not in existing_selection:
                    result.append(
                        {
                            "challenge_id": "",
                            "account_id": account_id,
                            "account_label": account["label"],
                            "masked_student_id": _mask_student_id(account["student_id"]),
                            "kind": "selection",
                            "context": "monitor",
                            "teaching_class_id": course.teaching_class_id,
                            "course_name": course.name,
                            "expires_in_seconds": 0,
                        }
                    )
        return result

    def _require_challenge(
        self, challenge_id: str, user: Optional[Dict[str, Any]] = None
    ) -> "ManualChallenge":
        with self._service_lock:
            challenge = self._challenges.get(challenge_id)
        if challenge is None:
            raise DashboardError("验证码任务不存在或已完成", "challenge_missing", 404)
        if user is not None:
            self.require_account_access(int(challenge.account_id), user)
        return challenge

    def get_challenge(
        self, challenge_id: str, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        challenge = self._require_challenge(challenge_id, user)
        return self._challenge_summary(challenge, include_image=True)

    def refresh_challenge(
        self, challenge_id: str, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        challenge = self._require_challenge(challenge_id, user)
        if challenge.kind == "login":
            if challenge.client is None:
                raise DashboardError("登录会话已经失效", "monitor_session_missing", 409)
            image = challenge.client.fetch_login_captcha()
        else:
            runtime = self._runtime(challenge.account_id)
            with runtime.lock:
                if runtime.client is None:
                    raise DashboardError("监控会话尚未就绪", "monitor_session_missing", 409)
                image = runtime.client.fetch_selection_captcha()
        challenge.image = image
        challenge.created_monotonic = time.monotonic()
        return self._challenge_summary(challenge, include_image=True)

    def submit_challenge(
        self, challenge_id: str, code: str, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        challenge = self._require_challenge(challenge_id, user)
        if time.monotonic() - challenge.created_monotonic > 120:
            self.refresh_challenge(challenge_id, user)
            raise DashboardError("验证码已过期，已自动换一张", "captcha_expired", 409)
        if challenge.kind == "selection":
            return self._submit_selection_challenge(challenge, code, user)
        return self._submit_login_challenge(challenge, code, user)

    def _submit_login_challenge(
        self, challenge: ManualChallenge, code: str, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        account = self._require_account(challenge.account_id)
        client = challenge.client
        if client is None:
            raise DashboardError("登录会话已经失效", "monitor_session_missing", 409)
        password = self._password(account)
        try:
            success, message = client.submit_login(
                str(account["student_id"]),
                password,
                code.strip(),
            )
        except AuthenticationError as exc:
            self.db.update_account(challenge.account_id, status="pending", last_verified_at="")
            raise DashboardError(str(exc), "credentials_invalid", 401) from exc
        if not success:
            challenge.image = client.fetch_login_captcha()
            challenge.created_monotonic = time.monotonic()
            raise DashboardError("验证码错误，已自动换一张", "captcha_invalid", 409)
        with self._service_lock:
            self._challenges.pop(challenge.challenge_id, None)
        if challenge.context == "monitor":
            runtime = self._runtime(challenge.account_id)
            with runtime.lock:
                if runtime.authenticated_client is not None:
                    runtime.authenticated_client.close()
                runtime.authenticated_client = client
                challenge.client = None
                runtime.login_ready.set()
        elif challenge.context == "refresh":
            try:
                self._fetch_with_client(
                    challenge.account_id,
                    client,
                    self._account_config(challenge.account_id),
                )
            finally:
                client.close()
                challenge.client = None
        else:
            client.close()
            challenge.client = None
        self.db.update_account(
            challenge.account_id,
            status="verified",
            last_verified_at=utc_now(),
        )
        self._emit(
            "success",
            "manual_login_success",
            "人工登录验证码验证成功",
            {"context": challenge.context},
            challenge.account_id,
        )
        return self.get_state(challenge.account_id, user)

    def create_selection_challenge(
        self,
        account_id: int,
        teaching_class_id: str,
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        self.require_account_access(account_id, user)
        target = next(
            (
                item
                for item in self.db.list_account_targets(account_id)
                if item["course"].teaching_class_id == teaching_class_id
            ),
            None,
        )
        if target is None or target["status"] != "waiting_manual":
            raise DashboardError("该课程当前不需要人工验证码", "manual_selection_not_required")
        runtime = self._runtime(account_id)
        with runtime.lock:
            if runtime.client is None:
                raise DashboardError("监控会话尚未就绪", "monitor_session_missing", 409)
            image = runtime.client.fetch_selection_captcha()
        challenge = ManualChallenge(
            challenge_id=uuid.uuid4().hex,
            account_id=account_id,
            kind="selection",
            context="monitor",
            image=image,
            created_monotonic=time.monotonic(),
            teaching_class_id=teaching_class_id,
        )
        with self._service_lock:
            for existing_id, existing in list(self._challenges.items()):
                if (
                    existing.kind == "selection"
                    and existing.account_id == account_id
                    and existing.teaching_class_id == teaching_class_id
                ):
                    self._challenges.pop(existing_id, None)
            self._challenges[challenge.challenge_id] = challenge
        return self._challenge_summary(challenge, include_image=True)

    def _submit_selection_challenge(
        self,
        challenge: ManualChallenge,
        code: str,
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        course = self.db.get_account_course(
            challenge.account_id,
            challenge.teaching_class_id,
        )
        if course is None:
            raise DashboardError("课程不存在", "course_missing")
        runtime = self._runtime(challenge.account_id)
        with runtime.lock:
            if runtime.client is None:
                raise DashboardError("监控会话尚未就绪", "monitor_session_missing", 409)
            result = runtime.client.submit_course(challenge.teaching_class_id, code.strip())
            status = self._handle_selection_result(
                challenge.account_id,
                runtime.client,
                course,
                result,
                runtime,
            )
        if status == "captcha_error":
            self.db.update_account_target_status(
                challenge.account_id,
                challenge.teaching_class_id,
                "waiting_manual",
                "验证码错误，已自动刷新",
            )
            self.refresh_challenge(challenge.challenge_id)
            raise DashboardError("验证码错误，已自动换一张", "captcha_invalid", 409)
        with self._service_lock:
            self._challenges.pop(challenge.challenge_id, None)
        return self.get_state(challenge.account_id, user)

    def _clear_account_challenges(self, account_id: int) -> None:
        with self._service_lock:
            removed = [
                self._challenges.pop(challenge_id)
                for challenge_id, challenge in list(self._challenges.items())
                if challenge.account_id == account_id
            ]
        for challenge in removed:
            if challenge.client is not None:
                challenge.client.close()

    def _clear_all_challenges(self) -> None:
        with self._service_lock:
            challenges = list(self._challenges.values())
            self._challenges.clear()
        for challenge in challenges:
            if challenge.client is not None:
                challenge.client.close()

    # Monitoring -------------------------------------------------------------

    def start_account_monitor(
        self,
        account_id: int,
        resume: bool = False,
        stagger_seconds: float = 0.0,
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        account = self._require_account(account_id)
        if account["status"] != "verified":
            raise DashboardError("该账号尚未通过登录验证", "account_unverified", 409)
        config = self._account_config(account_id, require_deadline=True)
        self._password(account)
        targets = self.db.list_account_targets(account_id)
        if not targets:
            raise DashboardError("请先为该账号选择至少一门目标课程", "targets_empty")
        if any(item["status"] in {"needs_remap", "remap_ready"} for item in targets):
            raise DashboardError("旧目标尚未完成重新匹配确认", "targets_need_remap", 409)
        runtime = self._runtime(account_id)
        with runtime.lock:
            if runtime.thread is not None and runtime.thread.is_alive():
                raise DashboardError("该账号的监控已经在运行", "monitor_running", 409)
            if not resume:
                self.db.reset_account_targets(account_id)
            runtime.stop_event.clear()
            runtime.login_ready.clear()
            if runtime.authenticated_client is not None:
                runtime.authenticated_client.close()
                runtime.authenticated_client = None
            self.db.set_account_monitor(
                account_id,
                status="running",
                deadline=config.deadline.isoformat(),
                round_id=config.round_id,
                started_at=utc_now(),
                last_heartbeat=utc_now(),
                stop_reason="",
            )
            runtime.thread = threading.Thread(
                target=self._monitor_worker,
                args=(account_id, max(0.0, stagger_seconds)),
                name="syu-monitor-{}".format(account_id),
                daemon=True,
            )
            runtime.thread.start()
        self._start_caffeinate()
        self._emit(
            "success",
            "monitor_started",
            "监控已启动，共 {} 门目标课程".format(len(targets)),
            account_id=account_id,
        )
        notify("{} 已启动监控".format(account["label"]), "正在监控 {} 门公选课".format(len(targets)), sound=False)
        return self.get_state(account_id, user)

    def start_all_monitors(self, user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        accounts = [
            account for account in self._visible_accounts(user) if account["enabled"]
        ]
        if not accounts:
            raise DashboardError("没有已启用的账号", "accounts_empty")
        spacing = max(0.75, float(self.db.get_setting("request_spacing_seconds", 1.2)))
        started: List[int] = []
        skipped: List[Dict[str, Any]] = []
        for index, account in enumerate(accounts):
            account_id = int(account["id"])
            try:
                self.start_account_monitor(
                    account_id,
                    resume=account["monitor_status"] in {"interrupted", "stopped"},
                    stagger_seconds=index * spacing,
                )
                started.append(account_id)
            except DashboardError as exc:
                skipped.append({"account_id": account_id, "reason": exc.message})
                self._emit(
                    "warning",
                    "monitor_start_skipped",
                    "未启动：{}".format(exc.message),
                    account_id=account_id,
                )
        if not started:
            raise DashboardError("没有账号满足启动条件", "no_monitor_started", 409, {"skipped": skipped})
        return self.get_state(user=user)

    def stop_account_monitor(
        self, account_id: int, user: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        self._require_account(account_id)
        if not self._account_is_active(account_id):
            raise DashboardError("该账号当前没有正在运行的监控", "monitor_not_running", 409)
        runtime = self._runtime(account_id)
        self.db.set_account_monitor(account_id, status="stopping", stop_reason="用户正在停止监控")
        runtime.stop_event.set()
        runtime.login_ready.set()
        self._emit("warning", "monitor_stopping", "正在停止监控", account_id=account_id)
        return self.get_state(account_id, user)

    def stop_all_monitors(self, user: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        active = [
            int(account["id"])
            for account in self._visible_accounts(user)
            if account["monitor_status"] in ACTIVE_MONITOR_STATES
        ]
        if not active:
            raise DashboardError("当前没有正在运行的监控", "monitor_not_running", 409)
        for account_id in active:
            self.stop_account_monitor(account_id)
        return self.get_state(user=user)

    def _login_for_worker(
        self,
        account_id: int,
        runtime: AccountRuntime,
        config: AppConfig,
    ) -> Optional[QiangzhiClient]:
        account = self._require_account(account_id)
        try:
            return self._auto_login_client(account, config, "monitor")
        except ManualLoginRequired:
            self.db.set_account_monitor(
                account_id,
                status="waiting_manual_login",
                last_heartbeat=utc_now(),
            )
            while not runtime.stop_event.is_set():
                seconds_left = (config.deadline - datetime.now(config.deadline.tzinfo)).total_seconds()
                if seconds_left <= 0:
                    return None
                if runtime.login_ready.wait(timeout=min(2.0, seconds_left)):
                    runtime.login_ready.clear()
                    with runtime.lock:
                        client = runtime.authenticated_client
                        runtime.authenticated_client = None
                    if client is not None:
                        self.db.set_account_monitor(
                            account_id,
                            status="running",
                            last_heartbeat=utc_now(),
                        )
                        return client
            return None

    def _set_runtime_client(
        self,
        runtime: AccountRuntime,
        client: Optional[QiangzhiClient],
    ) -> None:
        with runtime.lock:
            previous = runtime.client
            runtime.client = client
        if previous is not None and previous is not client:
            previous.close()

    def _refresh_target(
        self,
        account_id: int,
        client: QiangzhiClient,
        course: Course,
    ) -> Optional[Course]:
        courses = client.fetch_courses(keyword=course.name, page_size=100)
        matches = [item for item in courses if item.teaching_class_id == course.teaching_class_id]
        if not matches:
            matches = [item for item in courses if item.key == course.key]
        if len(matches) != 1:
            return None
        self.db.upsert_account_course(account_id, matches[0])
        return matches[0]

    @staticmethod
    def _deadline_seconds(config: AppConfig) -> float:
        return (config.deadline - datetime.now(config.deadline.tzinfo)).total_seconds()

    def _verify_after_success(
        self,
        client: QiangzhiClient,
        course: Course,
        runtime: AccountRuntime,
    ) -> Optional[bool]:
        verification: Optional[bool] = None
        for attempt in range(3):
            if attempt and runtime.stop_event.wait(2):
                break
            verification = client.verify_selected(course)
            if verification is True or verification is None:
                break
        return verification

    def _handle_selection_result(
        self,
        account_id: int,
        client: QiangzhiClient,
        course: Course,
        result: SelectionResult,
        runtime: AccountRuntime,
    ) -> str:
        message = result.message or "系统未返回说明"
        teaching_class_id = course.teaching_class_id
        if result.success:
            verification = self._verify_after_success(client, course, runtime)
            if verification is True:
                status = "done"
                detail = "选课成功，已在选课结果或课表中确认"
                level = "success"
                event_type = "selection_success"
            elif verification is False:
                status = "verifying"
                detail = "接口返回成功，但结果页和课表均暂未发现；延迟复核后再决定是否重试"
                level = "warning"
                event_type = "selection_verifying"
            else:
                status = "done_unverified"
                detail = "接口返回成功，但结果页或课表无法可靠解析；已禁止重复提交"
                level = "warning"
                event_type = "selection_unverified"
            self.db.update_account_target_status(account_id, teaching_class_id, status, detail)
            self._emit(
                level,
                event_type,
                "{}：{}".format(course.name, detail),
                {"course_id": teaching_class_id},
                account_id,
            )
            if status == "done":
                notify("公选课提交成功", "{}：{}".format(course.name, detail))
            else:
                notify("选课结果等待复核", "{}：{}".format(course.name, detail))
            return status
        if any(token in message for token in SESSION_TOKENS):
            raise SessionExpired(message)
        if any(token in message for token in ALREADY_SELECTED_TOKENS):
            self.db.update_account_target_status(account_id, teaching_class_id, "done", message)
            self._emit("success", "already_selected", "{}：{}".format(course.name, message), account_id=account_id)
            return "done"
        if any(token in message for token in FULL_TOKENS + TRANSIENT_TOKENS):
            self._emit("info", "selection_retry", "{} 暂未成功：{}".format(course.name, message), account_id=account_id)
            return "pending"
        if any(token in message for token in CAPTCHA_TOKENS):
            return "captcha_error"
        if any(token in message for token in PERMANENT_TOKENS):
            self.db.update_account_target_status(account_id, teaching_class_id, "failed", message)
            self._emit("error", "selection_failed", "{} 已停止重试：{}".format(course.name, message), account_id=account_id)
            notify("课程无法继续选择", "{}：{}".format(course.name, message))
            return "failed"
        self.db.update_account_target_status(account_id, teaching_class_id, "paused", message)
        self._emit("warning", "selection_paused", "{} 返回未知错误：{}".format(course.name, message), account_id=account_id)
        notify("课程监控需要检查", "{}：{}".format(course.name, message))
        return "paused"

    def _attempt_auto_selection(
        self,
        account_id: int,
        client: QiangzhiClient,
        course: Course,
        config: AppConfig,
        runtime: AccountRuntime,
    ) -> None:
        for attempt in range(1, config.poll.max_captcha_attempts + 1):
            if runtime.stop_event.is_set():
                return
            image = client.fetch_selection_captcha()
            try:
                code = self.solver.solve(image, expected_lengths=(5, 4))
            except CaptchaError as exc:
                self._emit(
                    "warning",
                    "ocr_retry",
                    "{} OCR 第 {} 次失败：{}".format(course.name, attempt, exc),
                    account_id=account_id,
                )
                continue
            try:
                result = client.submit_course(course.teaching_class_id, code)
            except ApiError as exc:
                verification = self._verify_after_success(client, course, runtime)
                if verification is True:
                    self.db.update_account_target_status(
                        account_id,
                        course.teaching_class_id,
                        "done",
                        "提交响应不明确，但已在结果页确认",
                    )
                    self._emit(
                        "success",
                        "selection_verified_after_error",
                        "{} 已在结果页确认成功".format(course.name),
                        account_id=account_id,
                    )
                elif verification is False:
                    detail = "提交响应不明确，结果页和课表均暂未发现；延迟复核后再决定是否重试"
                    self.db.update_account_target_status(
                        account_id,
                        course.teaching_class_id,
                        "verifying",
                        detail,
                    )
                    self._emit(
                        "warning",
                        "selection_verifying",
                        "{}：{}".format(course.name, detail),
                        account_id=account_id,
                    )
                else:
                    detail = "提交响应不明确，复核页面也无法可靠解析；已禁止重复提交"
                    self.db.update_account_target_status(
                        account_id,
                        course.teaching_class_id,
                        "done_unverified",
                        detail,
                    )
                    self._emit(
                        "warning",
                        "selection_ambiguous",
                        "{}：{}（{}）".format(course.name, detail, exc),
                        account_id=account_id,
                    )
                return
            status = self._handle_selection_result(account_id, client, course, result, runtime)
            if status != "captcha_error":
                return
            self._emit("warning", "captcha_retry", "{} 验证码错误，正在刷新".format(course.name), account_id=account_id)

        self.db.update_account_target_status(
            account_id,
            course.teaching_class_id,
            "waiting_manual",
            "OCR 连续失败，请人工验证",
        )
        self._emit(
            "warning",
            "manual_selection_required",
            "{} 需要人工输入选课验证码；该账号的其他课程继续监控".format(course.name),
            {"course_id": course.teaching_class_id},
            account_id,
        )
        account = self._require_account(account_id)
        notify("{} 需要选课验证码".format(account["label"]), course.name)

    def _monitor_worker(self, account_id: int, stagger_seconds: float) -> None:
        runtime = self._runtime(account_id)
        client: Optional[QiangzhiClient] = None
        consecutive_errors = 0
        try:
            config = self._account_config(account_id, require_deadline=True)
            if stagger_seconds and runtime.stop_event.wait(stagger_seconds):
                return
            client = self._login_for_worker(account_id, runtime, config)
            if client is None:
                return
            selection_round = client.choose_round(config.round_id)
            client.enter_round(selection_round.round_id)
            self.db.set_account_monitor(
                account_id,
                status="running",
                round_id=selection_round.round_id,
                last_heartbeat=utc_now(),
            )
            self.db.update_account(account_id, round_name=selection_round.name)
            self._set_runtime_client(runtime, client)

            while not runtime.stop_event.is_set():
                seconds_left = self._deadline_seconds(config)
                if seconds_left <= 0:
                    self.db.set_account_monitor(
                        account_id,
                        status="expired",
                        stop_reason="已到截止时间",
                        last_heartbeat=utc_now(),
                    )
                    self._emit("warning", "monitor_expired", "已到截止时间，监控停止", account_id=account_id)
                    return

                targets = self.db.list_account_targets(account_id)
                pending = [item for item in targets if item["status"] == "pending"]
                waiting = [item for item in targets if item["status"] == "waiting_manual"]
                verifying = [item for item in targets if item["status"] == "verifying"]
                terminal = [
                    item
                    for item in targets
                    if item["status"] in ("done", "done_unverified", "failed", "paused")
                ]
                if not pending and not waiting and not verifying:
                    successes = [item for item in terminal if item["status"].startswith("done")]
                    failures = [item for item in terminal if item["status"] in ("failed", "paused")]
                    status = "completed" if not failures else "completed_with_errors"
                    self.db.set_account_monitor(
                        account_id,
                        status=status,
                        stop_reason="全部目标已处理",
                        last_heartbeat=utc_now(),
                    )
                    message = "监控完成：成功 {}，失败/暂停 {}".format(len(successes), len(failures))
                    self._emit("success" if not failures else "warning", "monitor_completed", message, account_id=account_id)
                    return

                cycle_error: Optional[Exception] = None
                for index, target in enumerate(verifying):
                    if runtime.stop_event.is_set():
                        break
                    course = target["course"]
                    try:
                        verification = client.verify_selected(course)
                        if verification is True:
                            detail = "延迟复核成功，已在选课结果或课表中确认"
                            self.db.update_account_target_status(
                                account_id,
                                course.teaching_class_id,
                                "done",
                                detail,
                            )
                            self._emit(
                                "success",
                                "selection_verified_later",
                                "{}：{}".format(course.name, detail),
                                account_id=account_id,
                            )
                            notify("公选课已确认成功", course.name)
                        elif verification is False:
                            try:
                                updated = datetime.fromisoformat(str(target["updated_at"]))
                                age = (datetime.now(updated.tzinfo) - updated).total_seconds()
                            except (TypeError, ValueError):
                                age = VERIFY_RETRY_DELAY_SECONDS
                            if age >= VERIFY_RETRY_DELAY_SECONDS:
                                detail = "选课结果和课表持续未发现该课程，恢复名额监控"
                                self.db.update_account_target_status(
                                    account_id,
                                    course.teaching_class_id,
                                    "pending",
                                    detail,
                                )
                                self._emit(
                                    "warning",
                                    "selection_verification_absent",
                                    "{}：{}".format(course.name, detail),
                                    account_id=account_id,
                                )
                        else:
                            detail = "复核页面暂时无法可靠解析，禁止重复提交"
                            self.db.update_account_target_status(
                                account_id,
                                course.teaching_class_id,
                                "done_unverified",
                                detail,
                            )
                            self._emit(
                                "warning",
                                "selection_unverified",
                                "{}：{}".format(course.name, detail),
                                account_id=account_id,
                            )
                    except SessionExpired:
                        self._emit("warning", "session_expired", "登录会话失效，正在重新登录", account_id=account_id)
                        self._set_runtime_client(runtime, None)
                        client = self._login_for_worker(account_id, runtime, config)
                        if client is None:
                            return
                        client.enter_round(self.db.get_account_monitor(account_id).get("round_id") or config.round_id)
                        self._set_runtime_client(runtime, client)
                    except ApiError as exc:
                        cycle_error = exc
                        break
                    if index < len(verifying) - 1:
                        runtime.stop_event.wait(config.poll.request_spacing_seconds)

                if cycle_error is None and pending:
                    self._emit("info", "poll_cycle", "开始新一轮检查，待处理 {} 门".format(len(pending)), account_id=account_id)
                for index, target in enumerate(pending if cycle_error is None else []):
                    if runtime.stop_event.is_set():
                        break
                    original = target["course"]
                    try:
                        refreshed = self._refresh_target(account_id, client, original)
                        if refreshed is None:
                            self._emit("warning", "course_missing", "{} 本轮未出现在课程列表".format(original.name), account_id=account_id)
                            continue
                        if refreshed.conflict_message or refreshed.restriction_message:
                            message = refreshed.conflict_message or refreshed.restriction_message
                            self.db.update_account_target_status(account_id, refreshed.teaching_class_id, "failed", message)
                            self._emit("error", "course_blocked", "{}：{}".format(refreshed.name, message), account_id=account_id)
                            continue
                        self._emit(
                            "info",
                            "course_checked",
                            "{} 当前余量 {}".format(refreshed.name, refreshed.remaining),
                            {"course_id": refreshed.teaching_class_id, "remaining": refreshed.remaining},
                            account_id,
                        )
                        if refreshed.remaining > 0:
                            self._attempt_auto_selection(account_id, client, refreshed, config, runtime)
                    except SessionExpired:
                        self._emit("warning", "session_expired", "登录会话失效，正在重新登录", account_id=account_id)
                        self._set_runtime_client(runtime, None)
                        client = self._login_for_worker(account_id, runtime, config)
                        if client is None:
                            return
                        client.enter_round(self.db.get_account_monitor(account_id).get("round_id") or config.round_id)
                        self._set_runtime_client(runtime, client)
                    except ApiError as exc:
                        cycle_error = exc
                        break
                    if index < len(pending) - 1:
                        runtime.stop_event.wait(config.poll.request_spacing_seconds)

                if cycle_error is not None:
                    delay = BACKOFF_SECONDS[min(consecutive_errors, len(BACKOFF_SECONDS) - 1)]
                    consecutive_errors += 1
                    delay += random.uniform(0, min(2.0, delay * 0.15))
                    self.db.set_account_monitor(
                        account_id,
                        status="backing_off",
                        last_heartbeat=utc_now(),
                        stop_reason="网络异常，{:.0f} 秒后重试".format(delay),
                    )
                    self._emit(
                        "warning",
                        "poll_backoff",
                        "查询异常，{:.0f} 秒后重试：{}".format(delay, cycle_error),
                        account_id=account_id,
                    )
                    runtime.stop_event.wait(min(delay, max(self._deadline_seconds(config), 0)))
                    if not runtime.stop_event.is_set():
                        self.db.set_account_monitor(account_id, status="running", stop_reason="")
                    continue

                consecutive_errors = 0
                self.db.set_account_monitor(account_id, last_heartbeat=utc_now(), stop_reason="")
                delay = random.uniform(
                    config.poll.min_interval_seconds,
                    config.poll.max_interval_seconds,
                )
                runtime.stop_event.wait(min(delay, max(self._deadline_seconds(config), 0)))
        except ManualLoginRequired:
            self.db.set_account_monitor(account_id, status="waiting_manual_login", last_heartbeat=utc_now())
        except (DashboardError, ConfigurationError, AuthenticationError, ApiError) as exc:
            self.db.set_account_monitor(
                account_id,
                status="interrupted",
                stop_reason=str(exc),
                last_heartbeat=utc_now(),
            )
            self._emit("error", "monitor_error", "监控中断：{}".format(exc), account_id=account_id)
            notify("课巡监控中断", str(exc))
        finally:
            if runtime.stop_event.is_set():
                self.db.set_account_monitor(
                    account_id,
                    status="stopped",
                    stop_reason="用户停止",
                    last_heartbeat=utc_now(),
                )
                self._emit("warning", "monitor_stopped", "监控已由用户停止", account_id=account_id)
            self._set_runtime_client(runtime, None)
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            self._clear_account_challenges(account_id)
            self._stop_caffeinate_if_idle(account_id)

    def _start_caffeinate(self) -> None:
        with self._service_lock:
            if self._caffeinate is not None and self._caffeinate.poll() is None:
                return
            try:
                self._caffeinate = subprocess.Popen(
                    ["caffeinate", "-dimsu"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._emit("info", "wake_lock_acquired", "监控期间将保持 Mac 唤醒")
            except OSError:
                self._caffeinate = None
                self._emit("warning", "wake_lock_failed", "无法启用保持唤醒，请检查系统设置")

    def _stop_caffeinate_if_idle(self, finished_account_id: int) -> None:
        with self._service_lock:
            still_running = any(
                account_id != finished_account_id
                and runtime.thread is not None
                and runtime.thread.is_alive()
                for account_id, runtime in self._runtimes.items()
            )
            if still_running:
                return
            process = self._caffeinate
            self._caffeinate = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
            self._emit("info", "wake_lock_released", "已释放 Mac 保持唤醒")

    def shutdown(self) -> None:
        """Stop local workers and release the macOS wake lock during app shutdown."""
        active_ids = [
            int(account["id"])
            for account in self.db.list_accounts()
            if account["monitor_status"] in ACTIVE_MONITOR_STATES
        ]
        for account_id in active_ids:
            runtime = self._runtime(account_id)
            runtime.stop_event.set()
            runtime.login_ready.set()
            self.db.set_account_monitor(
                account_id,
                status="stopping",
                stop_reason="本地服务正在关闭",
            )
        for account_id in active_ids:
            runtime = self._runtime(account_id)
            thread = runtime.thread
            if thread is not None and thread.is_alive():
                thread.join(timeout=3)
            if thread is not None and thread.is_alive():
                self.db.set_account_monitor(
                    account_id,
                    status="interrupted",
                    stop_reason="本地服务关闭时任务仍未退出，需要人工恢复",
                )
        self._clear_all_challenges()
        with self._service_lock:
            process = self._caffeinate
            self._caffeinate = None
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()

    # State and export -------------------------------------------------------

    def _account_payload(self, account: Dict[str, Any]) -> Dict[str, Any]:
        account_id = int(account["id"])
        try:
            has_password = bool(self.credentials.get(str(account["student_id"])))
        except ConfigurationError:
            has_password = False
        monitor = self.db.get_account_monitor(account_id)
        return {
            "id": account_id,
            "student_id": str(account["student_id"]),
            "masked_student_id": _mask_student_id(str(account["student_id"])),
            "label": str(account["label"]),
            "status": str(account["status"]),
            "enabled": bool(account["enabled"]),
            "has_password": has_password,
            "last_verified_at": str(account["last_verified_at"]),
            "last_refresh": str(account["last_refresh"]),
            "round_name": str(account["round_name"]),
            "course_count": int(account["course_count"]),
            "target_count": int(account["target_count"]),
            "completed_count": int(account["completed_count"]),
            "attention_count": int(account["attention_count"]),
            "locked": monitor.get("status") in ACTIVE_MONITOR_STATES,
            "monitor": monitor,
        }

    def get_state(
        self,
        account_id: Optional[int] = None,
        user: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        raw_accounts = self._visible_accounts(user)
        accounts = [self._account_payload(account) for account in raw_accounts]
        available_ids = {int(account["id"]) for account in raw_accounts}
        selected_id = int(account_id) if account_id is not None and int(account_id) in available_ids else None
        if selected_id is None and raw_accounts:
            selected_id = int(raw_accounts[0]["id"])
        settings = self.db.get_settings()
        workspace: Optional[Dict[str, Any]] = None
        if selected_id is not None:
            account_payload = next(item for item in accounts if item["id"] == selected_id)
            workspace = {
                "account": account_payload,
                "courses": [
                    _course_dict(course)
                    for course in self.db.list_account_courses(selected_id)
                ],
                "targets": self._target_payloads(selected_id),
                "monitor": self.db.get_account_monitor(selected_id),
            }
        visible_events = [
            event
            for event in self.db.list_events(200)
            if event.get("account_id") is None
            or int(event["account_id"]) in available_ids
        ]
        return {
            "settings": {
                "base_url": str(settings.get("base_url") or ""),
                "login_base_url": str(settings.get("login_base_url") or settings.get("base_url") or ""),
                "site_name": str(settings.get("site_name") or "强智教务系统"),
                "site_prefix": str(settings.get("site_prefix") or ""),
                "url_validated_at": str(settings.get("url_validated_at") or ""),
                "deadline": str(settings.get("deadline") or ""),
                "round_id": str(settings.get("round_id") or ""),
                "timezone": str(settings.get("timezone") or "Asia/Shanghai"),
                "min_interval_seconds": float(settings.get("min_interval_seconds", 8)),
                "max_interval_seconds": float(settings.get("max_interval_seconds", 12)),
                "request_spacing_seconds": float(settings.get("request_spacing_seconds", 1.2)),
                "max_captcha_attempts": int(settings.get("max_captcha_attempts", 3)),
                "locked": self._any_monitor_active(),
                "max_accounts": MAX_ACCOUNTS,
            },
            "accounts": accounts,
            "selected_account_id": selected_id,
            "workspace": workspace,
            "events": visible_events,
            "challenges": self.list_challenges(user),
        }

    def export_courses(
        self, account_id: int, output: Path, user: Optional[Dict[str, Any]] = None
    ) -> Path:
        self.require_account_access(account_id, user)
        courses = self.db.list_account_courses(account_id)
        if not courses:
            raise DashboardError("该账号还没有课程数据，请先刷新", "courses_empty")
        return export_excel(courses, output)
