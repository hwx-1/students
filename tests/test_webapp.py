from pathlib import Path

from fastapi.testclient import TestClient

from syu_electives.dashboard_service import DashboardService
from syu_electives.database import DashboardDatabase
from syu_electives.webapp import create_app


class MemoryCredentials:
    def __init__(self):
        self.values = {}

    def get(self, account):
        return self.values.get(account)

    def set(self, account, password):
        self.values[account] = password

    def delete(self, account):
        self.values.pop(account, None)
        return True


def make_client(tmp_path: Path):
    database = DashboardDatabase(tmp_path / "dashboard.sqlite3")
    service = DashboardService(database=database, config_path=tmp_path / "missing.yaml")
    service.credentials = MemoryCredentials()
    return TestClient(create_app(service)), service


def test_state_and_local_mutation_guard(tmp_path: Path):
    client, _service = make_client(tmp_path)
    assert client.get("/api/health").json()["ok"] is True
    state = client.get("/api/state").json()["data"]
    assert state["accounts"] == []
    assert state["workspace"] is None

    rejected = client.put(
        "/api/settings",
        json={
            "base_url": "https://sdjwxt.syu.edu.cn",
            "deadline": "2099-01-01 12:00",
        },
    )
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "local_client_required"


def test_adds_account_and_never_echoes_password(tmp_path: Path):
    client, service = make_client(tmp_path)
    headers = {"X-SYU-Client": "dashboard"}
    service.verify_account = lambda account_id: service.get_state(account_id)

    response = client.post(
        "/api/accounts",
        json={
            "student_id": "20260001",
            "label": "测试账号",
            "password": "secret-value",
        },
        headers=headers,
    )
    assert response.status_code == 200
    state = response.json()["data"]
    assert state["accounts"][0]["label"] == "测试账号"
    assert state["accounts"][0]["has_password"] is True
    assert "secret-value" not in response.text
    assert service.credentials.get("20260001") == "secret-value"


def test_updates_global_settings_without_changing_url(tmp_path: Path):
    client, _service = make_client(tmp_path)
    headers = {"X-SYU-Client": "dashboard"}
    payload = {
        "base_url": "https://sdjwxt.syu.edu.cn",
        "deadline": "2099-01-01 12:00",
        "round_id": "",
        "min_interval_seconds": 9,
        "max_interval_seconds": 13,
        "request_spacing_seconds": 1.5,
        "max_captcha_attempts": 3,
    }
    response = client.put("/api/settings", json=payload, headers=headers)
    assert response.status_code == 200
    settings = response.json()["data"]["settings"]
    assert settings["deadline"] == "2099-01-01 12:00"
    assert settings["min_interval_seconds"] == 9


def test_unknown_api_route_does_not_fall_back_to_spa(tmp_path: Path):
    client, _service = make_client(tmp_path)
    response = client.get("/api/does-not-exist")
    assert response.status_code == 404
