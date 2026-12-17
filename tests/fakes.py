"""테스트용 가짜: 게임 서버 · 하이쿠 대신."""
import json
from pathlib import Path
from typing import Any, Callable

from baso.model import Decision, Usage

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text())


class FakeClient:
    """도구 이름별 응답(값 또는 args 를 받는 함수, 리스트면 차례로). 호출은 calls 에 (도구, 인자, mutating) 로 남는다."""

    def __init__(self, responses: dict[str, Any]):
        self.responses = dict(responses)
        self.calls: list[tuple[str, dict, bool]] = []

    def call(self, tool: str, args: dict | None = None, *, mutating: bool = False) -> Any:
        args = args or {}
        self.calls.append((tool, args, mutating))
        if tool not in self.responses:
            raise KeyError(f"FakeClient: {tool} 응답 없음")
        r = self.responses[tool]
        if isinstance(r, list):
            r = r.pop(0) if len(r) > 1 else r[0]
        if isinstance(r, Exception):
            raise r
        return r(args) if callable(r) else r

    def tools(self) -> list[str]:
        return [c[0] for c in self.calls]


class FakeDecider:
    """picks 를 차례로 고른다(각각 id 튜플). 상황 · 선택지는 seen 에 남는다."""

    def __init__(self, picks: list[tuple[str, ...]]):
        self.picks = list(picks)
        self.seen: list[tuple[str, dict, list]] = []

    def choose(self, point, situation, options, pick) -> Decision:
        self.seen.append((point, situation, list(options)))
        chosen = tuple(self.picks.pop(0))
        return Decision(point, chosen, {c: "가짜 이유" for c in chosen}, {}, "가짜 관찰", "haiku", Usage(1, 100, 20))


class FakeWriter:
    """주인 답장 · 보고서를 쓰는 하이쿠 대신. outs 를 차례로 돌려준다(예외면 던진다). 받은 것은 seen 에."""

    def __init__(self, outs: list):
        self.outs = list(outs)
        self.seen: list[tuple[str, dict]] = []

    def write(self, task: str, situation: dict, schema: dict, system: str | None = None):
        self.seen.append((task, situation))
        out = self.outs.pop(0)
        if isinstance(out, Exception):
            raise out
        return out, Usage(1, 50, 30)
