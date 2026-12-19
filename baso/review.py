"""되돌아보기 — 지난 조정 · 투자의 결과를 모아 하이쿠에게 보여 준다. 입출력 없음.

하이쿠는 결정마다 지금 숫자만 보고 골라, 같은 가게의 직원을 늘렸다 줄였다 되풀이했다(실제 회사 마트 23번, 2026-12-17).
그래서 ① 유지 선택지에 그 시설의 최근 조정과 그 뒤 실적을 붙이고 ② 며칠마다 투자 예상 · 실적과 조정 이력을 보고
교훈을 다시 쓰게 한다. 교훈은 코드가 정하지 않고 하이쿠가 쓴다 — 다음 결정마다 「내가 남긴 교훈」으로 함께 간다.
"""
from __future__ import annotations

from dataclasses import replace

from baso.model import NEW_SEASON_GAP_DAYS, Option, Snapshot

KIND = {"crew": "직원", "price": "값", "wage": "임금", "autobuy": "자동 매입"}   # 유지 선택지 id 앞머리
LESSON_LEN = 200

REVIEW_TASK = (
    "되돌아보기: 지난 결정의 결과를 보고, 앞으로의 결정에 쓸 교훈을 다시 정리한다.\n"
    "1. 「투자 예상과 실적」: 고를 때 예상한 월 순이익(또는 고를 때 이유)과 지금 실적을 견준다. 가동 초기면 아직 실적이 아니다 — "
    "그때는 인원이 차는지를 본다. 인원이 최소에 못 미치면 그것이 실적을 막는 원인이다.\n"
    "2. 「시설별 최근 조정과 실적」: 조정한 뒤 어제 순이익이 나아졌는지 본다. 직원 목표가 방향을 자주 바꿨으면 "
    "(늘렸다 줄였다) 채용 · 해고 비용만 들고 나아진 게 없는지 본다.\n"
    "3. 「지난 교훈」 가운데 여전히 맞는 것은 남기고, 숫자가 반대를 가리키면 고치거나 뺀다.\n"
    "교훈은 최대 8개. 각각 evidence(자료의 숫자) 다음에 lesson(다음 결정에서 바로 쓸 한 문장 — 무엇을 하고 무엇을 하지 않을지). "
    "자료에 없는 숫자를 만들지 않는다. 근거가 약하면 교훈으로 적지 않는다.")

LESSON_SCHEMA = {
    "type": "object",
    "properties": {
        "observation": {"type": "string"},
        "lessons": {"type": "array", "items": {
            "type": "object",
            "properties": {"evidence": {"type": "string"}, "lesson": {"type": "string"}},
            "required": ["evidence", "lesson"], "additionalProperties": False}},
    },
    "required": ["observation", "lessons"], "additionalProperties": False,
}


def facility_rows(s: Snapshot, finance: dict | None) -> list[dict]:
    """한 틱(그날 아침)의 시설별 상태 — 기록(facilities)으로 남겨 다음 결정 · 되돌아보기가 조정 전후를 견준다."""
    by_xy = {(f.get("x"), f.get("y")): f for f in (finance or {}).get("facilities") or []}
    out = []
    for b in s.buildings:
        f = by_xy.get((b.x, b.y)) or {}
        out.append({"id": b.id, "x": b.x, "y": b.y, "type": b.type, "crew_target": b.crew_target,
                    "crew_actual": b.crew_actual, "ramp": b.ramp_days_left,
                    "net30": f.get("periodProfit"), "yday": f.get("yesterdayProfit")})
    return out


def flips(seq: list[int]) -> int:
    """오르내림의 방향이 바뀐 횟수(같은 값으로 머문 날은 건너뛴다)."""
    dirs = [1 if b > a else -1 for a, b in zip(seq, seq[1:]) if b != a]
    return sum(1 for a, b in zip(dirs, dirs[1:]) if a != b)


def _adjustments(decisions: list[dict]) -> dict[int, dict[int, list[str]]]:
    """유지 결정에서 고른 조정 → {건물 id: {게임 일: ["직원", "값", …]}}."""
    out: dict[int, dict[int, list[str]]] = {}
    for r in decisions:
        if r.get("point") != "유지" or not isinstance(r.get("day"), int):
            continue
        for c in r.get("chosen") or []:
            k, _, bid = str(c).partition(":")
            if k in KIND and bid.isdigit():
                out.setdefault(int(bid), {}).setdefault(r["day"], []).append(KIND[k])
    return out


