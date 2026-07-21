from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .config import DEFAULT_BASE_URL, DEFAULT_TIMEZONE
from .models import Course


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
                    student_id TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_verified_at TEXT NOT NULL DEFAULT '',
                    last_refresh TEXT NOT NULL DEFAULT '',
                    round_name TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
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
                """
            )
            event_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(events)").fetchall()
            }
            if "account_id" not in event_columns:
                connection.execute("ALTER TABLE events ADD COLUMN account_id INTEGER")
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
    ) -> Dict[str, Any]:
        now = utc_now()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO accounts(
                    student_id, label, status, enabled, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?)
                """,
                (student_id, label, status, int(enabled), now, now),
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
