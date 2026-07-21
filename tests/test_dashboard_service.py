from pathlib import Path

from syu_electives.dashboard_service import DashboardService
from syu_electives.database import DashboardDatabase
from syu_electives.models import Course, SelectionResult


def make_service_with_target(tmp_path: Path, monkeypatch):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    service = DashboardService(database=database, config_path=tmp_path / "missing.yaml")
    monkeypatch.setattr("syu_electives.dashboard_service.notify", lambda *_args, **_kwargs: None)
    account = database.create_account("20260001", "测试账号", status="verified")
    course = Course.from_api(
        {
            "jx0404id": "CLASS-1",
            "kch": "31007005",
            "kcmc": "中华优秀传统文化（思政类）",
            "skls": "测试教师",
            "sksj": "星期一 1-2节",
            "syrs": 10,
        }
    )
    database.save_account_courses(account["id"], [course])
    database.replace_account_targets(account["id"], [course.teaching_class_id])
    return service, int(account["id"]), course


def test_success_with_confirmed_absence_enters_delayed_verification(tmp_path, monkeypatch):
    service, account_id, course = make_service_with_target(tmp_path, monkeypatch)

    class Client:
        def verify_selected(self, _course):
            return False

    runtime = service._runtime(account_id)
    status = service._handle_selection_result(
        account_id,
        Client(),
        course,
        SelectionResult(True, "选课成功", {"success": True}),
        runtime,
    )
    assert status == "verifying"
    target = service.db.list_account_targets(account_id)[0]
    assert target["status"] == "verifying"


def test_kaptcha_error_requests_a_new_captcha_instead_of_pausing(tmp_path, monkeypatch):
    service, account_id, course = make_service_with_target(tmp_path, monkeypatch)

    class Client:
        pass

    runtime = service._runtime(account_id)
    status = service._handle_selection_result(
        account_id,
        Client(),
        course,
        SelectionResult(False, "kaptcha.incorrect", {"success": False}),
        runtime,
    )
    assert status == "captcha_error"
    assert service.db.list_account_targets(account_id)[0]["status"] == "pending"
