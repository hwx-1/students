from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from .errors import ConfigurationError
from .models import normalize_text


DEFAULT_BASE_URL = "https://sdjwxt.syu.edu.cn"
DEFAULT_TIMEZONE = "Asia/Shanghai"
DEFAULT_CONFIG_PATH = Path("config.yaml")


@dataclass(frozen=True)
class TargetSpec:
    course_code: str
    teacher: str
    schedule: str

    @property
    def key(self):
        return (
            normalize_text(self.course_code),
            normalize_text(self.teacher),
            normalize_text(self.schedule),
        )


@dataclass(frozen=True)
class PollSettings:
    min_interval_seconds: float = 8.0
    max_interval_seconds: float = 12.0
    request_spacing_seconds: float = 1.2
    max_captcha_attempts: int = 3


@dataclass(frozen=True)
class AppConfig:
    account: str
    base_url: str = DEFAULT_BASE_URL
    round_id: str = ""
    deadline_text: str = ""
    timezone: str = DEFAULT_TIMEZONE
    output: str = "courses.xlsx"
    verify_tls: bool = True
    poll: PollSettings = field(default_factory=PollSettings)
    targets: List[TargetSpec] = field(default_factory=list)

    @property
    def deadline(self) -> datetime:
        if not self.deadline_text:
            raise ConfigurationError("配置缺少 deadline，例如 2026-07-21 18:00")
        text = self.deadline_text.strip()
        parsed: Optional[datetime] = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            raise ConfigurationError("deadline 格式应为 YYYY-MM-DD HH:MM[:SS]")
        try:
            zone = ZoneInfo(self.timezone)
        except Exception as exc:
            raise ConfigurationError("无效时区: {}".format(self.timezone)) from exc
        return parsed.replace(tzinfo=zone)

    def validate(self, require_targets: bool = False) -> None:
        if not self.account or self.account.startswith("请填写"):
            raise ConfigurationError("请先在 config.yaml 中填写学号 account")
        if not self.base_url.startswith("https://"):
            raise ConfigurationError("base_url 必须使用 https://")
        if self.poll.min_interval_seconds < 5:
            raise ConfigurationError("min_interval_seconds 不得低于 5 秒")
        if self.poll.max_interval_seconds < self.poll.min_interval_seconds:
            raise ConfigurationError("max_interval_seconds 不能小于 min_interval_seconds")
        if self.poll.request_spacing_seconds < 0.5:
            raise ConfigurationError("request_spacing_seconds 不得低于 0.5 秒")
        if self.poll.max_captcha_attempts < 1 or self.poll.max_captcha_attempts > 5:
            raise ConfigurationError("max_captcha_attempts 必须在 1 到 5 之间")
        if require_targets:
            if not self.targets:
                raise ConfigurationError("watch 需要至少一个 targets 条目")
            if len(self.targets) > 5:
                raise ConfigurationError("本工具最多同时监控 5 门课程")
            seen = set()
            for target in self.targets:
                if not all((target.course_code, target.teacher, target.schedule)):
                    raise ConfigurationError("每个目标都必须填写 course_code、teacher、schedule")
                if any(
                    value.startswith("请")
                    for value in (target.course_code, target.teacher, target.schedule)
                ):
                    raise ConfigurationError("请把 targets 中的示例占位内容替换为 Excel 的真实值")
                if target.key in seen:
                    raise ConfigurationError("targets 中存在重复课程: {}".format(target.course_code))
                seen.add(target.key)
            if self.deadline <= datetime.now(self.deadline.tzinfo):
                raise ConfigurationError("deadline 已经过期")


def _mapping(value: Any, label: str) -> Dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigurationError("{} 必须是 YAML 对象".format(label))
    return value


def load_config(path: Path) -> AppConfig:
    try:
        import yaml
    except ImportError as exc:
        raise ConfigurationError("缺少 PyYAML，请先安装项目依赖") from exc

    if not path.exists():
        raise ConfigurationError("找不到配置文件: {}；先运行 syu-electives init".format(path))
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        raise ConfigurationError("无法解析配置文件 {}: {}".format(path, exc)) from exc
    raw = _mapping(raw, "配置根节点")
    poll_raw = _mapping(raw.get("poll"), "poll")
    targets_raw = raw.get("targets") or []
    if not isinstance(targets_raw, list):
        raise ConfigurationError("targets 必须是列表")
    targets: List[TargetSpec] = []
    for index, item in enumerate(targets_raw, start=1):
        item = _mapping(item, "targets[{}]".format(index))
        targets.append(
            TargetSpec(
                course_code=str(item.get("course_code") or "").strip(),
                teacher=str(item.get("teacher") or "").strip(),
                schedule=str(item.get("schedule") or "").strip(),
            )
        )
    return AppConfig(
        account=str(raw.get("account") or "").strip(),
        base_url=str(raw.get("base_url") or DEFAULT_BASE_URL).rstrip("/"),
        round_id=str(raw.get("round_id") or "").strip(),
        deadline_text=str(raw.get("deadline") or "").strip(),
        timezone=str(raw.get("timezone") or DEFAULT_TIMEZONE).strip(),
        output=str(raw.get("output") or "courses.xlsx").strip(),
        verify_tls=bool(raw.get("verify_tls", True)),
        poll=PollSettings(
            min_interval_seconds=float(poll_raw.get("min_interval_seconds", 8)),
            max_interval_seconds=float(poll_raw.get("max_interval_seconds", 12)),
            request_spacing_seconds=float(poll_raw.get("request_spacing_seconds", 1.2)),
            max_captcha_attempts=int(poll_raw.get("max_captcha_attempts", 3)),
        ),
        targets=targets,
    )


CONFIG_TEMPLATE = """# 不要在此文件中填写密码；密码由 macOS 钥匙串保存。
account: "请填写学号"
base_url: "https://sdjwxt.syu.edu.cn"

# 留空时自动选择唯一开放的公选课轮次；存在多个轮次时按报错提示填写。
round_id: ""

deadline: "2026-07-21 18:00"
timezone: "Asia/Shanghai"
output: "courses.xlsx"
verify_tls: true

poll:
  min_interval_seconds: 8
  max_interval_seconds: 12
  request_spacing_seconds: 1.2
  max_captcha_attempts: 3

# 先运行 list，以下三个值必须逐字复制 Excel 中对应列。
# 最多填写 5 门；每轮都会检查全部未完成目标。
targets:
  - course_code: "请复制课程编号"
    teacher: "请复制教师"
    schedule: "请复制匹配上课时间"
"""


def write_template(path: Path) -> None:
    if path.exists():
        raise ConfigurationError("配置文件已存在，不会覆盖: {}".format(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(CONFIG_TEMPLATE, encoding="utf-8")


class CredentialStore:
    SERVICE = "syu-electives"

    def get(self, account: str) -> Optional[str]:
        try:
            import keyring
        except ImportError as exc:
            raise ConfigurationError("缺少 keyring，请先安装项目依赖") from exc
        try:
            return keyring.get_password(self.SERVICE, account)
        except Exception as exc:
            raise ConfigurationError("无法读取 macOS 钥匙串: {}".format(exc)) from exc

    def set(self, account: str, password: str) -> None:
        try:
            import keyring
            keyring.set_password(self.SERVICE, account, password)
        except Exception as exc:
            raise ConfigurationError("无法写入 macOS 钥匙串: {}".format(exc)) from exc

    def delete(self, account: str) -> bool:
        try:
            import keyring
            keyring.delete_password(self.SERVICE, account)
            return True
        except Exception:
            return False
