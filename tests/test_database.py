from pathlib import Path

from syu_electives.database import DashboardDatabase
from syu_electives.models import Course


def make_course(class_id="CLASS-1", remaining=0, conflict=""):
    return Course.from_api(
        {
            "jx0404id": class_id,
            "kch": "K-001",
            "kcmc": "测试公选课",
            "skls": "测试教师",
            "sksj": "1-16周 星期一 1-2节",
            "xxrs": 100,
            "xkrs": 100 - remaining,
            "syrs": remaining,
            "ctsm": conflict,
            "kkapList": [{"xq": "1", "skjcmc": "1-2", "skzcList": ["1", "2"]}],
        }
    )


def test_database_persists_courses_targets_and_events(tmp_path: Path):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    course = make_course(remaining=3)
    assert database.save_courses([course]) == 1
    database.replace_targets([course.teaching_class_id])
    database.update_target_status(course.teaching_class_id, "waiting_manual", "需要验证码")
    event = database.add_event("warning", "captcha", "等待人工验证")

    reloaded = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    assert reloaded.list_courses()[0].remaining == 3
    assert reloaded.list_targets()[0]["status"] == "waiting_manual"
    assert reloaded.list_events()[-1]["id"] == event["id"]


def test_refresh_marks_missing_courses_inactive_without_deleting_target(tmp_path: Path):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    first = make_course("CLASS-1")
    second = make_course("CLASS-2")
    database.save_courses([first, second])
    database.replace_targets([first.teaching_class_id])
    database.save_courses([second])

    assert [course.teaching_class_id for course in database.list_courses()] == ["CLASS-2"]
    assert database.list_targets()[0]["active"] is False


def test_migrates_non_secret_yaml_settings_once(tmp_path: Path):
    config = tmp_path / "config.yaml"
    config.write_text(
        """
account: "20260001"
deadline: "2099-01-01 12:00"
poll:
  min_interval_seconds: 9
targets: []
""",
        encoding="utf-8",
    )
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    assert database.migrate_config(config)
    assert database.get_setting("account") == "20260001"
    assert database.get_setting("min_interval_seconds") == 9.0
    assert not database.migrate_config(config)


def test_multi_account_workspaces_are_isolated(tmp_path: Path):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    first = database.create_account("20260001", "账号 A", status="verified")
    second = database.create_account("20260002", "账号 B", status="verified")
    first_course = make_course("A-CLASS", remaining=2)
    second_course = make_course("B-CLASS", remaining=4)

    database.save_account_courses(first["id"], [first_course])
    database.save_account_courses(second["id"], [second_course])
    database.replace_account_targets(first["id"], [first_course.teaching_class_id])

    assert database.list_account_courses(first["id"])[0].teaching_class_id == "A-CLASS"
    assert database.list_account_courses(second["id"])[0].teaching_class_id == "B-CLASS"
    assert len(database.list_account_targets(first["id"])) == 1
    assert database.list_account_targets(second["id"]) == []


def test_url_change_marks_targets_for_explicit_remap(tmp_path: Path):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    account = database.create_account("20260001", "账号 A", status="verified")
    course = make_course("CLASS-1", remaining=1)
    database.save_account_courses(account["id"], [course])
    database.replace_account_targets(account["id"], [course.teaching_class_id])

    database.mark_all_targets_needs_remap()
    assert database.list_account_courses(account["id"]) == []
    assert database.list_account_targets(account["id"])[0]["status"] == "needs_remap"

    database.save_account_courses(account["id"], [course])
    assert database.list_account_targets(account["id"])[0]["status"] == "remap_ready"
    assert database.confirm_account_remaps(account["id"]) == 1
    assert database.list_account_targets(account["id"])[0]["status"] == "pending"
