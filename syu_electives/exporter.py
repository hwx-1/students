from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, List

from .errors import ApiError
from .models import Course


HEADERS = [
    "教学班ID",
    "课程编号",
    "课程名称",
    "教师",
    "匹配上课时间",
    "地点",
    "校区",
    "学分",
    "总学时",
    "容量",
    "已选",
    "余量",
    "冲突提示",
    "限选提示",
    "课程类别",
    "课程性质",
]


def _row(course: Course) -> List[object]:
    return [
        course.teaching_class_id,
        course.course_code,
        course.name,
        course.teacher,
        course.schedule,
        course.location,
        course.campus,
        course.credits,
        course.hours,
        course.capacity,
        course.enrolled,
        course.remaining,
        course.conflict_message,
        course.restriction_message,
        course.category,
        course.nature,
    ]


def export_excel(courses: Iterable[Course], output: Path) -> Path:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise ApiError("缺少 openpyxl，请先安装项目依赖") from exc

    items = sorted(courses, key=lambda item: (item.course_code, item.teacher, item.schedule))
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "公选课"
    sheet.append(HEADERS)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    full_fill = PatternFill("solid", fgColor="F4CCCC")
    warning_fill = PatternFill("solid", fgColor="FCE5CD")
    for cell in sheet[1]:
        cell.fill = header_fill
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for course in items:
        sheet.append(_row(course))
        row_number = sheet.max_row
        if course.remaining <= 0:
            for cell in sheet[row_number]:
                cell.fill = full_fill
        elif course.conflict_message or course.restriction_message:
            for cell in sheet[row_number]:
                cell.fill = warning_fill

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_view.showGridLines = False
    widths = [22, 14, 34, 14, 34, 22, 12, 9, 9, 9, 9, 9, 24, 24, 14, 18]
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output)
    return output


def export_json(courses: Iterable[Course], output: Path) -> Path:
    output = output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = [course.raw for course in courses]
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return output

