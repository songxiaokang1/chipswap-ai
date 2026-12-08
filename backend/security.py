from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from fastapi import HTTPException, Request, Response, UploadFile

from backend.config import settings

SESSION_COOKIE_NAME = "chipswap_sid"
FORMULA_TRIGGER_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


@dataclass
class Actor:
    actor_id: Optional[str]  # 已认证会话 ID 或工程师标识；纯匿名无有效会话时为 None
    is_engineer: bool


def _sign_sid(sid: str) -> str:
    mac = hmac.new(settings.SESSION_SECRET.encode("utf-8"), sid.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return f"{sid}.{mac}"


def _verify_signed_sid(cookie_val: str | None) -> Optional[str]:
    if not cookie_val or "." not in cookie_val:
        return None
    parts = cookie_val.split(".", 1)
    if len(parts) != 2 or not parts[0]:
        return None
    expected = _sign_sid(parts[0])
    if hmac.compare_digest(cookie_val, expected):
        return parts[0]
    return None


def is_valid_engineer_key(provided: str | None) -> bool:
    if not provided or not settings.ENGINEER_API_KEY:
        return False
    return hmac.compare_digest(provided.strip(), settings.ENGINEER_API_KEY)


def get_current_actor(request: Request) -> Actor:
    """解析当前请求身份：校验签名 HttpOnly 会话 Cookie 与 X-Engineer-Key"""
    eng_header = request.headers.get("X-Engineer-Key")
    is_eng = is_valid_engineer_key(eng_header)
    sid = _verify_signed_sid(request.cookies.get(SESSION_COOKIE_NAME))
    if is_eng:
        return Actor(actor_id=sid or "engineer_admin", is_engineer=True)
    return Actor(actor_id=sid, is_engineer=False)


def ensure_session_actor(request: Request, response: Response) -> Actor:
    """用于创建 BOM 审查记录的接口：若尚无合法会话则自动颁发 HttpOnly 签名 Cookie，确保每份报告均有明确归属者"""
    actor = get_current_actor(request)
    if actor.actor_id:
        return actor
    new_sid = f"usr_{secrets.token_urlsafe(16)}"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=_sign_sid(new_sid),
        httponly=True,
        samesite="lax",
        secure=settings.COOKIE_SECURE,
        max_age=7 * 24 * 3600,
    )
    return Actor(actor_id=new_sid, is_engineer=actor.is_engineer)


def require_engineer(request: Request) -> Actor:
    """强制工程师/管理员权限依赖（保护器件入库与核验激活等敏感写操作）"""
    actor = get_current_actor(request)
    if not actor.is_engineer:
        raise HTTPException(
            status_code=401,
            detail="需要工程师权限（请在请求头 X-Engineer-Key 中提供有效口令）",
        )
    return actor


def sanitize_excel_text(value: object) -> str:
    """防止 Excel 公式注入（CSV/XLSX Formula Injection）：对以 =/+/-/@/Tab/CR 开头的外部文本前置单引号"""
    text = "" if value is None else str(value)
    if text and text[0] in FORMULA_TRIGGER_PREFIXES:
        return "'" + text
    return text


async def read_upload_limited(upload: UploadFile, max_bytes: int, label: str = "文件") -> bytes:
    """分块流式读取上传文件，超过硬上限立即中断并返回 413，防止大文件打爆内存"""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 64 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"{label}体积超过限制（最大允许 {round(max_bytes / (1024 * 1024), 1)} MB）",
            )
        chunks.append(chunk)
    return b"".join(chunks)


class SlidingWindowRateLimiter:
    """轻量内存滑动窗口速率限制器（防匿名滥用 CPU/DB/MaaS 配额）"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check(self, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._buckets.get(key)
            if q is None:
                q = deque()
                self._buckets[key] = q
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


rate_limiter = SlidingWindowRateLimiter()


def enforce_rate_limit(request: Request, bucket: str, limit_per_min: int) -> None:
    actor = get_current_actor(request)
    if actor.is_engineer:
        return
    client_host = (request.client.host if request.client else "") or "unknown"
    client_id = actor.actor_id or client_host
    if not rate_limiter.check(f"{bucket}:{client_id}", limit_per_min, 60.0):
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁（{bucket} 限制 {limit_per_min} 次/分钟），请稍后再试",
        )
