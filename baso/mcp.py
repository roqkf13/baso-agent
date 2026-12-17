"""게임 MCP 서버 클라이언트 — 표준 라이브러리만 쓴다.

- 읽기 호출은 5xx · 연결 실패 때 기다렸다 다시 보낸다(retry_delays).
- 바꾸는 호출(mutating=True)은 다시 보내지 않는다: 서버에서 이미 됐을 수 있어 두 번 사거나 지을 수 있다.
- 토큰은 헤더에만 싣고, 예외 메시지에는 절대 넣지 않는다.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

URL = "https://cap.bluestar.games/mcp"
PROTOCOL = "2025-06-18"
USER_AGENT = "baso-agent/0.1"  # 없으면 Cloudflare 가 파이썬 기본 User-Agent 를 막는다(error 1010)

Post = Callable[[str, bytes, dict, float], tuple]


class AuthError(Exception):
    """401 · 403 — 토큰이 틀렸거나 폐기됐다. 다시 보내도 소용없다."""


class ServerUnavailable(Exception):
    """읽기 호출의 5xx · 연결 실패가 재시도 뒤에도 계속된다."""


class ResultUnknown(Exception):
    """바꾸는 호출 중 5xx · 시간 초과 — 서버에서 됐는지 모른다. 다음에 상태를 다시 읽는다."""


class ToolError(Exception):
    """도구가 거절했다(isError) — 행동력 부족, 잘못된 인자 등."""

    def __init__(self, tool: str, message: str):
        super().__init__(f"{tool}: {message}")
        self.tool = tool
        self.message = message


class _SessionGone(Exception):
    pass


def _default_env_files() -> list[Path]:
    here = Path(__file__).resolve().parent.parent
    return [here / ".env", here.parent / ".env"]


def load_token(environ: Mapping[str, str] = os.environ, env_files: Sequence[Path] | None = None,
               name: str = "BASO_MCP_TOKEN") -> str:
    if environ.get(name, "").strip():
        return environ[name].strip()
    for env in env_files if env_files is not None else _default_env_files():
        if env.exists():
            for line in env.read_text().splitlines():
                if line.startswith(f"{name}="):
                    value = line.split("=", 1)[1].strip()
                    if value:
                        return value
    raise SystemExit(f"{name} 이 없습니다(환경변수 또는 .env)")


def _urllib_post(url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read() or b""


class McpClient:
    def __init__(self, token: str, *, url: str = URL, post: Post | None = None,
                 sleep: Callable[[float], None] = time.sleep, retry_delays: Sequence[float] = (5, 15, 45),
                 timeout: float = 90):   # wait_for_next_day 가 서버에서 최대 약 59초 붙잡는다(실측)
        self._token = token
        self._url = url
        self._post = post or _urllib_post
        self._sleep = sleep
        self._delays = tuple(retry_delays)
        self._timeout = timeout
        self._session: str | None = None
        self._id = 0

    # ---- 바깥에 보이는 것 -------------------------------------------------
    def call(self, tool: str, args: dict | None = None, *, mutating: bool = False) -> Any:
        params = {"name": tool, "arguments": args or {}}
        retries = 0
        reopened = False
        while True:
            calling = False  # 세션 열기 단계의 실패는 도구를 아직 안 불렀으니 바꾸는 호출이어도 다시 보내도 된다
            try:
                if self._session is None:
                    self._open()
                calling = True
                return self._unwrap(tool, self._rpc("tools/call", params))
            except _SessionGone:
                if reopened:
                    raise ServerUnavailable(f"{tool}: 세션을 다시 열어도 404") from None
                reopened = True
                self._session = None
            except _Transient as e:
                if mutating and calling:
                    raise ResultUnknown(f"{tool}: {e.why} — 서버에서 됐는지 모름") from None
                if retries >= len(self._delays):
                    raise ServerUnavailable(f"{tool}: {e.why} — {retries + 1}번 시도") from None
                self._session = None if not calling else self._session
                self._sleep(self._delays[retries])
                retries += 1

    # ---- 안쪽 -------------------------------------------------------------
    def _open(self) -> None:
        self._session = None
        self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                 "clientInfo": {"name": "baso-agent", "version": "0.1"}})
        self._rpc("notifications/initialized", notify=True)

    def _headers(self) -> dict:
        h = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL,
             "User-Agent": USER_AGENT}
        if self._session:
            h["Mcp-Session-Id"] = self._session
        return h

    def _rpc(self, method: str, params: dict | None = None, notify: bool = False) -> Any:
        body: dict = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._id += 1
            body["id"] = self._id
        try:
            status, headers, raw = self._post(self._url, json.dumps(body).encode(), self._headers(), self._timeout)
        except OSError as e:  # URLError · TimeoutError · 연결 끊김
            raise _Transient(f"연결 실패({type(e).__name__})") from None
        headers = {k.lower(): v for k, v in headers.items()}
        if status in (401, 403):
            raise AuthError(f"{method}: HTTP {status} — 토큰이 틀렸거나 폐기됨")
        if status == 404 and method != "initialize":
            raise _SessionGone()
        if status >= 500 or status == 429:
            raise _Transient(f"HTTP {status}")
        if status >= 400:
            raise ServerUnavailable(f"{method}: HTTP {status}")
        if headers.get("mcp-session-id"):
            self._session = headers["mcp-session-id"]
        if notify:
            return None
        text = raw.decode("utf-8", "replace")
        if "text/event-stream" in headers.get("content-type", ""):
            msgs = [json.loads(line[5:].strip()) for line in text.splitlines() if line.startswith("data:")]
            msg = next((m for m in msgs if m.get("id") == body["id"]), msgs[-1] if msgs else {})
        else:
            msg = json.loads(text) if text.strip() else {}
        if "error" in msg:
            raise ToolError(params.get("name", method) if params else method,
                            str(msg["error"].get("message", msg["error"])))
        return msg.get("result", {})

    @staticmethod
    def _unwrap(tool: str, result: dict) -> Any:
        text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type", "text") == "text")
        if result.get("isError"):
            raise ToolError(tool, text[:500])
        try:
            return json.loads(text)
        except ValueError:
            return text


class _Transient(Exception):
    def __init__(self, why: str):
        super().__init__(why)
        self.why = why
