from syu_electives.models import Course, ScheduleSlot


def make_course(**overrides):
    raw = {
        "jx0404id": "CLASS-1",
        "kch": "31006069",
        "kcmc": "碳中和技术与政策（经济类）",
        "xf": 2,
        "zxs": 32,
        "skls": "孙晓雪",
        "sksj": "1-16周 星期一 9-10节",
        "skdd": "B01425CAI",
        "xqmc": "主校区",
        "xxrs": "135",
        "xkrs": "84",
        "syrs": "51",
        "ctsm": "",
        "szkcflmc": "经济类",
        "kcxzmc": "通识选修课程",
        "kkapList": [
            {"skzcList": ["1", "2", "3"], "xq": "1", "skjcmc": "9-10"}
        ],
    }
    raw.update(overrides)
    return Course.from_api(raw)


def test_course_parses_api_fields_and_matching_key():
    course = make_course()
    assert course.capacity == 135
    assert course.enrolled == 84
    assert course.remaining == 51
    assert course.key == ("31006069", "孙晓雪", "1-16周星期一9-10节")
    assert course.slots[0].periods == frozenset({9, 10})
    assert course.slots[0].weeks == frozenset({1, 2, 3})


def test_schedule_conflict_requires_day_period_and_overlapping_week():
    left = ScheduleSlot(1, frozenset({9, 10}), frozenset({1, 2, 3}))
    assert left.conflicts_with(ScheduleSlot(1, frozenset({10, 11}), frozenset({3, 4})))
    assert not left.conflicts_with(ScheduleSlot(2, frozenset({9, 10}), frozenset({1, 2})))
    assert not left.conflicts_with(ScheduleSlot(1, frozenset({9, 10}), frozenset({8, 9})))


def test_course_conflicts_using_arrangement_details():
    first = make_course()
    second = make_course(
        jx0404id="CLASS-2",
        kch="OTHER",
        skls="另一位教师",
        sksj="3周 星期一 10-11节",
        kkapList=[{"skzcList": ["3"], "xq": "1", "skjcmc": "10-11"}],
    )
    assert first.conflicts_with(second)

