from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urljoin, urlparse, urlunparse

from .errors import ApiError, AuthenticationError, CaptchaError, SessionExpired
from .models import Course, SelectionResult, SelectionRound, normalize_text
from .ocr import CaptchaSolver


LOGIN_CAPTCHA_PATH = "/verifycode.servlet"
LOGIN_FACTOR_PATH = "/Logon.do?method=logon&flag=sess"
LOGIN_PATH = "/Logon.do?method=logon"
ROUND_LIST_PATH = "/jsxsd/xsxk/xklc_list"
ROUND_INDEX_PATH = "/jsxsd/xsxk/xsxk_index?jx0502zbid={}"
COURSE_LIST_PATH = "/jsxsd/xsxkkc/xsxkGgxxkxk"
SELECT_CAPTCHA_PATH = "/jsxsd/sys/kaptcha/handleRequestInternal"
SELECT_PATH = "/jsxsd/xsxkkc/ggxxkxkOper"
SELECTION_RESULT_PATH = "/jsxsd/xsxkjg/comeInXkXx"
TIMETABLE_PATH = "/jsxsd/xskb/xskb_list.do"


def normalize_base_url(value: str) -> str:
    """Accept a root or copied course-center URL and keep its deployment prefix."""
    raw = str(value or "").strip()
    if not raw:
        raise ApiError("选课中心网址不能为空")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ApiError("选课中心网址必须是有效的 HTTPS 地址")
    path = parsed.path.rstrip("/")
    marker = path.lower().find("/jsxsd")
    prefix = path[:marker] if marker >= 0 else ""
    return urlunparse(("https", parsed.netloc, prefix, "", "", "")).rstrip("/")


def generate_encoded(data_str: str, account: str, password: str) -> str:
    """复现登录页 JavaScript 的 encoded 生成逻辑。"""
    if "#" not in data_str:
        raise AuthenticationError("登录加密因子格式异常")
    scode, sxh = data_str.strip().split("#", 1)
    code = "{}%%%{}".format(account, password)
    prefix_length = min(20, len(code))
    if len(sxh) < prefix_length or not sxh[:prefix_length].isdigit():
        raise AuthenticationError("登录加密序列格式异常")

    parts: List[str] = []
    remaining = scode
    for index, char in enumerate(code):
        if index >= 20:
            parts.append(code[index:])
            break
        amount = int(sxh[index])
        parts.append(char)
        parts.append(remaining[:amount])
        remaining = remaining[amount:]
    return "".join(parts)


def _safe_message(payload: Dict[str, Any]) -> str:
    for key in ("message", "msg", "error", "info"):
        value = payload.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return "系统未返回说明"


