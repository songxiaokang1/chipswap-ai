from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

from backend.config import settings

try:
    import redis  # type: ignore
except ImportError:
    redis = None

CACHE_NAMESPACE = "chipswap:v2_1:"


def compute_digest(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def make_pair_cache_key(rule_version: str, orig_digest: str, cand_digest: str, sub_digest: str) -> str:
    """包含规则版本号 + 双方规格/引脚内容哈希 + 归一化工况哈希，任何数据库修改自动失效无需手工清缓存"""
    return f"{CACHE_NAMESPACE}pair:{rule_version}:{orig_digest}:{cand_digest}:{sub_digest}"


class CacheManager:
    """华为云 Redis 适配层（移除危险的 FLUSHDB，改用应用命名空间前缀清理 + 内容指纹自动失效）"""

    def __init__(self, max_memory_items: int = 512) -> None:
        self._client = None
        self._backend = "memory-fallback"
        self._memory: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._max_items = max_memory_items
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

        if settings.REDIS_URL and redis is not None:
            try:
                client = redis.from_url(settings.REDIS_URL, decode_responses=True, socket_connect_timeout=2)
                client.ping()
                self._client = client
                self._backend = "huaweicloud-redis"
            except Exception:
                self._client = None
                self._backend = "memory-fallback"

    @property
    def backend(self) -> str:
        return self._backend

    def get_json(self, key: str) -> Optional[Any]:
        full_key = key if key.startswith(CACHE_NAMESPACE) else f"{CACHE_NAMESPACE}{key}"
        if self._client is not None:
            raw = self._client.get(full_key)
            with self._lock:
                if raw is not None:
                    self.hits += 1
                    return json.loads(raw)
                self.misses += 1
            return None

        with self._lock:
            item = self._memory.get(full_key)
            if item is not None:
                expire_at, raw = item
                if expire_at > time.time():
                    self._memory.move_to_end(full_key)
                    self.hits += 1
                    return json.loads(raw)
                del self._memory[full_key]
            self.misses += 1
        return None

    def set_json(self, key: str, value: Any, ttl_seconds: int = 600) -> None:
        full_key = key if key.startswith(CACHE_NAMESPACE) else f"{CACHE_NAMESPACE}{key}"
        raw = json.dumps(value, ensure_ascii=False)
        if self._client is not None:
            self._client.setex(full_key, ttl_seconds, raw)
            return

        with self._lock:
            self._memory[full_key] = (time.time() + ttl_seconds, raw)
            self._memory.move_to_end(full_key)
            while len(self._memory) > self._max_items:
                self._memory.popitem(last=False)

    def clear(self) -> None:
        """安全清理：仅删除 chipswap 命名空间下的键，严禁调用 FLUSHDB 误伤共享 Redis"""
        if self._client is not None:
            keys = list(self._client.scan_iter(match=f"{CACHE_NAMESPACE}*"))
            if keys:
                self._client.delete(*keys)
        else:
            with self._lock:
                self._memory.clear()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            hits = self.hits
            misses = self.misses
        total = hits + misses
        return {
            "backend": self._backend,
            "hits": hits,
            "misses": misses,
            "hit_rate_pct": round((hits / total) * 100, 1) if total else 0.0,
        }


cache = CacheManager()
