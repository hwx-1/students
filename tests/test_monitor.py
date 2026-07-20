import pytest

from syu_electives.config import TargetSpec
from syu_electives.errors import ConfigurationError
from syu_electives.models import Course
from syu_electives.monitor import resolve_targets


def course(class_id, code, teacher, schedule, weekday="1", periods="1-2", weeks=None):
    return Course.from_api(
        {
            "jx0404id": class_id,
            "kch": code,
            "kcmc": "课程 " + code,
            "skls": teacher,
            "sksj": schedule,
            "syrs": 0,
            "kkapList": [
                {
                    "xq": weekday,
                    "skjcmc": periods,
                    "skzcList": weeks or ["1", "2"],
                }
            ],
        }
    )


def test_resolve_targets_uses_all_three_exact_fields():
    catalog = [
        course("A", "K1", "张老师", "周一1-2节"),
        course("B", "K1", "李老师", "周一1-2节"),
    ]
    result = resolve_targets(catalog, [TargetSpec("K1", "李老师", "周一1-2节")])
    assert result[0].course.teaching_class_id == "B"


def test_resolve_targets_rejects_zero_match_with_suggestions():
    catalog = [course("A", "K1", "张老师", "周一1-2节")]
    with pytest.raises(ConfigurationError, match="同编号可选项"):
        resolve_targets(catalog, [TargetSpec("K1", "李老师", "周一1-2节")])


def test_resolve_targets_rejects_conflicting_goal_courses():
    catalog = [
        course("A", "K1", "张老师", "周一1-2节", periods="1-2"),
        course("B", "K2", "李老师", "周一2-3节", periods="2-3"),
    ]
    targets = [
        TargetSpec("K1", "张老师", "周一1-2节"),
        TargetSpec("K2", "李老师", "周一2-3节"),
    ]
    with pytest.raises(ConfigurationError, match="时间冲突"):
        resolve_targets(catalog, targets)