class QiangzhiClient:
    def __init__(
        self,
        base_url: str,
        login_base_url: str = "",
        verify_tls: bool = True,
        timeout: float = 20.0,
        session: Any = None,
    ) -> None:
        try:
            import requests
        except ImportError as exc:
            raise ApiError("缺少 requests，请先安装项目依赖") from exc
        self._requests = requests
        self.base_url = normalize_base_url(base_url)
        self.login_base_url = normalize_base_url(login_base_url or base_url)
        self.timeout = timeout
        self.verify_tls = verify_tls
        self.session = session or requests.Session()
        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0 Safari/537.36"
                ),
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )

    @classmethod
    def probe(cls, base_url: str, verify_tls: bool = True) -> Dict[str, str]:
        """Validate the known Qiangzhi login endpoints without using credentials."""
        client = cls(base_url, verify_tls=verify_tls, timeout=12)
        try:
            center = client._request("GET", ROUND_LIST_PATH, allow_redirects=True)
            final = urlparse(center.url)
            final_path = final.path or ""
            login_marker = final_path.lower().find("/logon.do")
            if login_marker < 0:
                login_marker = final_path.lower().find("/verifycode.servlet")
            login_prefix = final_path[:login_marker] if login_marker >= 0 else ""
            if client._looks_like_login(center) or login_marker >= 0:
                client.login_base_url = urlunparse(
                    ("https", final.netloc, login_prefix, "", "", "")
                ).rstrip("/")
            captcha = client._request_login(
                "GET",
                LOGIN_CAPTCHA_PATH,
                params={"t": str(time.time_ns())},
                headers={"Accept": "image/*,*/*;q=0.8"},
            )
            content_type = captcha.headers.get("Content-Type", "").lower()
            if "image" not in content_type or not captcha.content:
                raise ApiError("未识别到强智登录验证码接口")
            factor = client._request_login("GET", LOGIN_FACTOR_PATH).text.strip()
            if "#" not in factor:
                raise ApiError("未识别到强智登录加密接口")
            parsed = urlparse(client.base_url)
            return {
                "base_url": client.base_url,
                "site_name": "强智教务系统",
                "site_prefix": parsed.path.rstrip("/"),
                "login_base_url": client.login_base_url,
                "login_captcha": client._login_url(LOGIN_CAPTCHA_PATH),
                "course_center": client._url(ROUND_LIST_PATH),
            }
        finally:
            client.close()

    def _url(self, path: str) -> str:
        return urljoin(self.base_url + "/", path.lstrip("/"))

    def _login_url(self, path: str) -> str:
        return urljoin(self.login_base_url + "/", path.lstrip("/"))

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", self.timeout)
        kwargs.setdefault("verify", self.verify_tls)
        try:
            response = self.session.request(method, self._url(path), **kwargs)
            response.raise_for_status()
            return response
        except self._requests.RequestException as exc:
            raise ApiError("请求教务系统失败: {}".format(exc)) from exc

    def _request_login(self, method: str, path: str, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", self.timeout)
        kwargs.setdefault("verify", self.verify_tls)
        try:
            response = self.session.request(method, self._login_url(path), **kwargs)
            response.raise_for_status()
            return response
        except self._requests.RequestException as exc:
            raise ApiError("请求教务系统登录服务失败: {}".format(exc)) from exc

    @staticmethod
    def _looks_like_login(response: Any) -> bool:
        content_type = response.headers.get("Content-Type", "").lower()
        if "html" not in content_type and not response.text.lstrip().startswith("<"):
            return False
        text = response.text
        return (
            'name="userAccount"' in text
            and "Logon.do?method=logon" in text
            and "verifycode.servlet" in text
        )

    def _ensure_authenticated(self, response: Any) -> None:
        if self._looks_like_login(response):
            raise SessionExpired("登录会话已失效")

    @staticmethod
    def _extract_login_message(html: str) -> str:
        patterns = (
            r"showMsg[^>]*>\s*(?:&nbsp;)?\s*<[^>]*>([^<]+)",
            r"(?:alert|showMsg)[^\n]{0,80}[\"']([^\"']*(?:错误|失败|验证码|密码)[^\"']*)[\"']",
            r"<font[^>]*color=[\"']?red[^>]*>([^<]*(?:错误|失败|验证码|密码)[^<]*)</font>",
        )
        for pattern in patterns:
            match = re.search(pattern, html, re.IGNORECASE)
            if match:
                return re.sub(r"\s+", " ", match.group(1)).strip()
        return "登录未成功，可能是验证码识别错误"

    def login(
        self,
        account: str,
        password: str,
        solver: CaptchaSolver,
        max_ocr_attempts: int = 3,
        allow_manual: bool = True,
    ) -> None:
        self.session.cookies.clear()
        last_message = ""
        total_attempts = max_ocr_attempts + (1 if allow_manual else 0)
        for attempt in range(total_attempts):
            image = self.fetch_login_captcha()
            if attempt < max_ocr_attempts:
                try:
                    captcha = solver.solve(image)
                except CaptchaError as exc:
                    last_message = str(exc)
                    continue
            else:
                captcha = solver.manual(image, "登录验证码")

            success, last_message = self.submit_login(account, password, captcha)
            if success:
                return
        raise AuthenticationError("登录失败: {}".format(last_message or "验证码连续验证失败"))

    def fetch_login_captcha(self) -> bytes:
        image_response = self._request_login(
            "GET",
            LOGIN_CAPTCHA_PATH,
            params={"t": str(time.time_ns())},
            headers={"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
        )
        content_type = image_response.headers.get("Content-Type", "").lower()
        if "image" not in content_type:
            raise ApiError("登录验证码接口未返回图片")
        return image_response.content

    def submit_login(self, account: str, password: str, captcha: str) -> Tuple[bool, str]:
        factor_response = self._request_login("GET", LOGIN_FACTOR_PATH)
        data_str = factor_response.text.strip()
        encoded = generate_encoded(data_str, account, password)
        response = self._request_login(
            "POST",
            LOGIN_PATH,
            data={
                "userAccount": account,
                # 官方页面在生成 encoded 后会清空密码框。
                "userPassword": "",
                "RANDOMCODE": captcha,
                "encoded": encoded,
            },
            headers={"Referer": self._login_url("/")},
            allow_redirects=True,
        )
        if not self._looks_like_login(response):
            path = urlparse(response.url).path
            if "/jsxsd/" in path or "xsMain" in response.text or "退出" in response.text:
                return True, "登录成功"

        message = self._extract_login_message(response.text)
        if any(token in message for token in ("密码错误", "密码不正确", "账号不存在", "用户不存在")):
            raise AuthenticationError(message)
        return False, message

    def list_rounds(self) -> List[SelectionRound]:
        response = self._request("GET", ROUND_LIST_PATH)
        self._ensure_authenticated(response)
        try:
            from bs4 import BeautifulSoup
        except ImportError as exc:
            raise ApiError("缺少 beautifulsoup4，请先安装项目依赖") from exc

        soup = BeautifulSoup(response.text, "html.parser")
        found: Dict[str, SelectionRound] = {}
        patterns = (
            re.compile(r"jx0502zbid=([0-9A-Za-z_-]+)"),
            re.compile(r"(?:xsxk|xklc)[A-Za-z_]*\(\s*['\"]([0-9A-Za-z_-]+)['\"]"),
        )
        for anchor in soup.find_all("a"):
            source = " ".join(
                str(anchor.get(key) or "")
                for key in ("href", "onclick", "data-id", "data-url")
            )
            round_id = ""
            for pattern in patterns:
                match = pattern.search(source)
                if match:
                    round_id = match.group(1)
                    break
            if not round_id:
                continue
            row = anchor.find_parent("tr")
            parent_text = (
                row.get_text(" ", strip=True)
                if row is not None
                else (anchor.parent.get_text(" ", strip=True) if anchor.parent else "")
            )
            name = parent_text or anchor.get_text(" ", strip=True) or "未命名轮次"
            found.setdefault(round_id, SelectionRound(round_id, name, str(anchor.get("href") or "")))

        if not found:
            for pattern in patterns:
                for match in pattern.finditer(response.text):
                    round_id = match.group(1)
                    found.setdefault(round_id, SelectionRound(round_id, "未命名轮次", ""))
        return list(found.values())

    def choose_round(self, configured_round_id: str = "") -> SelectionRound:
        rounds = self.list_rounds()
        if configured_round_id:
            for item in rounds:
                if item.round_id == configured_round_id:
                    return item
            # 配置 ID 可能仍有效，但列表 HTML 无法解析；允许进入并由服务端裁决。
            return SelectionRound(configured_round_id, "配置指定轮次")
        if not rounds:
            raise ApiError("未发现开放的选课轮次；可能尚未开放，或页面结构已经变化")
        if len(rounds) == 1:
            return rounds[0]
        preferred = [
            item
            for item in rounds
            if any(token in item.name for token in ("公选", "通识", "公共选修"))
            and not any(token in item.name for token in ("结束", "关闭"))
        ]
        if len(preferred) == 1:
            return preferred[0]
        lines = ["{} ({})".format(item.name, item.round_id) for item in rounds]
        raise ApiError("发现多个选课轮次，请在 config.yaml 填写 round_id:\n- " + "\n- ".join(lines))

    def enter_round(self, round_id: str) -> None:
        response = self._request("GET", ROUND_INDEX_PATH.format(quote(round_id, safe="")))
        self._ensure_authenticated(response)
        if "选课" not in response.text and "xsxk" not in response.text:
            raise ApiError("无法进入选课轮次 {}，可能尚未开放".format(round_id))

    @staticmethod
    def _course_query_params(
        keyword: str = "",
        teacher: str = "",
        weekday: str = "",
        periods: str = "",
    ) -> Dict[str, str]:
        # requests 会再次编码百分号，因此先 quote 一次可得到系统所需的二次 URL 编码。
        return {
            "kcxx": quote(keyword, safe="") if keyword else "",
            "skls": quote(teacher, safe="") if teacher else "",
            "skxq": weekday,
            "skjc": periods,
            "sfym": "false",  # 保留已满课程
            "sfct": "false",  # 保留冲突课程
            "sfxx": "false",  # 保留限选不符课程，交给本地标注
            "szjylb": "",
        }

    @staticmethod
    def _datatable_body(start: int, length: int, echo: int) -> Dict[str, str]:
        columns = (
            "kch",
            "kcmc",
            "xf",
            "skls",
            "sksj",
            "skdd",
            "xqmc",
            "xkrs",
            "syrs",
            "ctsm",
            "szkcflmc",
            "czOper",
        )
        body: Dict[str, str] = {
            "sEcho": str(echo),
            "iColumns": str(len(columns)),
            "sColumns": "",
            "iDisplayStart": str(start),
            "iDisplayLength": str(length),
            "iSortingCols": "1",
            "iSortCol_0": "0",
            "sSortDir_0": "asc",
            "bSortable_0": "true",
        }
        for index, column in enumerate(columns):
            body["mDataProp_{}".format(index)] = column
        return body

    def fetch_courses(
        self,
        keyword: str = "",
        teacher: str = "",
        page_size: int = 200,
    ) -> List[Course]:
        start = 0
        echo = 1
        courses: Dict[str, Course] = {}
        while True:
            response = self._request(
                "POST",
                COURSE_LIST_PATH,
                params=self._course_query_params(keyword=keyword, teacher=teacher),
                data=self._datatable_body(start, page_size, echo),
                headers={"Referer": self._url(ROUND_LIST_PATH), "X-Requested-With": "XMLHttpRequest"},
            )
            self._ensure_authenticated(response)
            try:
                payload = response.json()
            except (ValueError, json.JSONDecodeError) as exc:
                raise ApiError("课程接口未返回 JSON，页面结构可能已经变化") from exc
            if not isinstance(payload, dict):
                raise ApiError("课程接口返回结构异常")
            rows = payload.get("aaData") or []
            if not isinstance(rows, list):
                raise ApiError("课程接口的 aaData 不是列表")
            for row in rows:
                if not isinstance(row, dict):
                    continue
                course = Course.from_api(row)
                if course.teaching_class_id:
                    courses[course.teaching_class_id] = course
            try:
                total = int(payload.get("iTotalDisplayRecords") or payload.get("iTotalRecords") or len(rows))
            except (TypeError, ValueError):
                total = len(rows)
            start += len(rows)
            echo += 1
            if not rows or start >= total:
                break
            if echo > 100:
                raise ApiError("课程分页超过 100 页，已停止以避免异常高频请求")
        return list(courses.values())

    def fetch_selection_captcha(self) -> bytes:
        response = self._request(
            "GET",
            SELECT_CAPTCHA_PATH,
            params={"_": str(time.time_ns())},
            headers={"Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8"},
        )
        self._ensure_authenticated(response)
        content_type = response.headers.get("Content-Type", "").lower()
        if "image" not in content_type:
            raise ApiError("选课验证码接口未返回图片")
        return response.content

    def submit_course(self, teaching_class_id: str, captcha: str) -> SelectionResult:
        response = self._request(
            "POST",
            SELECT_PATH,
            data={
                "jx0404id": teaching_class_id,
                "xkzy": "",
                "trjf": "",
                "verifyCode": captcha,
            },
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": self._url(ROUND_LIST_PATH)},
        )
        self._ensure_authenticated(response)
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise ApiError("选课提交接口未返回 JSON") from exc
        if not isinstance(payload, dict):
            raise ApiError("选课提交接口返回结构异常")
        success_value = payload.get("success")
        success = success_value is True or str(success_value).lower() in ("true", "1")
        return SelectionResult(success=success, message=_safe_message(payload), payload=payload)

    @staticmethod
    def _verify_course_html(
        html: str,
        course: Course,
        page_markers: Tuple[str, ...],
    ) -> Optional[bool]:
        """Return False only when the HTML is recognizably a complete result page."""
        text = normalize_text(html)
        if not text:
            return None
        if course.teaching_class_id and normalize_text(course.teaching_class_id) in text:
            return True
        signals = [course.course_code, course.name, course.teacher]
        matched = sum(
            1
            for signal in signals
            if signal and normalize_text(signal) in text
        )
        if matched >= 2:
            return True
        normalized_markers = (normalize_text(marker) for marker in page_markers)
        if any(marker and marker in text for marker in normalized_markers):
            return False
        return None

    def _verify_course_page(
        self,
        path: str,
        course: Course,
        page_markers: Tuple[str, ...],
    ) -> Optional[bool]:
        try:
            response = self._request("GET", path)
        except ApiError:
            return None
        self._ensure_authenticated(response)
        if response.status_code != 200 or self._looks_like_login(response):
            return None
        return self._verify_course_html(response.text, course, page_markers)

    def verify_selected(self, course: Course) -> Optional[bool]:
        """Cross-check the selection result and timetable.

        True means either source contains the course. False requires both sources
        to be recognizable and explicitly absent. Any unavailable or unknown
        page keeps the result inconclusive (None), preventing a duplicate submit.
        """
        result_page = self._verify_course_page(
            SELECTION_RESULT_PATH,
            course,
            ("选课结果", "课程编号", "课程名称", "退选", "暂无数据", "没有查询到"),
        )
        if result_page is True:
            return True
        timetable = self._verify_course_page(
            TIMETABLE_PATH,
            course,
            ("学生课表", "我的课表", "课程表", "星期一", "节次", "暂无数据"),
        )
        if timetable is True:
            return True
        if result_page is False and timetable is False:
            return False
        return None

    def close(self) -> None:
        self.session.close()
