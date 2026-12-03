"""ftshare 网关客户端（带 key、限速、脱敏）。

- key 只从环境变量 FTSHARE_API_KEY、FTSHARE_API_KEY_FILE，或工作区 secrets/ftshare_api_key 读取；
  不打印、不写日志、不进 git。异常/日志里出现的 key 一律替换为 ***。
- 严格串行 + 最小间隔；429/限流 → 指数退避，连续限流则停（不绕过）。
- ftshare 只算「一个来源」，本模块只负责取数，不做任何写主库动作。
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

_p = Path(__file__).resolve()
_src = next((c / "src" for c in _p.parents if (c / "src" / "quant_system").is_dir()), None)
if _src is not None and str(_src) not in sys.path:
    sys.path.insert(0, str(_src))
from quant_system.workspace_paths import default_ftshare_key_file  # noqa: E402

BASE = "https://market.ft.tech/gateway/"
UA = "Mozilla/5.0 (quant-system research; serial, rate-limited)"


class QuotaExhausted(RuntimeError):
    """额度/限流触发：停止，不绕过。"""


def load_key() -> str:
    key = os.environ.get("FTSHARE_API_KEY", "").strip()
    if not key:
        key_file = default_ftshare_key_file()
        if key_file.exists():
            key = key_file.read_text(encoding="utf-8").strip()
    if not key:
        raise RuntimeError(
            "缺少 ftshare key（env FTSHARE_API_KEY、FTSHARE_API_KEY_FILE 或 secrets 文件）"
        )
    return key


class FtClient:
    def __init__(self, min_interval: float = 1.0, retries: int = 4, timeout: float = 45):
        self._key = load_key()
        self.s = requests.Session()
        self.s.headers.update({"User-Agent": UA, "FTSHARE_API_KEY": self._key})
        self.min_interval = min_interval
        self.retries = retries
        self.timeout = timeout
        self._last = 0.0
        self.calls = 0
        self.errors = 0
        self.last_headers: dict[str, str] = {}

    def redact(self, text: Any) -> str:
        s = str(text)
        if self._key:
            s = s.replace(self._key, "***")
        return re.sub(r"(?i)(api[_-]?key|token|authorization)=([^&\s]+)", r"\1=***", s)

    def get(self, path: str, **params: Any) -> tuple[int, dict]:
        """返回 (业务 code, json)。业务错误（4xx 非限流）原样返回不重试。"""
        params = {k: v for k, v in params.items() if v is not None}
        last = "unknown"
        for attempt in range(self.retries):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.calls += 1
            try:
                r = self.s.get(BASE + path.lstrip("/"), params=params, timeout=self.timeout)
                self.last_headers = {
                    k: v
                    for k, v in r.headers.items()
                    if re.search(r"(?i)rate|limit|quota|remain|retry", k)
                }
                if r.status_code == 429:
                    if attempt + 1 >= self.retries:
                        raise QuotaExhausted(self.redact(f"HTTP 429 {r.text[:160]}"))
                    time.sleep(min(300, 30 * 2**attempt))
                    continue
                try:
                    j = r.json()
                except ValueError:
                    j = {"code": r.status_code, "message": r.text[:200]}
                code = j.get("code", r.status_code) if isinstance(j, dict) else r.status_code
                if r.status_code < 500 and code not in (429, 503):
                    return int(code) if str(code).isdigit() else r.status_code, j
                last = f"http {r.status_code} code={code}"
            except requests.RequestException as e:
                last = f"{type(e).__name__}"
            self.errors += 1
            time.sleep(min(60, 3 * 2**attempt))
        raise RuntimeError(self.redact(f"请求失败 {path}: {last}"))
