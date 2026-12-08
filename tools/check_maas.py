from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from backend.config import settings


def main() -> int:
    print(f"MAAS_BASE_URL    : {settings.MAAS_BASE_URL}")
    print(f"MAAS_MODEL       : {settings.MAAS_MODEL}")
    print(f"MAAS_VISION_MODEL: {settings.MAAS_VISION_MODEL}")
    print(f"MAAS_API_KEY     : {'<configured, len=' + str(len(settings.MAAS_API_KEY)) + '>' if settings.MAAS_API_KEY else '<EMPTY>'}")

    if not settings.maas_enabled:
        print("\n[FAIL] MAAS_API_KEY 为空，请先在 chipswap-ai/.env 中填入华为云 ModelArts Studio MaaS API Key。")
        return 1

    headers = {
        "Authorization": f"Bearer {settings.MAAS_API_KEY}",
        "Content-Type": "application/json",
    }

    # 1. 测试文本模型连通性
    print("\n--- 1. 测试文本模型 (Chat Completions) ---")
    t0 = time.perf_counter()
    try:
        r = httpx.post(
            f"{settings.MAAS_BASE_URL}/chat/completions",
            headers=headers,
            json={
                "model": settings.MAAS_MODEL,
                "messages": [{"role": "user", "content": "请仅回复 JSON: {\"ok\": true, \"candidates\": [\"BL1117-33CX\"]}"}],
                "temperature": 0.1,
                "max_tokens": 60,
            },
            timeout=25.0,
        )
        dt = (time.perf_counter() - t0) * 1000
        print(f"HTTP {r.status_code} ({dt:.0f}ms)")
        if r.status_code != 200:
            print("ERROR:", r.text[:400])
            return 2
        content = r.json()["choices"][0]["message"]["content"]
        print("REPLY:", content.strip()[:200])
    except Exception as exc:
        print(f"[FAIL] 文本模型请求异常: {type(exc).__name__}: {exc}")
        return 2

    # 2. 测试视觉模型连通性（若已配置）
    if settings.MAAS_VISION_MODEL:
        print("\n--- 2. 测试视觉模型 (Multimodal Vision) ---")
        # 1x1 合法 PNG
        tiny_png_b64 = base64.b64encode(
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
            b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xff\xff?\x00\x05\xfe\x02\xfeA\xe2&\x05\x00\x00\x00\x00IEND\xaeB`\x82"
        ).decode("ascii")
        t1 = time.perf_counter()
        try:
            r2 = httpx.post(
                f"{settings.MAAS_BASE_URL}/chat/completions",
                headers=headers,
                json={
                    "model": settings.MAAS_VISION_MODEL,
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Reply OK only."},
                                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{tiny_png_b64}"}},
                            ],
                        }
                    ],
                    "max_tokens": 20,
                },
                timeout=30.0,
            )
            dt2 = (time.perf_counter() - t1) * 1000
            print(f"HTTP {r2.status_code} ({dt2:.0f}ms)")
            if r2.status_code == 200:
                print("REPLY:", r2.json()["choices"][0]["message"]["content"].strip()[:120])
            else:
                print("WARN (视觉模型未开通或模型名不匹配，不影响文本模型):", r2.text[:300])
        except Exception as exc:
            print(f"WARN (视觉模型请求异常): {type(exc).__name__}: {exc}")

    print("\n[PASS] 华为云 MaaS 服务连通性验证通过！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
