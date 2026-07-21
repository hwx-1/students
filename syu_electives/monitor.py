from __future__ import annotations

import json
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .client import QiangzhiClient
from .config import AppConfig, TargetSpec
from .errors import ApiError, CaptchaError, ConfigurationError, SessionExpired
from .models import Course, SelectionResult, TargetRuntime, find_conflicts
from .notify import notify
from .ocr import CaptchaSolver


CAPTCHA_TOKENS = (
    "验证码",
    "校验码",
    "kaptcha.incorrect",
    "kaptcha.invalid",
)
FULL_TOKENS = ("已满", "人数已满", "没有余量", "无余量", "名额已满")
ALREADY_SELECTED_TOKENS = ("已经选", "已选过", "重复选课", "已选择")
SESSION_TOKENS = ("重新登录", "登录超时", "会话失效", "未登录")
PERMANENT_TOKENS = (
    "冲突",
    "限选",
    "不在选课范围",
    "不能选择",
    "不可选择",
    "学分上限",
    "超过学分",
    "超出学分",
    "未满足",
)
TRANSIENT_TOKENS = ("繁忙", "稍后", "超时", "重试", "网络异常")


def _stamp() -> str:
    return datetime.now().strftime("%H:%M:%S")


def log(message: str) -> None:
    print("[{}] {}".format(_stamp(), message), flush=True)


def _target_key(spec: TargetSpec) -> str:
    return "\u241f".join(spec.key)


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data: Dict[str, Dict[str, str]] = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = {
                        str(key): value
                        for key, value in raw.items()
                        if isinstance(value, dict)
                    }
            except (OSError, ValueError):
                self.data = {}

    def status_for(self, spec: TargetSpec) -> Tuple[str, str]:
        item = self.data.get(_target_key(spec), {})
        return str(item.get("status") or "pending"), str(item.get("message") or "")

    def update(self, spec: TargetSpec, status: str, message: str) -> None:
        self.data[_target_key(spec)] = {
            "status": status,
            "message": message,
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)


def resolve_targets(courses: Iterable[Course], targets: List[TargetSpec]) -> List[TargetRuntime]:
    catalog = list(courses)
    resolved: List[TargetRuntime] = []
    errors: List[str] = []
    for index, target in enumerate(targets, start=1):
        matches = [course for course in catalog if course.key == target.key]
        if not matches:
            similar = [course for course in catalog if course.course_code == target.course_code]
            if similar:
                examples = "；".join(
                    "{} / {}".format(item.teacher, item.schedule) for item in similar[:5]
                )
                errors.append(
                    "目标 {} 未精确匹配：{}；同编号可选项：{}".format(index, target.course_code, examples)
                )
            else:
                errors.append("目标 {} 未找到课程编号 {}".format(index, target.course_code))
            continue
        if len(matches) > 1:
            ids = ", ".join(item.teaching_class_id for item in matches)
            errors.append("目标 {} 匹配到多个教学班：{}".format(index, ids))
            continue
        resolved.append(TargetRuntime(index=index, course=matches[0]))
    if errors:
        raise ConfigurationError("\n".join(errors))

    conflicts = find_conflicts(runtime.course for runtime in resolved)
    if conflicts:
        details = [
            "{} 与 {} 时间冲突".format(left.name, right.name) for left, right in conflicts
        ]
        raise ConfigurationError("目标课程自身存在冲突，无法全部选上:\n" + "\n".join(details))
    return resolved


