from __future__ import annotations

import argparse
import getpass
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Optional, Sequence

from .client import QiangzhiClient
from .config import CredentialStore, DEFAULT_CONFIG_PATH, load_config, write_template
from .errors import SyuError
from .exporter import export_excel, export_json
from .monitor import CourseMonitor, log
from .notify import notify
from .ocr import CaptchaSolver


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="syu-electives",
        description="沈阳大学强智教务系统公选课列表与低频监控工具",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="配置文件路径（默认: config.yaml）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init", help="创建不含密码的配置模板")
    subparsers.add_parser("set-password", help="将密码写入 macOS 钥匙串")
    subparsers.add_parser("clear-password", help="从 macOS 钥匙串删除密码")

    list_parser = subparsers.add_parser("list", help="抓取全部公选课并导出 Excel")
    list_parser.add_argument("--output", type=Path, help="覆盖配置中的 Excel 输出路径")
    list_parser.add_argument("--json", type=Path, help="可选：同时保存原始课程 JSON")

    watch_parser = subparsers.add_parser("watch", help="监控目标课程并在有余量时提交")
    watch_parser.add_argument("--yes", action="store_true", help="跳过启动前的 YES 确认")
    watch_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只登录、解析目标并显示当前余量，不提交也不持续轮询",
    )
    watch_parser.add_argument(
        "--reset-state",
        action="store_true",
        help="清除本地监控状态后重新核对所有目标",
    )
    web_parser = subparsers.add_parser("web", help="启动本地网页控制台")
    web_parser.add_argument("--port", type=int, default=8765, help="本地端口（默认: 8765）")
    web_parser.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")

    token_parser = subparsers.add_parser("token", help="管理员生成注册令牌")
    token_parser.add_argument("--note", default="", help="令牌备注（如发放对象）")
    token_parser.add_argument(
        "--expires-days",
        type=float,
        default=0,
        help="令牌有效天数（0 = 永不过期，默认: 0）",
    )
    token_parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="一次生成的令牌数量（默认: 1）",
    )

    admin_parser = subparsers.add_parser("admin", help="管理员账号管理")
    admin_parser.add_argument(
        "--promote",
        default="",
        help="将指定用户名的用户提升为管理员",
    )
    admin_parser.add_argument(
        "--demote",
        default="",
        help="取消指定用户名的管理员身份",
    )
    return parser


def _password(config, store: CredentialStore) -> str:
    value = store.get(config.account)
    if value:
        return value
    value = getpass.getpass("教务系统密码（将保存到 macOS 钥匙串，不写入配置）: ")
    if not value:
        raise SyuError("密码不能为空")
    store.set(config.account, value)
    return value


def _new_authenticated_client(config, password: str):
    client = QiangzhiClient(config.base_url, verify_tls=config.verify_tls)
    solver = CaptchaSolver()
    log("正在登录教务系统（验证码使用本地 OCR）")
    client.login(
        config.account,
        password,
        solver,
        max_ocr_attempts=config.poll.max_captcha_attempts,
    )
    log("登录成功")
    selection_round = client.choose_round(config.round_id)
    client.enter_round(selection_round.round_id)
    log("已进入选课轮次: {} ({})".format(selection_round.name, selection_round.round_id))
    return client, solver, selection_round


def command_init(path: Path) -> int:
    write_template(path)
    print("已创建配置模板: {}".format(path.resolve()))
    print("请填写 account；运行 list 后，再从 Excel 复制 targets 的三项匹配字段。")
    return 0


def command_set_password(path: Path) -> int:
    config = load_config(path)
    config.validate()
    value = getpass.getpass("请输入教务系统密码: ")
    if not value:
        raise SyuError("密码不能为空")
    CredentialStore().set(config.account, value)
    print("密码已保存到 macOS 钥匙串。")
    return 0


def command_clear_password(path: Path) -> int:
    config = load_config(path)
    config.validate()
    deleted = CredentialStore().delete(config.account)
    print("已删除钥匙串密码。" if deleted else "钥匙串中没有可删除的密码。")
    return 0


def command_list(path: Path, output: Optional[Path], json_path: Optional[Path]) -> int:
    config = load_config(path)
    config.validate()
    password = _password(config, CredentialStore())
    client = None
    try:
        client, _solver, _round = _new_authenticated_client(config, password)
        log("正在抓取全部公选课并自动翻页")
        courses = client.fetch_courses(page_size=200)
        destination = output or Path(config.output)
        saved = export_excel(courses, destination)
        print("已导出 {} 个教学班: {}".format(len(courses), saved))
        if json_path:
            raw_saved = export_json(courses, json_path)
            print("原始 JSON: {}".format(raw_saved))
        return 0
    finally:
        if client is not None:
            client.close()


