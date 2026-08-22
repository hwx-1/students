"""课程令牌：Ed25519 离线签名凭据。

管理员持有私钥铸造令牌；学生版内置公钥验签，全程无需联网。
令牌格式：``SYUC1.<payload>.<signature>``，后两段为 base64url（无填充）。
payload 为 JSON::

    {"v": 1, "sid": "绑定学号", "courses": 1, "exp": "YYYY-MM-DD", "nonce": "..."}

安全边界（与产品共识一致）：防伪造、防转借；不防本机逆向改库，
那是熟人圈人情问题，不是密码学问题。
"""
from __future__ import annotations

import base64
import binascii
import json
import secrets
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Tuple

TOKEN_PREFIX = "SYUC1"
MAX_COURSES_PER_TOKEN = 20

# 学生版内置验签公钥（随安装包分发；私钥由管理员离线保管，绝不进包）
PUBLIC_KEY_PATH = Path(__file__).resolve().parent / "assets" / "token_public_key.pem"

# 管理员私钥的默认查找位置（也可用环境变量 SYU_TOKEN_PRIVATE_KEY 指定）
DEFAULT_PRIVATE_KEY_PATH = Path.home() / ".syu-electives" / "keys" / "token_private_key.pem"


class TokenError(ValueError):
    """课程令牌无效。"""


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


def generate_keypair() -> Tuple[str, str]:
    """生成 Ed25519 密钥对，返回 (私钥 PEM, 公钥 PEM)。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    private_key = Ed25519PrivateKey.generate()
    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("ascii")
    return private_pem, public_pem


def mint_token(
    private_pem: str,
    student_id: str,
    courses: int = 1,
    expires: str = "",
) -> str:
    """用管理员私钥铸造一张绑定学号的课程令牌。"""
    from cryptography.hazmat.primitives import serialization

    sid = str(student_id or "").strip()
    if not sid:
        raise TokenError("铸造令牌必须绑定学号")
    count = int(courses)
    if count < 1 or count > MAX_COURSES_PER_TOKEN:
        raise TokenError("课次数量需在 1-{} 之间".format(MAX_COURSES_PER_TOKEN))
    exp = str(expires or "").strip()
    if exp:
        try:
            date.fromisoformat(exp)
        except ValueError:
            raise TokenError("有效期格式应为 YYYY-MM-DD")
    payload = {
        "v": 1,
        "sid": sid,
        "courses": count,
        "exp": exp,
        "nonce": secrets.token_hex(8),
    }
    payload_segment = _b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    private_key = serialization.load_pem_private_key(
        private_pem.encode("ascii"), password=None
    )
    signature = private_key.sign(payload_segment.encode("ascii"))
    return "{}.{}.{}".format(TOKEN_PREFIX, payload_segment, _b64encode(signature))


def verify_token(public_pem: str, token: str) -> Dict[str, Any]:
    """验签并解析课程令牌，返回 payload；无效时抛出 TokenError。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization

    text = str(token or "").strip()
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        raise TokenError("课程令牌格式不正确")
    payload_segment, signature_segment = parts[1], parts[2]
    try:
        payload = json.loads(_b64decode(payload_segment).decode("utf-8"))
        signature = _b64decode(signature_segment)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise TokenError("课程令牌无法解析")
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise TokenError("课程令牌版本不受支持")
    if not str(public_pem or "").strip():
        raise TokenError("此安装包未内置验签公钥，请联系管理员")
    try:
        public_key = serialization.load_pem_public_key(public_pem.encode("ascii"))
    except ValueError:
        raise TokenError("内置验签公钥损坏，请联系管理员")
    try:
        public_key.verify(signature, payload_segment.encode("ascii"))
    except InvalidSignature:
        raise TokenError("课程令牌签名无效")
    sid = str(payload.get("sid") or "").strip()
    if not sid:
        raise TokenError("课程令牌缺少绑定学号")
    courses = payload.get("courses")
    if not isinstance(courses, int) or isinstance(courses, bool) or courses < 1:
        raise TokenError("课程令牌课次数量无效")
    exp = str(payload.get("exp") or "").strip()
    if exp:
        try:
            expires_on = date.fromisoformat(exp)
        except ValueError:
            raise TokenError("课程令牌有效期无法解析")
        if expires_on < datetime.now().astimezone().date():
            raise TokenError("课程令牌已过期")
    nonce = str(payload.get("nonce") or "").strip()
    if not nonce:
        raise TokenError("课程令牌缺少随机标识")
    return {"sid": sid, "courses": courses, "exp": exp, "nonce": nonce}


def load_embedded_public_key() -> str:
    """读取随包分发的验签公钥；缺失时返回空串（由调用方报错）。"""
    try:
        return PUBLIC_KEY_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