class CourseMonitor:
    def __init__(
        self,
        client: QiangzhiClient,
        config: AppConfig,
        solver: CaptchaSolver,
        account: str,
        password: str,
        round_id: str,
        state_path: Path,
    ) -> None:
        self.client = client
        self.config = config
        self.solver = solver
        self.account = account
        self.password = password
        self.round_id = round_id
        self.state = StateStore(state_path)

    def _reauthenticate(self) -> None:
        log("会话失效，正在重新登录")
        self.client.login(
            self.account,
            self.password,
            self.solver,
            max_ocr_attempts=self.config.poll.max_captcha_attempts,
        )
        self.client.enter_round(self.round_id)
        log("重新登录成功")

    def prepare(self) -> List[TargetRuntime]:
        log("获取公选课目录并解析 {} 个目标".format(len(self.config.targets)))
        courses = self.client.fetch_courses(page_size=200)
        runtimes = resolve_targets(courses, self.config.targets)
        for runtime, spec in zip(runtimes, self.config.targets):
            status, message = self.state.status_for(spec)
            if status in ("done", "done_unverified", "failed", "paused"):
                runtime.status = status
                runtime.message = message
            log(
                "目标 {}: {} / {} / {} / 当前余量 {} / 状态 {}".format(
                    runtime.index,
                    runtime.course.course_code,
                    runtime.course.teacher,
                    runtime.course.schedule,
                    runtime.course.remaining,
                    runtime.status,
                )
            )
        return runtimes

    def _refresh(self, runtime: TargetRuntime) -> Optional[Course]:
        courses = self.client.fetch_courses(keyword=runtime.course.name, page_size=100)
        matches = [item for item in courses if item.key == runtime.course.key]
        if len(matches) == 1:
            runtime.course = matches[0]
            return matches[0]
        if len(matches) > 1:
            runtime.status = "paused"
            runtime.message = "刷新后匹配到多个教学班，已暂停"
            return None
        log("目标 {} 本轮未出现在查询结果中".format(runtime.index))
        return None

    def _submit_with_captcha(self, course: Course) -> SelectionResult:
        last_result: Optional[SelectionResult] = None
        for attempt in range(1, self.config.poll.max_captcha_attempts + 1):
            image = self.client.fetch_selection_captcha()
            try:
                # 已提供的提交验证码样本为 5 位；兼容临时切换为 4 位的配置。
                code = self.solver.solve(image, expected_lengths=(5, 4))
            except CaptchaError as exc:
                log("目标 {} OCR 第 {} 次未得到有效结果: {}".format(course.course_code, attempt, exc))
                continue
            result = self.client.submit_course(course.teaching_class_id, code)
            last_result = result
            if result.success or not any(token in result.message for token in CAPTCHA_TOKENS):
                return result
            log("目标 {} 验证码错误，刷新后重试 ({}/{})".format(
                course.course_code, attempt, self.config.poll.max_captcha_attempts
            ))

        image = self.client.fetch_selection_captcha()
        manual_code = self.solver.manual(image, "选课验证码", expected_lengths=(5, 4))
        result = self.client.submit_course(course.teaching_class_id, manual_code)
        return result if result else last_result or SelectionResult(False, "验证码失败", {})

    def _verify_after_success(self, course: Course) -> Optional[bool]:
        verification: Optional[bool] = None
        for attempt in range(3):
            if attempt:
                time.sleep(2)
            verification = self.client.verify_selected(course)
            if verification is True or verification is None:
                break
        return verification

    def _mark(self, runtime: TargetRuntime, status: str, message: str) -> None:
        runtime.status = status
        runtime.message = message
        spec = self.config.targets[runtime.index - 1]
        self.state.update(spec, status, message)

    def _handle_result(self, runtime: TargetRuntime, result: SelectionResult) -> None:
        message = result.message or "系统未返回说明"
        if result.success:
            verification = self._verify_after_success(runtime.course)
            if verification is True:
                status = "done"
                detail = "选课成功，已在选课结果页确认"
            else:
                # 服务端 success 是提交的权威结果；不重复提交，避免误操作。
                status = "done_unverified"
                detail = "选课接口返回成功，但结果页未能二次确认"
            self._mark(runtime, status, detail)
            log("目标 {}: {}".format(runtime.index, detail))
            notify("公选课提交成功", "{}：{}".format(runtime.course.name, detail))
            return

        if any(token in message for token in SESSION_TOKENS):
            raise SessionExpired(message)
        if any(token in message for token in ALREADY_SELECTED_TOKENS):
            self._mark(runtime, "done", "系统提示已经选择：{}".format(message))
            notify("课程已在选课结果中", runtime.course.name)
            return
        if any(token in message for token in FULL_TOKENS + CAPTCHA_TOKENS + TRANSIENT_TOKENS):
            log("目标 {} 暂未成功: {}".format(runtime.index, message))
            return
        if any(token in message for token in PERMANENT_TOKENS):
            self._mark(runtime, "failed", message)
            log("目标 {} 已停止重试: {}".format(runtime.index, message))
            notify("课程无法继续选择", "{}：{}".format(runtime.course.name, message))
            return

        self._mark(runtime, "paused", message)
        log("目标 {} 返回未知错误，已暂停: {}".format(runtime.index, message))
        notify("课程监控需要检查", "{}：{}".format(runtime.course.name, message))

    def run(self, runtimes: List[TargetRuntime]) -> int:
        deadline = self.config.deadline
        while datetime.now(deadline.tzinfo) < deadline:
            pending = [runtime for runtime in runtimes if runtime.status == "pending"]
            if not pending:
                break
            log("开始新一轮检查，待完成 {} 门".format(len(pending)))
            try:
                for position, runtime in enumerate(pending):
                    course = self._refresh(runtime)
                    if runtime.status == "paused":
                        self._mark(runtime, runtime.status, runtime.message)
                        notify("课程匹配异常", runtime.message)
                        continue
                    if course is None:
                        continue
                    # 限选相关字段在不同强智版本中含义不一致，交给提交接口裁决；
                    # ctsm 是系统明确给出的时间冲突，可直接停止该目标。
                    if course.conflict_message:
                        message = course.conflict_message
                        self._mark(runtime, "failed", message)
                        notify("课程条件不符", "{}：{}".format(course.name, message))
                        continue
                    log("目标 {} 当前余量 {}".format(runtime.index, course.remaining))
                    if course.remaining > 0:
                        result = self._submit_with_captcha(course)
                        self._handle_result(runtime, result)
                    if position < len(pending) - 1:
                        time.sleep(self.config.poll.request_spacing_seconds)
            except SessionExpired:
                self._reauthenticate()
                continue
            except ApiError as exc:
                log("本轮请求异常，将退避后继续: {}".format(exc))
                notify("教务系统请求异常", str(exc), sound=False)

            remaining = [runtime for runtime in runtimes if runtime.status == "pending"]
            if remaining:
                delay = random.uniform(
                    self.config.poll.min_interval_seconds,
                    self.config.poll.max_interval_seconds,
                )
                seconds_left = (deadline - datetime.now(deadline.tzinfo)).total_seconds()
                if seconds_left <= 0:
                    break
                time.sleep(min(delay, seconds_left))

        pending = [runtime for runtime in runtimes if runtime.status == "pending"]
        failed = [runtime for runtime in runtimes if runtime.status in ("failed", "paused")]
        done = [runtime for runtime in runtimes if runtime.status in ("done", "done_unverified")]
        if pending:
            message = "截止时间到：成功 {}，未完成 {}，失败/暂停 {}".format(
                len(done), len(pending), len(failed)
            )
            log(message)
            notify("公选课监控已到截止时间", message)
            return 2
        if failed:
            message = "监控结束：成功 {}，失败/暂停 {}".format(len(done), len(failed))
            log(message)
            notify("公选课监控结束", message)
            return 2
        message = "全部 {} 门目标课程均已完成".format(len(done))
        log(message)
        notify("公选课监控完成", message)
        return 0
