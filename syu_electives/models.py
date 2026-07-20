from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple


def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(str(value)))
    except (TypeError, ValueError):
        return default


def normalize_text(value: Any) -> str:
    return "".join(str(value or "").split()).lower()


def _periods(value: Any) -> FrozenSet[int]:
    text = str(value or "").replace("节", "")
    numbers: List[int] = []
    for part in text.replace("—", "-").split("-"):
        try:
            numbers.append(int(part.strip()))
        except ValueError:
            continue
    if not numbers:
        return frozenset()
    if len(numbers) == 1:
        return frozenset(numbers)
    start, end = min(numbers[0], numbers[-1]), max(numbers[0], numbers[-1])
    return frozenset(range(start, end + 1))


@dataclass(frozen=True)
class ScheduleSlot:
    weekday: int
    periods: FrozenSet[int]
    weeks: FrozenSet[int]

    def conflicts_with(self, other: "ScheduleSlot") -> bool:
        if self.weekday != other.weekday or not (self.periods & other.periods):
            return False
        # 周次缺失时采取保守策略，视为可能冲突。
        return not self.weeks or not other.weeks or bool(self.weeks & other.weeks)


@dataclass(frozen=True)
class Course:
    teaching_class_id: str
    course_code: str
    name: str
    credits: str
    hours: str
    teacher: str
    schedule: str
    location: str
    campus: str
    capacity: int
    enrolled: int
    remaining: int
    conflict_message: str
    restriction_message: str
    category: str
    nature: str
    arrangements: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)
    raw: Dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @classmethod
    def from_api(cls, raw: Dict[str, Any]) -> "Course":
        arrangements = raw.get("kkapList") or []
        if not isinstance(arrangements, list):
            arrangements = []

        restriction_parts = []
        for key in (
            "xkxzsm",
            "xkxzw",
            "xzsm",
            "bksm",
            "xkbz",
            "tsxx",
        ):
            value = str(raw.get(key) or "").strip()
            if value and value not in restriction_parts:
                restriction_parts.append(value)

        capacity = _as_int(raw.get("xxrs"))
        enrolled = _as_int(raw.get("xkrs"))
        default_remaining = max(capacity - enrolled, 0) if capacity else 0
        return cls(
            teaching_class_id=str(raw.get("jx0404id") or "").strip(),
            course_code=str(raw.get("kch") or "").strip(),
            name=str(raw.get("kcmc") or "").strip(),
            credits=str(raw.get("xf") or "").strip(),
            hours=str(raw.get("zxs") or "").strip(),
            teacher=str(raw.get("skls") or "").strip(),
            schedule=str(raw.get("sksj") or "").strip(),
            location=str(raw.get("skdd") or "").strip(),
            campus=str(raw.get("xqmc") or "").strip(),
            capacity=capacity,
            enrolled=enrolled,
            remaining=_as_int(raw.get("syrs"), default_remaining),
            conflict_message=str(raw.get("ctsm") or "").strip(),
            restriction_message="；".join(restriction_parts),
            category=str(raw.get("szkcflmc") or "").strip(),
            nature=str(raw.get("kcxzmc") or "").strip(),
            arrangements=tuple(item for item in arrangements if isinstance(item, dict)),
            raw=dict(raw),
        )

    @property
    def key(self) -> Tuple[str, str, str]:
        return (
            normalize_text(self.course_code),
            normalize_text(self.teacher),
            normalize_text(self.schedule),
        )

    @property
    def slots(self) -> Tuple[ScheduleSlot, ...]:
        result: List[ScheduleSlot] = []
        for item in self.arrangements:
            weekday = _as_int(item.get("xq"))
            periods = _periods(item.get("skjcmc"))
            raw_weeks = item.get("skzcList") or []
            if isinstance(raw_weeks, str):
                raw_weeks = raw_weeks.replace("，", ",").split(",")
            weeks = frozenset(_as_int(value) for value in raw_weeks if _as_int(value))
            if weekday and periods:
                result.append(ScheduleSlot(weekday, periods, weeks))
        return tuple(result)

    def conflicts_with(self, other: "Course") -> bool:
        return any(left.conflicts_with(right) for left in self.slots for right in other.slots)


@dataclass(frozen=True)
class SelectionRound:
    round_id: str
    name: str
    href: str = ""


@dataclass(frozen=True)
class SelectionResult:
    success: bool
    message: str
    payload: Dict[str, Any]


@dataclass
class TargetRuntime:
    index: int
    course: Course
    status: str = "pending"
    message: str = ""


def find_conflicts(courses: Iterable[Course]) -> List[Tuple[Course, Course]]:
    items = list(courses)
    conflicts: List[Tuple[Course, Course]] = []
    for index, left in enumerate(items):
        for right in items[index + 1 :]:
            if left.conflicts_with(right):
                conflicts.append((left, right))
    return conflicts