def _confirm_watch(config) -> None:
    print("\n即将自动监控并提交以下课程：")
    for index, target in enumerate(config.targets, start=1):
        print("  {}. {} / {} / {}".format(index, target.course_code, target.teacher, target.schedule))
    print("截止时间: {} ({})".format(config.deadline.strftime("%Y-%m-%d %H:%M:%S"), config.timezone))
    answer = input("确认以上信息准确，请输入 YES: ").strip()
    if answer != "YES":
        raise SyuError("已取消，未发送任何选课请求")


def command_watch(path: Path, yes: bool, dry_run: bool, reset_state: bool) -> int:
    config = load_config(path)
    config.validate(require_targets=True)
    if not yes and not dry_run:
        _confirm_watch(config)
    password = _password(config, CredentialStore())
    client = None
    state_path = path.resolve().with_name(".syu-electives-state.json")
    if reset_state and state_path.exists():
        state_path.unlink()
        print("已清除本地监控状态: {}".format(state_path))
    try:
        client, solver, selection_round = _new_authenticated_client(config, password)
        monitor = CourseMonitor(
            client=client,
            config=config,
            solver=solver,
            account=config.account,
            password=password,
            round_id=selection_round.round_id,
            state_path=state_path,
        )
        runtimes = monitor.prepare()
        if dry_run:
            print("dry-run 完成：已精确匹配全部目标，没有提交选课请求。")
            return 0
        notify("公选课监控已启动", "共 {} 门，截止 {}".format(len(runtimes), config.deadline_text), sound=False)
        return monitor.run(runtimes)
    finally:
        if client is not None:
            client.close()


def command_web(port: int, no_open: bool) -> int:
    if port < 1024 or port > 65535:
        raise SyuError("端口必须在 1024 到 65535 之间")
    try:
        import uvicorn
    except ImportError as exc:
        raise SyuError("缺少网页依赖，请重新安装项目") from exc
    url = "http://127.0.0.1:{}/".format(port)
    if not no_open:
        def open_later():
            time.sleep(0.8)
            webbrowser.open(url)

        threading.Thread(target=open_later, daemon=True).start()
    print("课巡控制台已启动: {}".format(url))
    uvicorn.run(
        "syu_electives.webapp:create_app",
        factory=True,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    return 0


def command_token(note: str, expires_days: float, count: int) -> int:
    from .database import DashboardDatabase

    if count < 1 or count > 50:
        raise SyuError("生成数量必须在 1 到 50 之间")
    db = DashboardDatabase()
    expires_at = ""
    if expires_days > 0:
        from datetime import datetime, timedelta
        tz = datetime.now().astimezone()
        expires_at = (tz + timedelta(days=expires_days)).isoformat(timespec="seconds")
    print("正在生成 {} 个注册令牌：".format(count))
    for _ in range(count):
        row = db.create_registration_token(note=note, expires_at=expires_at)
        token = row["token"]
        expiry_hint = "（永久）" if not expires_at else "（到期: {}）".format(expires_at)
        note_hint = "  备注: {}".format(note) if note else ""
        print("  {}{}{}".format(token, expiry_hint, note_hint))
    print("请将以上令牌发放给需要注册的用户。")
    return 0


def command_admin(promote: str, demote: str) -> int:
    from .database import DashboardDatabase

    if not promote and not demote:
        print("用法：python3 -m syu_electives admin --promote 用户名")
        return 1
    db = DashboardDatabase()
    if promote:
        user = db.get_user_by_username(promote)
        if user is None:
            raise SyuError("用户不存在: {}".format(promote))
        db.set_user_admin(int(user["id"]), True)
        print("已将 {} 提升为管理员。".format(promote))
    if demote:
        user = db.get_user_by_username(demote)
        if user is None:
            raise SyuError("用户不存在: {}".format(demote))
        db.set_user_admin(int(user["id"]), False)
        print("已取消 {} 的管理员身份。".format(demote))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            return command_init(args.config)
        if args.command == "set-password":
            return command_set_password(args.config)
        if args.command == "clear-password":
            return command_clear_password(args.config)
        if args.command == "list":
            return command_list(args.config, args.output, args.json)
        if args.command == "watch":
            return command_watch(args.config, args.yes, args.dry_run, args.reset_state)
        if args.command == "web":
            return command_web(args.port, args.no_open)
        if args.command == "token":
            return command_token(args.note, args.expires_days, args.count)
        if args.command == "admin":
            return command_admin(args.promote, args.demote)
        parser.error("未知命令")
        return 2
    except KeyboardInterrupt:
        print("\n已由用户停止。", file=sys.stderr)
        return 130
    except SyuError as exc:
        print("错误: {}".format(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
