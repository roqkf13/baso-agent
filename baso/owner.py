"""주인(사람)에게 올리는 운영 보고.

가이드(guide://quickstart 「운영 원칙」 · server instructions): 무엇을 왜 했는지 기록하고 주인에게 보고한다.
한 번의 실행 기록(결정 · 행동 · 하루 요약)에서 그대로 만든다 — 하이쿠를 다시 부르지 않고, 기록에 없는 말을 지어내지 않는다.
"""
from __future__ import annotations

import json
import re

MAX_ROWS = 40          # 표 한 개 행 수 — 보고서가 읽히는 길이로
MAX_SUMMARY = 2000     # submit_report 한도
MAX_ACTIONS = 4000


def _done(r: dict) -> bool:
    """실제로 게임을 바꾼 행동(시험 모드 · 거절 · 오류 제외)."""
    return r.get("kind") == "action" and not r.get("dry_run") and not r.get("error")


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _result_number(r: dict, key: str) -> float | None:
    """기록의 result 는 응답 앞부분을 자른 JSON 문자열이다(runner._brief) — 통째로 못 읽으면 그 키만 찾는다."""
    res = r.get("result")
    if isinstance(res, dict):
        v = res.get(key)
        return float(v) if isinstance(v, (int, float)) else None
    m = re.search(rf'"{key}":\s*(-?[0-9.]+)', res or "")
    return float(m.group(1)) if m else None


def _action_line(r: dict) -> str:
    a = r.get("args") or {}
    t = r["tool"]
    if t == "buy_land":
        price = _result_number(r, "price")
        return f"땅 매입 ({a.get('x')},{a.get('y')})" + (f" ${price:,.0f}" if price is not None else "")
    if t == "build":
        return f"건설 ({a.get('x')},{a.get('y')}) {a.get('kind') or a.get('type')} {a.get('size', '')}".rstrip()
    if t == "survey_block":
        return f"블록 조사 {a.get('block')}"
    if t == "configure_building":
        what = []
        if "crewTarget" in a:
            what.append(f"직원 목표 {a['crewTarget']}명")
        if "items" in a:
            what.append("품목 · 값 " + ", ".join(f"{i['item']} ${i['price']}" for i in a["items"]) if a["items"] else "품목 · 값")
        if "wageLevel" in a:
            what.append(f"임금 수준 {a['wageLevel']}")
        if "autoBuy" in a:
            what.append(f"자동 매입 {'켬' if a['autoBuy'] else '끔'}")
        return f"건물 {a.get('buildingId')} 설정: " + " · ".join(what)
    return f"{t} {json.dumps(a, ensure_ascii=False)}"


def run_report(records: list[dict], cash_before: float | None = None) -> dict | None:
    """이번 실행의 기록으로 submit_report 인자를 만든다. 실제로 한 행동이 없으면 None(보고할 것이 없다)."""
    done = [r for r in records if _done(r)]
    if not done:
        return None
    ticks = [r for r in records if r.get("kind") == "tick"]
    days = [r["day"] for r in ticks if "day" in r] or [r["day"] for r in records if "day" in r]
    d0, d1 = (min(days), max(days)) if days else (None, None)
    span = f"게임 {d0}~{d1}일" if d0 != d1 else f"게임 {d0}일"

    built = [r["args"] for r in done if r["tool"] == "build"]
    prices = sum(1 for r in done if r["tool"] == "configure_building" and "items" in (r.get("args") or {}))
    crews = sum(1 for r in done if r["tool"] == "configure_building" and "crewTarget" in (r.get("args") or {}))
    cash_end = ticks[-1].get("cash") if ticks else None
    if cash_before is None and ticks:
        cash_before = ticks[0].get("cash_start")

    parts = [f"{span} 동안 자동 운영(하이쿠가 규칙이 만든 선택지 중에서 고름) — 실제로 한 행동 {len(done)}건."]
    if built:
        parts.append(f"새 가게 {len(built)}곳: " + ", ".join(f"({b.get('x')},{b.get('y')}) {b.get('kind') or b.get('type')}"
                                                          for b in built) + ".")
    if crews:
        parts.append(f"직원 수 조정 {crews}건.")
    if prices:
        parts.append(f"품목 값 조정 {prices}건(어제 판매에서 처리 한도에 막힌 품목은 올리고, 수요에 막힌 품목은 내린다).")
    if cash_before is not None and cash_end is not None:
        parts.append(f"현금 ${cash_before:,.0f} → ${cash_end:,.0f}(땅 · 건물 매입은 현금이 줄어도 자산으로 남는다).")
    summary = _cut(" ".join(parts), MAX_SUMMARY)

    rows = []
    for r in records:
        if r.get("kind") != "decision" or not r.get("chosen") or r.get("chosen") == ["hold"]:
            continue
        reasons = r.get("reasons") or {}
        for c in r["chosen"]:
            rows.append([r.get("day"), r.get("point"), c, _cut(str(reasons.get(c, "")), 200)])
    holds = [[r.get("day"), r.get("point"), "hold", _cut(str((r.get("reasons") or {}).get("hold", "")), 200)]
             for r in records if r.get("kind") == "decision" and r.get("chosen") == ["hold"]]
    sections = [{"heading": "결정과 이유",
                 "body": "하루마다 규칙이 선택지를 만들고 하이쿠가 이유와 함께 골랐다. 위험 한도(예비 현금 · 땅값 상한 · 가게 수 상한)는 코드가 지킨다."
                         + (f" 표는 처음 {MAX_ROWS}건." if len(rows) > MAX_ROWS else ""),
                 "table": {"columns": ["게임 날", "결정", "고른 것", "이유"], "rows": rows[:MAX_ROWS]}}]
    if holds:
        sections.append({"heading": "하지 않기로 한 것", "body": "\n".join(f"- {d}일 {p}: {why}" for d, p, _, why in holds[:10])})

    lines = [f"- {_action_line(r)}" for r in done]
    actions = ""
    for i, line in enumerate(lines):
        more = f"\n…외 {len(lines) - i}건"
        if len(actions) + len(line) + 1 + len(more) > MAX_ACTIONS:
            actions += more
            break
        actions += ("\n" if actions else "") + line
    return {"type": "status", "title": _cut(f"자동 운영 보고 — {span}", 120), "summary": summary,
            "sections": sections, "actions_taken": actions}
