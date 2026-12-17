"""유지 선택지 — 인원 · 임금 · 자동 매입. 입출력 없음."""
from __future__ import annotations

from baso.model import Action, Option, Snapshot
from baso.playbook import Playbook

_NAME = {"shop": "가게", "clinic": "의원"}


def _evidence(b) -> dict:
    """하이쿠가 이유에 인용할 수 있게 근거 수치를 data 에 싣는다(요약 문장만으로는 「data 에 근거 없음」으로 읽었다)."""
    base = {"건물": b.id, "위치": [b.x, b.y], "가동 초기 남은 일수": b.ramp_days_left}
    if b.type == "shop":
        return {**base, "처리 한도에 막힌 품목": b.cap_limited_items, "품목 수": b.item_count,
                "직원 현재": b.crew_actual, "직원 목표": b.crew_target, "직원 최대": b.crew_max, "자동 매입": b.auto_buy}
    if b.type == "clinic":
        return {**base, "어제 놓친 환자": b.missed_patients, "의사 현재": b.crew_actual, "의사 목표": b.crew_target,
                "의사 최대": b.crew_max, "임금 수준": b.wage_level}
    return base


def _configure(b, summary: str, oid: str, **args) -> Option:
    return Option(f"{oid}:{b.id}", summary, Action("configure_building", {"buildingId": b.id, **args}), _evidence(b))


def upkeep_options(s: Snapshot, pb: Playbook) -> list[Option]:
    out: list[Option] = []
    for b in s.buildings:
        where = f"{_NAME.get(b.type, b.type)}({b.x},{b.y})"
        if b.type == "shop" and b.item_count > 0:
            if b.cap_limited_items / b.item_count >= pb.shop_cap_limited_ratio and b.crew_target < b.crew_max:
                out.append(_configure(
                    b, f"{where} 직원 목표 {b.crew_target}→{b.crew_max} — 어제 {b.cap_limited_items}/{b.item_count} 품목이 "
                       f"처리 한도(cap)에 막혀 손님을 놓침", "crew", crewTarget=b.crew_max))
            if b.auto_buy is False:
                out.append(_configure(b, f"{where} 도매 자동 매입 켜기 — 꺼져 있으면 재고가 떨어져 못 판다",
                                      "autobuy", autoBuy=True))
        if b.type == "clinic":
            if b.missed_patients > 0 and b.crew_target < b.crew_max:
                out.append(_configure(
                    b, f"{where} 의사 목표 {b.crew_target}→{b.crew_max} — 어제 환자 {b.missed_patients}명을 처리 한도로 놓침",
                    "crew", crewTarget=b.crew_max))
            if b.crew_actual < b.crew_target and b.wage_level < pb.clinic_wage_while_hiring:
                out.append(_configure(
                    b, f"{where} 임금 수준 {b.wage_level}→{pb.clinic_wage_while_hiring} — 의사 {b.crew_actual}/{b.crew_target}, "
                       f"임금이 높을수록 빨리 채용(실측 1.1: 5일에 1명, 1.3: 10일에 3명)",
                    "wage", wageLevel=pb.clinic_wage_while_hiring))
    return out
