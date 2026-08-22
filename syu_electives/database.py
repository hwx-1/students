from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import DEFAULT_BASE_URL, DEFAULT_TIMEZONE
from .edition import IS_STUDENT
from .models import Course


def _hash_password(password: str, salt: Optional[bytes] = None) -> str:
    """使用 PBKDF2-HMAC-SHA256 哈希密码。"""
    if salt is None:
        salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return salt.hex() + "$" + dk.hex()


def _verify_password(password: str, stored_hash: str) -> bool:
    """验证密码是否匹配。"""
    try:
        salt_hex, hash_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return hmac.compare_digest(dk, expected)


DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "dashboard.sqlite3"


DEFAULT_SETTINGS: Dict[str, Any] = {
    "account": "",
    "base_url": DEFAULT_BASE_URL,
    "login_base_url": "https://sdjw.syu.edu.cn",
    "round_id": "",
    "deadline": "",
    "timezone": DEFAULT_TIMEZONE,
    "verify_tls": True,
    "min_interval_seconds": 8.0,
    "max_interval_seconds": 12.0,
    "request_spacing_seconds": 1.2,
    "max_captcha_attempts": 3,
    "site_name": "强智教务系统",
    "site_prefix": "",
    "url_validated_at": "",
    "multi_account_migrated": False,
}


