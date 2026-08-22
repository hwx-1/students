"""版本标识：admin（完整版）或 student（学生分发版）。

学生版由打包脚本在构建时生成 ``_build_edition.py`` 注入；
开发态与源码运行默认 admin，保持现有行为不变。
"""
from __future__ import annotations

try:
    from ._build_edition import EDITION  # type: ignore
except Exception:  # pragma: no cover - 开发态无构建注入文件
    EDITION = "admin"

IS_STUDENT = EDITION == "student"
