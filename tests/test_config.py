from datetime import datetime
from pathlib import Path

import pytest

from syu_electives.config import AppConfig, PollSettings, TargetSpec, load_config
from syu_electives.errors import ConfigurationError


def test_load_config_and_deadline(tmp_path: Path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text(
        """
account: "20260001"
deadline: "2099-07-21 18:00"
targets:
  - course_code: "31006069"
    teacher: "孙晓雪"
    schedule: "1-16周 星期一 9-10节"
""",
        encoding="utf-8",
    )
    config = load_config(config_path)
    config.validate(require_targets=True)
    assert config.account == "20260001"
    assert config.deadline.year == 2099
    assert config.deadline.tzinfo is not None


def test_rejects_more_than_five_targets():
    targets = [TargetSpec(str(index), "教师", "星期一 1-2节") for index in range(6)]
    config = AppConfig(
        account="20260001",
        deadline_text="2099-01-01 00:00",
        targets=targets,
    )
    with pytest.raises(ConfigurationError, match="最多"):
        config.validate(require_targets=True)


def test_rejects_aggressive_polling():
    config = AppConfig(
        account="20260001",
        deadline_text="2099-01-01 00:00",
        poll=PollSettings(min_interval_seconds=1, max_interval_seconds=2),
        targets=[TargetSpec("A", "B", "C")],
    )
    with pytest.raises(ConfigurationError, match="不得低于 5"):
        config.validate(require_targets=True)