def utc_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DashboardDatabase:
    def __init__(self, path: Path = DEFAULT_DB_PATH) -> None:
        self.path = path.expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.path), timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE,
                    email TEXT NOT NULL DEFAULT '',
                    password_hash TEXT NOT NULL,
                    nickname TEXT NOT NULL DEFAULT '',
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    uses_left INTEGER NOT NULL DEFAULT 30,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS users_username_idx ON users(username);

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS courses (
                    teaching_class_id TEXT PRIMARY KEY,
                    course_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    teacher TEXT NOT NULL,
                    schedule TEXT NOT NULL,
                    remaining INTEGER NOT NULL DEFAULT 0,
                    conflict_message TEXT NOT NULL DEFAULT '',
                    restriction_message TEXT NOT NULL DEFAULT '',
                    data_json TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    fetched_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS courses_active_idx
                    ON courses(active, course_code, teacher);

                CREATE TABLE IF NOT EXISTS targets (
                    teaching_class_id TEXT PRIMARY KEY,
                    priority INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    message TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(teaching_class_id) REFERENCES courses(teaching_class_id)
                );

                CREATE TABLE IF NOT EXISTS monitor (
                    singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
                    status TEXT NOT NULL DEFAULT 'idle',
                    deadline TEXT NOT NULL DEFAULT '',
                    round_id TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL DEFAULT '',
                    last_heartbeat TEXT NOT NULL DEFAULT '',
                    stop_reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    data_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS events_created_idx ON events(id DESC);

                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    student_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_verified_at TEXT NOT NULL DEFAULT '',
                    last_refresh TEXT NOT NULL DEFAULT '',
                    round_name TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS account_courses (
                    account_id INTEGER NOT NULL,
                    teaching_class_id TEXT NOT NULL,
                    course_code TEXT NOT NULL,
                    name TEXT NOT NULL,
                    teacher TEXT NOT NULL,
                    schedule TEXT NOT NULL,
                    remaining INTEGER NOT NULL DEFAULT 0,
                    conflict_message TEXT NOT NULL DEFAULT '',
                    restriction_message TEXT NOT NULL DEFAULT '',
                    data_json TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    fetched_at TEXT NOT NULL,
                    PRIMARY KEY(account_id, teaching_class_id),
                    FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS account_courses_active_idx
                    ON account_courses(account_id, active, course_code, teacher);

                CREATE TABLE IF NOT EXISTS account_targets (
                    account_id INTEGER NOT NULL,
                    teaching_class_id TEXT NOT NULL,
                    priority INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    message TEXT NOT NULL DEFAULT '',
                    source_course_code TEXT NOT NULL DEFAULT '',
                    source_schedule TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(account_id, teaching_class_id),
                    FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS account_targets_priority_idx
                    ON account_targets(account_id, priority);

                CREATE TABLE IF NOT EXISTS account_monitors (
                    account_id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'idle',
                    deadline TEXT NOT NULL DEFAULT '',
                    round_id TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL DEFAULT '',
                    last_heartbeat TEXT NOT NULL DEFAULT '',
                    stop_reason TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS registration_tokens (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token TEXT NOT NULL UNIQUE,
                    note TEXT NOT NULL DEFAULT '',
                    uses INTEGER NOT NULL DEFAULT 30,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL DEFAULT '',
                    used_by INTEGER,
                    used_at TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(used_by) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS course_credits (
                    user_id INTEGER PRIMARY KEY,
                    balance INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    delta INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    ref TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, kind, ref),
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )
            event_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(events)").fetchall()
            }
            if "account_id" not in event_columns:
                connection.execute("ALTER TABLE events ADD COLUMN account_id INTEGER")

            account_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(accounts)").fetchall()
            }
            if "user_id" not in account_columns:
                connection.execute("ALTER TABLE accounts ADD COLUMN user_id INTEGER")
            try:
                connection.execute(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS accounts_user_student_idx
                        ON accounts(user_id, student_id)
                        WHERE user_id IS NOT NULL
                    """
                )
            except sqlite3.OperationalError:
                pass

            # 用户表迁移：管理员标记 + 剩余使用次数
            user_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(users)").fetchall()
            }
            if "is_admin" not in user_columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0"
                )
            if "uses_left" not in user_columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN uses_left INTEGER NOT NULL DEFAULT 30"
                )
            if "terms_accepted_at" not in user_columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN terms_accepted_at TEXT NOT NULL DEFAULT ''"
                )
            if "bound_student_id" not in user_columns:
                connection.execute(
                    "ALTER TABLE users ADD COLUMN bound_student_id TEXT NOT NULL DEFAULT ''"
                )
            # 令牌表迁移：使用次数
            token_columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(registration_tokens)"
                ).fetchall()
            }
            if "uses" not in token_columns:
                connection.execute(
                    "ALTER TABLE registration_tokens ADD COLUMN uses INTEGER NOT NULL DEFAULT 30"
                )
            # 管理员版：若系统中还没有任何管理员，则将最早注册的用户提升为管理员。
            # 学生版绝不自举管理员——否则每个新安装的第一个用户都能给自己发令牌，
            # 课次经济体系当天自爆。
            admin_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM users WHERE is_admin = 1"
                ).fetchone()[0]
            )
            if admin_count == 0 and not IS_STUDENT:
                connection.execute(
                    "UPDATE users SET is_admin = 1 "
                    "WHERE id = (SELECT MIN(id) FROM users)"
                )
            connection.execute(
                """
                INSERT OR IGNORE INTO monitor(
                    singleton, status, deadline, round_id, started_at,
                    last_heartbeat, stop_reason, updated_at
                ) VALUES(1, 'idle', '', '', '', '', '', ?)
                """,
                (utc_now(),),
            )
            for key, value in DEFAULT_SETTINGS.items():
                connection.execute(
                    "INSERT OR IGNORE INTO settings(key, value_json, updated_at) VALUES(?, ?, ?)",
                    (key, json.dumps(value, ensure_ascii=False), utc_now()),
                )

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT value_json FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value_json"])
        except (TypeError, ValueError):
            return default

    def get_settings(self) -> Dict[str, Any]:
        result = dict(DEFAULT_SETTINGS)
        with self.connect() as connection:
            rows = connection.execute("SELECT key, value_json FROM settings").fetchall()
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value_json"])
            except (TypeError, ValueError):
                continue
        return result

    def set_settings(self, values: Dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as connection:
            for key, value in values.items():
                connection.execute(
                    """
                    INSERT INTO settings(key, value_json, updated_at) VALUES(?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at
                    """,
                    (key, json.dumps(value, ensure_ascii=False), now),
                )

    def migrate_config(self, config_path: Path) -> bool:
        if self.get_setting("legacy_config_migrated", False):
            return False
        if not config_path.exists():
            self.set_settings({"legacy_config_migrated": True})
            return False
        try:
            import yaml

            raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        except Exception:
            return False
        if not isinstance(raw, dict):
            return False

        poll = raw.get("poll") if isinstance(raw.get("poll"), dict) else {}
        values = {
            "account": str(raw.get("account") or ""),
            "base_url": str(raw.get("base_url") or DEFAULT_BASE_URL),
            "round_id": str(raw.get("round_id") or ""),
            "deadline": str(raw.get("deadline") or ""),
            "timezone": str(raw.get("timezone") or DEFAULT_TIMEZONE),
            "verify_tls": bool(raw.get("verify_tls", True)),
            "min_interval_seconds": float(poll.get("min_interval_seconds", 8)),
            "max_interval_seconds": float(poll.get("max_interval_seconds", 12)),
            "request_spacing_seconds": float(poll.get("request_spacing_seconds", 1.2)),
            "max_captcha_attempts": int(poll.get("max_captcha_attempts", 3)),
            "legacy_targets": raw.get("targets") if isinstance(raw.get("targets"), list) else [],
            "legacy_config_migrated": True,
        }
        self.set_settings(values)
        return True

    def migrate_to_multi_account(self) -> Optional[int]:
        """Copy the legacy single-account workspace once, without deleting it."""
        if self.get_setting("multi_account_migrated", False):
            return None
        settings = self.get_settings()
        student_id = str(settings.get("account") or "").strip()
        migrated_id: Optional[int] = None
        with self.connect() as connection:
            if student_id and not student_id.startswith("请填写"):
                now = utc_now()
                connection.execute(
                    """
                    INSERT OR IGNORE INTO accounts(
                        student_id, label, status, enabled, last_verified_at,
                        last_refresh, round_name, created_at, updated_at
                    ) VALUES(?, '账号 1', 'verified', 1, ?, ?, ?, ?, ?)
                    """,
                    (
                        student_id,
                        now,
                        str(settings.get("last_refresh") or ""),
                        str(settings.get("round_name") or ""),
                        now,
                        now,
                    ),
                )
                row = connection.execute(
                    "SELECT id FROM accounts WHERE student_id = ?", (student_id,)
                ).fetchone()
                if row is not None:
                    migrated_id = int(row["id"])
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO account_courses(
                            account_id, teaching_class_id, course_code, name,
                            teacher, schedule, remaining, conflict_message,
                            restriction_message, data_json, active, fetched_at
                        )
                        SELECT ?, teaching_class_id, course_code, name, teacher,
                               schedule, remaining, conflict_message,
                               restriction_message, data_json, active, fetched_at
                        FROM courses
                        """,
                        (migrated_id,),
                    )
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO account_targets(
                            account_id, teaching_class_id, priority, status,
                            message, source_course_code, source_schedule, updated_at
                        )
                        SELECT ?, t.teaching_class_id, t.priority, t.status,
                               t.message, c.course_code, c.schedule, t.updated_at
                        FROM targets t
                        JOIN courses c ON c.teaching_class_id = t.teaching_class_id
                        """,
                        (migrated_id,),
                    )
                    monitor = connection.execute(
                        "SELECT * FROM monitor WHERE singleton = 1"
                    ).fetchone()
                    monitor_status = str(monitor["status"] if monitor else "idle")
                    if monitor_status in {"running", "waiting_manual_login", "stopping"}:
                        monitor_status = "interrupted"
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO account_monitors(
                            account_id, status, deadline, round_id, started_at,
                            last_heartbeat, stop_reason, updated_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            migrated_id,
                            monitor_status,
                            str(monitor["deadline"] if monitor else ""),
                            str(monitor["round_id"] if monitor else settings.get("round_id") or ""),
                            str(monitor["started_at"] if monitor else ""),
                            str(monitor["last_heartbeat"] if monitor else ""),
                            str(monitor["stop_reason"] if monitor else ""),
                            now,
                        ),
                    )
        self.set_settings({"multi_account_migrated": True})
        return migrated_id

    def save_courses(self, courses: Iterable[Course]) -> int:
        items = list(courses)
        now = utc_now()
        with self.connect() as connection:
            connection.execute("UPDATE courses SET active = 0")
            for course in items:
                self._upsert_course(connection, course, now)
        return len(items)

    @staticmethod
    def _upsert_course(connection: sqlite3.Connection, course: Course, now: str) -> None:
        connection.execute(
            """
            INSERT INTO courses(
                teaching_class_id, course_code, name, teacher, schedule,
                remaining, conflict_message, restriction_message,
                data_json, active, fetched_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(teaching_class_id) DO UPDATE SET
                course_code = excluded.course_code,
                name = excluded.name,
                teacher = excluded.teacher,
                schedule = excluded.schedule,
                remaining = excluded.remaining,
                conflict_message = excluded.conflict_message,
                restriction_message = excluded.restriction_message,
                data_json = excluded.data_json,
                active = 1,
                fetched_at = excluded.fetched_at
            """,
            (
                course.teaching_class_id,
                course.course_code,
                course.name,
                course.teacher,
                course.schedule,
                course.remaining,
                course.conflict_message,
                course.restriction_message,
                json.dumps(course.raw, ensure_ascii=False),
                now,
            ),
        )

    def upsert_course(self, course: Course) -> None:
        with self.connect() as connection:
            self._upsert_course(connection, course, utc_now())

    @staticmethod
    def _row_to_course(row: sqlite3.Row) -> Course:
        try:
            raw = json.loads(row["data_json"])
        except (TypeError, ValueError):
            raw = {}
        return Course.from_api(raw)

    def list_courses(self, active_only: bool = True) -> List[Course]:
        query = "SELECT * FROM courses"
        parameters: Sequence[Any] = ()
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY course_code, teacher, schedule"
        with self.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._row_to_course(row) for row in rows]

    def get_course(self, teaching_class_id: str) -> Optional[Course]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM courses WHERE teaching_class_id = ?",
                (teaching_class_id,),
            ).fetchone()
        return self._row_to_course(row) if row is not None else None

    def replace_targets(self, teaching_class_ids: List[str]) -> None:
        now = utc_now()
        with self.connect() as connection:
            if teaching_class_ids:
                placeholders = ",".join("?" for _ in teaching_class_ids)
                found = connection.execute(
                    "SELECT teaching_class_id FROM courses WHERE active = 1 AND teaching_class_id IN ({})".format(
                        placeholders
                    ),
                    teaching_class_ids,
                ).fetchall()
                if len(found) != len(set(teaching_class_ids)):
                    raise ValueError("目标课程包含不存在或已失效的教学班")
            connection.execute("DELETE FROM targets")
            for priority, teaching_class_id in enumerate(teaching_class_ids, start=1):
                connection.execute(
                    """
                    INSERT INTO targets(
                        teaching_class_id, priority, status, message, updated_at
                    ) VALUES(?, ?, 'pending', '', ?)
                    """,
                    (teaching_class_id, priority, now),
                )

    def list_targets(self) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT t.teaching_class_id, t.priority, t.status, t.message,
                       t.updated_at, c.data_json, c.active
                FROM targets t
                JOIN courses c ON c.teaching_class_id = t.teaching_class_id
                ORDER BY t.priority
                """
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            course = self._row_to_course(row)
            result.append(
                {
                    "course": course,
                    "priority": int(row["priority"]),
                    "status": row["status"],
                    "message": row["message"],
                    "updated_at": row["updated_at"],
                    "active": bool(row["active"]),
                }
            )
        return result

    def update_target_status(self, teaching_class_id: str, status: str, message: str) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE targets SET status = ?, message = ?, updated_at = ?
                WHERE teaching_class_id = ?
                """,
                (status, message, utc_now(), teaching_class_id),
            )

    def reset_pending_targets(self) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE targets SET status = 'pending', message = '', updated_at = ?
                WHERE status NOT IN ('done', 'done_unverified')
                """,
                (utc_now(),),
            )

    def get_monitor(self) -> Dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM monitor WHERE singleton = 1").fetchone()
        return dict(row) if row is not None else {"status": "idle"}

    def set_monitor(self, **values: Any) -> None:
        allowed = {
            "status",
            "deadline",
            "round_id",
            "started_at",
            "last_heartbeat",
            "stop_reason",
        }
        filtered = {key: value for key, value in values.items() if key in allowed}
        filtered["updated_at"] = utc_now()
        assignments = ", ".join("{} = ?".format(key) for key in filtered)
        with self.connect() as connection:
            connection.execute(
                "UPDATE monitor SET {} WHERE singleton = 1".format(assignments),
                tuple(filtered.values()),
            )

    def add_event(
        self,
        level: str,
        event_type: str,
        message: str,
        data: Optional[Dict[str, Any]] = None,
        account_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        created_at = utc_now()
        payload = json.dumps(data or {}, ensure_ascii=False)
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO events(
                    created_at, level, event_type, message, data_json, account_id
                ) VALUES(?, ?, ?, ?, ?, ?)
                """,
                (created_at, level, event_type, message, payload, account_id),
            )
            event_id = int(cursor.lastrowid)
            connection.execute(
                """
                DELETE FROM events WHERE id NOT IN (
                    SELECT id FROM events ORDER BY id DESC LIMIT 1000
                )
                """
            )
        return {
            "id": event_id,
            "created_at": created_at,
            "level": level,
            "event_type": event_type,
            "message": message,
            "data": data or {},
            "account_id": account_id,
        }

    def list_events(self, limit: int = 200) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM events ORDER BY id DESC LIMIT ?", (safe_limit,)
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in reversed(rows):
            try:
                data = json.loads(row["data_json"])
            except (TypeError, ValueError):
                data = {}
            result.append(
                {
                    "id": int(row["id"]),
                    "created_at": row["created_at"],
                    "level": row["level"],
                    "event_type": row["event_type"],
                    "message": row["message"],
                    "data": data,
                    "account_id": row["account_id"],
                }
            )
        return result

    # Multi-account dashboard -------------------------------------------------

    def create_account(
        self,
        student_id: str,
        label: str,
        status: str = "pending",
        enabled: bool = True,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        now = utc_now()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO accounts(
                    student_id, label, status, enabled, user_id, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                """,
                (student_id, label, status, int(enabled), user_id, now, now),
            )
            account_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO account_monitors(
                    account_id, status, deadline, round_id, started_at,
                    last_heartbeat, stop_reason, updated_at
                ) VALUES(?, 'idle', '', '', '', '', '', ?)
                """,
                (account_id, now),
            )
        account = self.get_account(account_id)
        if account is None:
            raise RuntimeError("账号创建失败")
        return account

    def list_accounts(self) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT a.*,
                       COALESCE(m.status, 'idle') AS monitor_status,
                       COALESCE(m.deadline, '') AS monitor_deadline,
                       COALESCE(m.round_id, '') AS monitor_round_id,
                       COALESCE(m.started_at, '') AS monitor_started_at,
                       COALESCE(m.last_heartbeat, '') AS monitor_last_heartbeat,
                       COALESCE(m.stop_reason, '') AS monitor_stop_reason,
                       (SELECT COUNT(*) FROM account_courses c
                        WHERE c.account_id = a.id AND c.active = 1) AS course_count,
                       (SELECT COUNT(*) FROM account_targets t
                        WHERE t.account_id = a.id) AS target_count,
                       (SELECT COUNT(*) FROM account_targets t
                        WHERE t.account_id = a.id
                          AND t.status IN ('done', 'done_unverified')) AS completed_count,
                       (SELECT COUNT(*) FROM account_targets t
                        WHERE t.account_id = a.id
                          AND t.status IN ('waiting_manual', 'needs_remap', 'remap_ready')) AS attention_count
                FROM accounts a
                LEFT JOIN account_monitors m ON m.account_id = a.id
                ORDER BY a.id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_account(self, account_id: int) -> Optional[Dict[str, Any]]:
        return next(
            (item for item in self.list_accounts() if int(item["id"]) == int(account_id)),
            None,
        )

    def get_account_by_student_id(self, student_id: str) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id FROM accounts WHERE student_id = ?", (student_id,)
            ).fetchone()
        return self.get_account(int(row["id"])) if row is not None else None

    def update_account(self, account_id: int, **values: Any) -> Dict[str, Any]:
        allowed = {
            "label",
            "status",
            "enabled",
            "last_verified_at",
            "last_refresh",
            "round_name",
        }
        filtered = {key: value for key, value in values.items() if key in allowed}
        if not filtered:
            account = self.get_account(account_id)
            if account is None:
                raise ValueError("账号不存在")
            return account
        filtered["updated_at"] = utc_now()
        assignments = ", ".join("{} = ?".format(key) for key in filtered)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE accounts SET {} WHERE id = ?".format(assignments),
                (*filtered.values(), account_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("账号不存在")
        account = self.get_account(account_id)
        if account is None:
            raise ValueError("账号不存在")
        return account

    def delete_account(self, account_id: int) -> None:
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            if cursor.rowcount != 1:
                raise ValueError("账号不存在")

    def save_account_courses(self, account_id: int, courses: Iterable[Course]) -> int:
        items = list(courses)
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                "UPDATE account_courses SET active = 0 WHERE account_id = ?",
                (account_id,),
            )
            for course in items:
                connection.execute(
                    """
                    INSERT INTO account_courses(
                        account_id, teaching_class_id, course_code, name,
                        teacher, schedule, remaining, conflict_message,
                        restriction_message, data_json, active, fetched_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(account_id, teaching_class_id) DO UPDATE SET
                        course_code = excluded.course_code,
                        name = excluded.name,
                        teacher = excluded.teacher,
                        schedule = excluded.schedule,
                        remaining = excluded.remaining,
                        conflict_message = excluded.conflict_message,
                        restriction_message = excluded.restriction_message,
                        data_json = excluded.data_json,
                        active = 1,
                        fetched_at = excluded.fetched_at
                    """,
                    (
                        account_id,
                        course.teaching_class_id,
                        course.course_code,
                        course.name,
                        course.teacher,
                        course.schedule,
                        course.remaining,
                        course.conflict_message,
                        course.restriction_message,
                        json.dumps(course.raw, ensure_ascii=False),
                        now,
                    ),
                )
            connection.execute(
                """
                UPDATE account_targets
                SET status = 'remap_ready',
                    message = '已在新网址找到精确匹配，等待人工确认',
                    updated_at = ?
                WHERE account_id = ? AND status = 'needs_remap'
                  AND EXISTS (
                      SELECT 1 FROM account_courses c
                      WHERE c.account_id = account_targets.account_id
                        AND c.active = 1
                        AND c.teaching_class_id = account_targets.teaching_class_id
                        AND c.course_code = account_targets.source_course_code
                        AND c.schedule = account_targets.source_schedule
                  )
                """,
                (now, account_id),
            )
        self.update_account(account_id, last_refresh=now)
        return len(items)

    def upsert_account_course(self, account_id: int, course: Course) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO account_courses(
                    account_id, teaching_class_id, course_code, name,
                    teacher, schedule, remaining, conflict_message,
                    restriction_message, data_json, active, fetched_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(account_id, teaching_class_id) DO UPDATE SET
                    course_code = excluded.course_code,
                    name = excluded.name,
                    teacher = excluded.teacher,
                    schedule = excluded.schedule,
                    remaining = excluded.remaining,
                    conflict_message = excluded.conflict_message,
                    restriction_message = excluded.restriction_message,
                    data_json = excluded.data_json,
                    active = 1,
                    fetched_at = excluded.fetched_at
                """,
                (
                    account_id,
                    course.teaching_class_id,
                    course.course_code,
                    course.name,
                    course.teacher,
                    course.schedule,
                    course.remaining,
                    course.conflict_message,
                    course.restriction_message,
                    json.dumps(course.raw, ensure_ascii=False),
                    now,
                ),
            )

    def list_account_courses(self, account_id: int, active_only: bool = True) -> List[Course]:
        query = "SELECT * FROM account_courses WHERE account_id = ?"
        parameters: List[Any] = [account_id]
        if active_only:
            query += " AND active = 1"
        query += " ORDER BY course_code, teacher, schedule"
        with self.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [self._row_to_course(row) for row in rows]

    def get_account_course(self, account_id: int, teaching_class_id: str) -> Optional[Course]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM account_courses
                WHERE account_id = ? AND teaching_class_id = ?
                """,
                (account_id, teaching_class_id),
            ).fetchone()
        return self._row_to_course(row) if row is not None else None

    def replace_account_targets(self, account_id: int, teaching_class_ids: List[str]) -> None:
        now = utc_now()
        with self.connect() as connection:
            if teaching_class_ids:
                placeholders = ",".join("?" for _ in teaching_class_ids)
                rows = connection.execute(
                    """
                    SELECT teaching_class_id, course_code, schedule
                    FROM account_courses
                    WHERE account_id = ? AND active = 1
                      AND teaching_class_id IN ({})
                    """.format(placeholders),
                    (account_id, *teaching_class_ids),
                ).fetchall()
                found = {row["teaching_class_id"]: row for row in rows}
                if len(found) != len(set(teaching_class_ids)):
                    raise ValueError("目标课程包含不存在或已失效的教学班")
            else:
                found = {}
            connection.execute(
                "DELETE FROM account_targets WHERE account_id = ?", (account_id,)
            )
            for priority, teaching_class_id in enumerate(teaching_class_ids, start=1):
                row = found[teaching_class_id]
                connection.execute(
                    """
                    INSERT INTO account_targets(
                        account_id, teaching_class_id, priority, status, message,
                        source_course_code, source_schedule, updated_at
                    ) VALUES(?, ?, ?, 'pending', '', ?, ?, ?)
                    """,
                    (
                        account_id,
                        teaching_class_id,
                        priority,
                        row["course_code"],
                        row["schedule"],
                        now,
                    ),
                )

    def list_account_targets(self, account_id: int) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT t.*, c.data_json, COALESCE(c.active, 0) AS active
                FROM account_targets t
                LEFT JOIN account_courses c
                  ON c.account_id = t.account_id
                 AND c.teaching_class_id = t.teaching_class_id
                WHERE t.account_id = ?
                ORDER BY t.priority
                """,
                (account_id,),
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            if row["data_json"]:
                course = self._row_to_course(row)
            else:
                course = Course.from_api(
                    {
                        "jx0404id": row["teaching_class_id"],
                        "kch": row["source_course_code"],
                        "kcmc": "旧目标课程",
                        "sksj": row["source_schedule"],
                    }
                )
            result.append(
                {
                    "course": course,
                    "priority": int(row["priority"]),
                    "status": row["status"],
                    "message": row["message"],
                    "updated_at": row["updated_at"],
                    "active": bool(row["active"]),
                }
            )
        return result

    def update_account_target_status(
        self,
        account_id: int,
        teaching_class_id: str,
        status: str,
        message: str,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE account_targets
                SET status = ?, message = ?, updated_at = ?
                WHERE account_id = ? AND teaching_class_id = ?
                """,
                (status, message, utc_now(), account_id, teaching_class_id),
            )

    def reset_account_targets(self, account_id: int) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE account_targets
                SET status = 'pending', message = '', updated_at = ?
                WHERE account_id = ?
                  AND status NOT IN (
                      'done', 'done_unverified', 'verifying',
                      'needs_remap', 'remap_ready'
                  )
                """,
                (utc_now(), account_id),
            )

    def mark_all_targets_needs_remap(self) -> None:
        with self.connect() as connection:
            now = utc_now()
            connection.execute("UPDATE account_courses SET active = 0")
            connection.execute(
                """
                UPDATE account_targets
                SET status = 'needs_remap',
                    message = '共享网址已变更，请刷新课程并确认精确匹配',
                    updated_at = ?
                """,
                (now,),
            )
            connection.execute(
                "UPDATE accounts SET last_refresh = '', round_name = '', updated_at = ?",
                (now,),
            )

    def confirm_account_remaps(self, account_id: int) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE account_targets
                SET status = 'pending', message = '', updated_at = ?
                WHERE account_id = ? AND status = 'remap_ready'
                """,
                (utc_now(), account_id),
            )
        return int(cursor.rowcount)

    def get_account_monitor(self, account_id: int) -> Dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM account_monitors WHERE account_id = ?", (account_id,)
            ).fetchone()
        return dict(row) if row is not None else {"account_id": account_id, "status": "idle"}

    def set_account_monitor(self, account_id: int, **values: Any) -> None:
        allowed = {
            "status",
            "deadline",
            "round_id",
            "started_at",
            "last_heartbeat",
            "stop_reason",
        }
        filtered = {key: value for key, value in values.items() if key in allowed}
        filtered["updated_at"] = utc_now()
        assignments = ", ".join("{} = ?".format(key) for key in filtered)
        with self.connect() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO account_monitors(
                    account_id, status, deadline, round_id, started_at,
                    last_heartbeat, stop_reason, updated_at
                ) VALUES(?, 'idle', '', '', '', '', '', ?)
                """,
                (account_id, utc_now()),
            )
            connection.execute(
                "UPDATE account_monitors SET {} WHERE account_id = ?".format(assignments),
                (*filtered.values(), account_id),
            )

    def interrupt_active_account_monitors(self) -> List[int]:
        active = ("running", "waiting_manual_login", "stopping", "backing_off")
        placeholders = ",".join("?" for _ in active)
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT account_id FROM account_monitors WHERE status IN ({})".format(placeholders),
                active,
            ).fetchall()
            account_ids = [int(row["account_id"]) for row in rows]
            if account_ids:
                connection.execute(
                    """
                    UPDATE account_monitors
                    SET status = 'interrupted',
                        stop_reason = '程序上次运行意外中断，需要人工恢复',
                        updated_at = ?
                    WHERE status IN ({})
                    """.format(placeholders),
                    (utc_now(), *active),
                )
        return account_ids

    # User auth ---------------------------------------------------------------

    _USER_COLUMNS = (
        "id, username, email, nickname, is_admin, uses_left, "
        "terms_accepted_at, bound_student_id, created_at, updated_at"
    )

    def create_user(
        self,
        username: str,
        password: str,
        email: str = "",
        nickname: str = "",
        is_admin: int = 0,
        uses_left: int = 30,
        terms_accepted: bool = False,
        bound_student_id: str = "",
    ) -> Dict[str, Any]:
        """创建新用户，返回用户信息（不含密码哈希）。"""
        now = utc_now()
        clean_username = str(username or "").strip()
        clean_email = str(email or "").strip()
        clean_nickname = str(nickname or "").strip()
        if len(clean_username) < 3:
            raise ValueError("用户名至少需要 3 个字符")
        if len(password) < 6:
            raise ValueError("密码至少需要 6 个字符")
        password_hash = _hash_password(password)
        with self.connect() as connection:
            # 检查用户名是否已存在
            exists = connection.execute(
                "SELECT id FROM users WHERE username = ?", (clean_username,)
            ).fetchone()
            if exists:
                raise ValueError("用户名已被占用")
            cursor = connection.execute(
                """
                INSERT INTO users(
                    username, email, password_hash, nickname,
                    is_admin, uses_left, terms_accepted_at, bound_student_id,
                    created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_username,
                    clean_email,
                    password_hash,
                    clean_nickname,
                    1 if (is_admin and not IS_STUDENT) else 0,
                    int(uses_left),
                    now if terms_accepted else "",
                    str(bound_student_id or "").strip(),
                    now,
                    now,
                ),
            )
            user_id = int(cursor.lastrowid)
        user = self.get_user(user_id)
        if user is None:
            raise RuntimeError("用户创建失败")
        return user

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT {} FROM users WHERE id = ?".format(self._USER_COLUMNS),
                (user_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT {} FROM users WHERE username = ?".format(self._USER_COLUMNS),
                (str(username or "").strip(),),
            ).fetchone()
        return dict(row) if row is not None else None

    def verify_user_password(self, username: str, password: str) -> Optional[Dict[str, Any]]:
        """验证用户名+密码，成功返回用户信息，失败返回 None。"""
        clean_username = str(username or "").strip()
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id, username, email, nickname, is_admin, uses_left, "
                "terms_accepted_at, bound_student_id, "
                "password_hash, created_at, updated_at FROM users WHERE username = ?",
                (clean_username,),
            ).fetchone()
        if row is None:
            return None
        stored_hash = str(row["password_hash"] or "")
        if not _verify_password(password, stored_hash):
            return None
        return {
            "id": int(row["id"]),
            "username": row["username"],
            "email": row["email"],
            "nickname": row["nickname"],
            "is_admin": int(row["is_admin"] or 0),
            "uses_left": int(row["uses_left"] if row["uses_left"] is not None else 0),
            "terms_accepted_at": row["terms_accepted_at"],
            "bound_student_id": row["bound_student_id"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_users(self) -> List[Dict[str, Any]]:
        """列出所有用户（含账号数量统计）。"""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT u.id, u.username, u.email, u.nickname, u.is_admin, u.uses_left,
                       u.terms_accepted_at, u.bound_student_id,
                       u.created_at, u.updated_at,
                       (SELECT COUNT(*) FROM accounts a WHERE a.user_id = u.id) AS account_count
                FROM users u ORDER BY u.id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def set_user_admin(self, user_id: int, is_admin: bool) -> Dict[str, Any]:
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET is_admin = ?, updated_at = ? WHERE id = ?",
                (1 if is_admin else 0, utc_now(), int(user_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError("用户不存在")
        user = self.get_user(user_id)
        if user is None:
            raise ValueError("用户不存在")
        return user

    def set_user_uses_left(self, user_id: int, uses_left: int) -> Dict[str, Any]:
        """设置用户剩余使用次数（-1 表示不限次数）。"""
        value = int(uses_left)
        if value < -1:
            value = 0
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET uses_left = ?, updated_at = ? WHERE id = ?",
                (value, utc_now(), int(user_id)),
            )
            if cursor.rowcount != 1:
                raise ValueError("用户不存在")
        user = self.get_user(user_id)
        if user is None:
            raise ValueError("用户不存在")
        return user

    def consume_user_use(self, user_id: int) -> Dict[str, Any]:
        """消耗一次使用次数并返回最新用户信息（不限次数时不扣减）。"""
        user = self.get_user(user_id)
        if user is None:
            raise ValueError("用户不存在")
        left = int(user.get("uses_left") or 0)
        if left > 0:
            with self.connect() as connection:
                connection.execute(
                    "UPDATE users SET uses_left = ?, updated_at = ? WHERE id = ?",
                    (left - 1, utc_now(), int(user_id)),
                )
            user = self.get_user(user_id) or user
        return user

    # Course credits（学生版课次经济） ----------------------------------------

    def get_credit_balance(self, user_id: int) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT balance FROM course_credits WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
        return int(row["balance"]) if row is not None else 0

    def is_course_token_activated(self, ref: str) -> bool:
        """检查课程令牌（按 nonce 引用）是否已在本机激活过，与激活者无关。"""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM credit_ledger WHERE kind = 'grant' AND ref = ? LIMIT 1",
                (str(ref),),
            ).fetchone()
        return row is not None

    def grant_course_credits(
        self, user_id: int, amount: int, ref: str, note: str = ""
    ) -> int:
        """发放课次（按 ref 幂等，重复激活同一令牌不重复入账）。返回最新余额。"""
        now = utc_now()
        safe_amount = max(0, int(amount))
        with self.connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO credit_ledger(user_id, delta, kind, ref, note, created_at)
                    VALUES(?, ?, 'grant', ?, ?, ?)
                    """,
                    (int(user_id), safe_amount, str(ref), str(note or ""), now),
                )
            except sqlite3.IntegrityError:
                pass  # 同一令牌重复激活：幂等跳过，直接返回余额
            else:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO course_credits(user_id, balance, updated_at)
                    VALUES(?, 0, ?)
                    """,
                    (int(user_id), now),
                )
                connection.execute(
                    """
                    UPDATE course_credits SET balance = balance + ?, updated_at = ?
                    WHERE user_id = ?
                    """,
                    (safe_amount, now, int(user_id)),
                )
        return self.get_credit_balance(user_id)

    def consume_course_credit(self, user_id: int, ref: str, note: str = "") -> bool:
        """消耗一次课次（按 ref 幂等）。真正执行扣减返回 True，重复调用返回 False。"""
        now = utc_now()
        with self.connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO credit_ledger(user_id, delta, kind, ref, note, created_at)
                    VALUES(?, -1, 'consume', ?, ?, ?)
                    """,
                    (int(user_id), str(ref), str(note or ""), now),
                )
            except sqlite3.IntegrityError:
                return False
            connection.execute(
                """
                INSERT OR IGNORE INTO course_credits(user_id, balance, updated_at)
                VALUES(?, 0, ?)
                """,
                (int(user_id), now),
            )
            connection.execute(
                """
                UPDATE course_credits SET balance = MAX(balance - 1, 0), updated_at = ?
                WHERE user_id = ?
                """,
                (now, int(user_id)),
            )
        return True

    def list_credit_ledger(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 200))
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, delta, kind, ref, note, created_at
                FROM credit_ledger WHERE user_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (int(user_id), safe_limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def update_user(
        self,
        user_id: int,
        *,
        email: Optional[str] = None,
        nickname: Optional[str] = None,
        password: Optional[str] = None,
    ) -> Dict[str, Any]:
        updates: Dict[str, Any] = {}
        if email is not None:
            updates["email"] = str(email or "").strip()
        if nickname is not None:
            updates["nickname"] = str(nickname or "").strip()
        if password is not None:
            if len(password) < 6:
                raise ValueError("密码至少需要 6 个字符")
            updates["password_hash"] = _hash_password(password)
        if not updates:
            user = self.get_user(user_id)
            if user is None:
                raise ValueError("用户不存在")
            return user
        updates["updated_at"] = utc_now()
        assignments = ", ".join("{} = ?".format(key) for key in updates)
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET {} WHERE id = ?".format(assignments),
                (*updates.values(), user_id),
            )
            if cursor.rowcount != 1:
                raise ValueError("用户不存在")
        user = self.get_user(user_id)
        if user is None:
            raise ValueError("用户不存在")
        return user

    # Registration tokens ----------------------------------------------------

    @staticmethod
    def _generate_token_string() -> str:
        """生成一个形如 SYU-XXXXX-XXXXX-XXXXX 的随机注册令牌。"""
        import secrets as _secrets
        import string as _string
        alphabet = _string.ascii_uppercase + _string.digits
        parts = []
        for _ in range(3):
            parts.append("".join(_secrets.choice(alphabet) for _ in range(5)))
        return "SYU-" + "-".join(parts)

    def create_registration_token(
        self,
        note: str = "",
        expires_at: str = "",
        uses: int = 30,
    ) -> Dict[str, Any]:
        """生成一条注册令牌（附带授予的使用次数）并返回。"""
        now = utc_now()
        token = self._generate_token_string()
        clean_note = str(note or "").strip()
        clean_expires = str(expires_at or "").strip()
        safe_uses = max(1, int(uses))
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO registration_tokens(token, note, uses, created_at, expires_at)
                VALUES(?, ?, ?, ?, ?)
                """,
                (token, clean_note, safe_uses, now, clean_expires),
            )
            token_id = int(cursor.lastrowid)
        return self.get_registration_token(token_id)

    def get_registration_token(self, token_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """SELECT t.id, t.token, t.note, t.uses, t.created_at, t.expires_at,
                          t.used_by, t.used_at, u.username AS used_by_username
                   FROM registration_tokens t
                   LEFT JOIN users u ON u.id = t.used_by
                   WHERE t.id = ?""",
                (token_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def list_registration_tokens(self) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT t.id, t.token, t.note, t.uses, t.created_at, t.expires_at,
                          t.used_by, t.used_at, u.username AS used_by_username
                   FROM registration_tokens t
                   LEFT JOIN users u ON u.id = t.used_by
                   ORDER BY t.id DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_registration_token(self, token_id: int) -> bool:
        """删除一条注册令牌。"""
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM registration_tokens WHERE id = ?", (int(token_id),)
            )
            return cursor.rowcount > 0

    def validate_registration_token(self, token: str) -> Optional[Dict[str, Any]]:
        """检查令牌是否有效（未被使用且未过期），返回令牌行或 None。"""
        clean_token = str(token or "").strip()
        if not clean_token:
            return None
        with self.connect() as connection:
            row = connection.execute(
                """SELECT id, token, note, uses, created_at, expires_at, used_by, used_at
                   FROM registration_tokens WHERE token = ?""",
                (clean_token,),
            ).fetchone()
        if row is None:
            return None
        if row["used_by"] is not None:
            return None
        expires = str(row["expires_at"] or "").strip()
        if expires:
            try:
                from datetime import datetime as _dt
                parsed = _dt.fromisoformat(expires)
                if parsed < _dt.now().astimezone():
                    return None
            except (ValueError, TypeError):
                pass
        return dict(row)

    def consume_registration_token(self, token: str, user_id: int) -> bool:
        """将令牌标记为已使用。成功返回 True，令牌不存在/已用返回 False。"""
        clean_token = str(token or "").strip()
        if not clean_token:
            return False
        now = utc_now()
        with self.connect() as connection:
            cursor = connection.execute(
                """UPDATE registration_tokens
                   SET used_by = ?, used_at = ?
                   WHERE token = ? AND used_by IS NULL""",
                (int(user_id), now, clean_token),
            )
            return cursor.rowcount > 0
