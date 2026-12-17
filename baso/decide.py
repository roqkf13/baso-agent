"""결정 한 번: 하이쿠가 고르고, 코드가 검증하고, 안 되면 규칙 기본값."""
from __future__ import annotations

from typing import Protocol, Sequence

from baso.llm import LlmFailed
from baso.model import Decision, Option, Usage


class Decider(Protocol):
    def choose(self, point: str, situation: dict, options: Sequence[Option], pick: str) -> Decision: ...


def rule_default(point: str, options: Sequence[Option], pick: str, why: str, usage: Usage = Usage()) -> Decision:
    """one: 첫 비-hold(없으면 hold) — 선택지는 코드가 좋은 순으로 만든다. any: 비-hold 전부.
    data 에 「하이쿠만」이 있는 선택지(되돌리기 어려운 것 — 임금 낮추기 등)는 규칙 기본값이 고르지 않는다."""
    real = [o for o in options if o.id != "hold" and not o.data.get("하이쿠만")]
    if pick == "one":
        picked = real[:1] or [o for o in options if o.id == "hold"][:1]
    else:
        picked = real
    chosen = tuple(o.id for o in picked)
    rejected = {o.id: "규칙 기본값에서 고르지 않음" for o in options if o.id not in chosen}
    return Decision(point, chosen, {o.id: o.summary for o in picked}, rejected, "", f"rule: {why}", usage)


def _invalid(d: Decision, options: Sequence[Option], pick: str) -> str | None:
    ids = {o.id for o in options}
    unknown = [c for c in d.chosen if c not in ids]
    if unknown:
        return f"선택지에 없는 id {unknown}"
    if len(set(d.chosen)) != len(d.chosen):
        return f"같은 id 를 두 번 {list(d.chosen)}"
    if pick == "one" and len(d.chosen) != 1:
        return f"하나를 골라야 하는데 {len(d.chosen)}개"
    if pick == "any" and "hold" in d.chosen:
        return "여럿 고르기에서 hold 를 골랐다"
    return None


def decide(decider: Decider | None, point: str, situation: dict, options: Sequence[Option], pick: str) -> Decision:
    if decider is None:
        return rule_default(point, options, pick, "하이쿠 없음(CLAUDE_API_KEY 없음)")
    try:
        d = decider.choose(point, situation, options, pick)
    except LlmFailed as e:
        return rule_default(point, options, pick, f"하이쿠 실패 — {e.why}", e.usage)
    except Exception as e:  # 결정 하나가 실패해도 실행은 계속한다
        return rule_default(point, options, pick, f"하이쿠 실패 — {type(e).__name__}")
    bad = _invalid(d, options, pick)
    if bad:
        return rule_default(point, options, pick, f"하이쿠 답 거부 — {bad}", d.usage)
    return d
