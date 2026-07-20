from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Sequence

from .errors import CaptchaError


class CaptchaSolver:
    def __init__(self) -> None:
        try:
            import ddddocr
        except ImportError as exc:
            raise CaptchaError("缺少 ddddocr，请先安装项目依赖") from exc
        # beta=True 对传统四字符验证码通常更稳；部分 ddddocr 版本不支持时回退。
        try:
            self._engine = ddddocr.DdddOcr(show_ad=False, beta=True)
        except TypeError:
            self._engine = ddddocr.DdddOcr(show_ad=False)

    def solve(self, image: bytes, expected_lengths: Sequence[int] = (4,)) -> str:
        try:
            result = str(self._engine.classification(image) or "")
        except Exception as exc:
            raise CaptchaError("OCR 运行失败: {}".format(exc)) from exc
        result = re.sub(r"[^0-9A-Za-z]", "", result)
        if len(result) not in expected_lengths:
            expected = " 或 ".join(str(value) for value in expected_lengths)
            raise CaptchaError("OCR 结果不是 {} 个字符: {!r}".format(expected, result))
        return result

    def manual(
        self,
        image: bytes,
        label: str,
        expected_lengths: Sequence[int] = (4,),
    ) -> str:
        fd, raw_path = tempfile.mkstemp(prefix="syu-captcha-", suffix=".jpg")
        path = Path(raw_path)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(image)
            if os.uname().sysname == "Darwin":
                subprocess.run(
                    ["open", str(path)],
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            expected = " 或 ".join(str(value) for value in expected_lengths)
            value = input(
                "{} OCR 连续失败，请输入图片中的 {} 位验证码: ".format(label, expected)
            ).strip()
            value = re.sub(r"[^0-9A-Za-z]", "", value)
            if len(value) not in expected_lengths:
                raise CaptchaError("人工验证码必须是 {} 个字母或数字".format(expected))
            return value
        finally:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