def history(facilities: list[dict], decisions: list[dict], building_id: int, n: int, span: int = 30) -> dict | None:
    """시설 하나의 최근 n일 — 날마다 그날 아침 직원 목표 · 실제와 어제 순이익, 그날 한 조정(그 뒤에 했다).
    직원 목표를 바꾼 날과 방향을 바꾼 횟수는 span 일로 본다 — 오르내림 주기가 열흘 안팎이라 n 일로는 안 보였다."""
    by_day: dict[int, dict] = {}
    for rec in facilities:
        r = next((r for r in rec.get("rows") or [] if r.get("id") == building_id), None)
        if r is not None and isinstance(rec.get("day"), int):
            by_day[rec["day"]] = r
    if not by_day:
        return None
    days = sorted(by_day)
    adj = _adjustments(decisions).get(building_id, {})
    rows = []
    for d in days[-n:]:
        r = by_day[d]
        rows.append({"일": d, "직원 목표": r.get("crew_target"), "직원 실제": r.get("crew_actual"),
                     "어제 순이익": r.get("yday"), **({"그날 한 조정": adj[d]} if d in adj else {})})
    recent = [d for d in days if d > days[-1] - span and by_day[d].get("crew_target") is not None]
    targets = [by_day[d]["crew_target"] for d in recent]
    changes = [{"일": d, "직원 목표": f"{a}→{b}"} for d, a, b in zip(recent[1:], targets, targets[1:]) if a != b]
    return {"날마다": rows, f"직원 목표를 바꾼 날(최근 {span}일)": changes, "직원 목표가 방향을 바꾼 횟수": flips(targets)}


def with_history(options: list[Option], facilities: list[dict], decisions: list[dict], n: int,
                 span: int = 30) -> list[Option]:
    """유지 선택지(직원 · 값 · 임금 · 자동 매입)마다 그 시설의 최근 조정과 실적을 data 에 붙인 새 목록."""
    out = []
    for o in options:
        k, _, bid = o.id.partition(":")
        h = history(facilities, decisions, int(bid), n, span) if k in KIND and bid.isdigit() else None
        out.append(replace(o, data={**o.data, "최근 조정과 실적": h}) if h else o)
    return out


def invest_results(plans: list[dict], s: Snapshot, finance: dict | None, decisions: list[dict]) -> list[dict]:
    """투자처 결정으로 지은 시설마다 고를 때 예상(월 순이익 · 이유)과 지금 실적. 지금 없는 시설은 뺀다."""
    by_xy = {(f.get("x"), f.get("y")): f for f in (finance or {}).get("facilities") or []}
    out = []
    for p in plans:
        b = next((b for b in s.buildings if (b.x, b.y) == (p.get("x"), p.get("y"))), None)
        if b is None:
            continue
        f = by_xy.get((b.x, b.y)) or {}
        why = next((d.get("reasons", {}).get(f"invest:{p.get('spec')}") for d in reversed(decisions)
                    if d.get("point") == "투자처" and f"invest:{p.get('spec')}" in (d.get("chosen") or [])), None)
        row = {"위치": [b.x, b.y], "종류": p.get("spec"), "지은 날": p.get("day"), "건설비": p.get("cost"),
               "예상 월 순이익": p.get("est_month"), **({"고를 때 이유": why} if why else {}),
               "지금": {"인원": f"{b.crew_actual}/{b.crew_max}(최소 {b.crew_min})", "가동 초기 남은 일수": b.ramp_days_left,
                      "30일 순이익": f.get("periodProfit"), "어제 순이익": f.get("yesterdayProfit")}}
        est, got = p.get("est_month"), f.get("periodProfit")
        if b.ramp_days_left == 0 and est and got is not None:
            row["실적 ÷ 예상"] = round(got / est, 2)
        out.append(row)
    return out


def due(last_day: int | None, day: int, every: int) -> bool:
    if last_day is None or last_day - day > NEW_SEASON_GAP_DAYS:   # 처음이거나 시즌이 다시 시작됐다
        return True
    return 0 <= day - last_day and day - last_day >= every


def keep_lessons(out: dict, n: int) -> list[dict]:
    """하이쿠가 쓴 교훈을 n 개 · 한 줄 길이로 자른다. 빈 교훈은 뺀다."""
    kept = []
    for x in (out or {}).get("lessons") or []:
        lesson = str(x.get("lesson") or "").strip()
        if lesson:
            kept.append({"교훈": lesson[:LESSON_LEN], "근거": str(x.get("evidence") or "").strip()[:LESSON_LEN]})
    return kept[:n]
