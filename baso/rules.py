"""유지 선택지 — 인원 · 임금 · 자동 매입. 입출력 없음."""
from __future__ import annotations

import math
from typing import Mapping

from baso.model import Action, Building, Option, Snapshot
from baso.playbook import Playbook

_NAME = {"shop": "가게", "clinic": "의원", "beauty_clinic": "피부·미용 클리닉", "plastic_surgery": "성형외과"}
MEDICAL = frozenset({"clinic", "beauty_clinic", "plastic_surgery"})   # 현장 인원이 의사 · 전문의


def _evidence(b) -> dict:
    """하이쿠가 이유에 인용할 수 있게 근거 수치를 data 에 싣는다(요약 문장만으로는 「data 에 근거 없음」으로 읽었다)."""
    base = {"건물": b.id, "위치": [b.x, b.y], "가동 초기 남은 일수": b.ramp_days_left}
    if b.type == "shop":
        return {**base, "처리 한도에 막힌 품목": b.cap_limited_items, "품목 수": b.item_count,
                "직원 현재": b.crew_actual, "직원 목표": b.crew_target, "직원 최대": b.crew_max, "자동 매입": b.auto_buy}
    if b.type in MEDICAL:
        return {**base, "어제 놓친 환자": b.missed_patients, "의사 현재": b.crew_actual, "의사 목표": b.crew_target,
                "의사 최대": b.crew_max, "임금 수준": b.wage_level}
    return base


def _configure(b, summary: str, oid: str, **args) -> Option:
    return Option(f"{oid}:{b.id}", summary, Action("configure_building", {"buildingId": b.id, **args}), _evidence(b))


def _price_option(b: Building, pb: Playbook, base: Mapping[str, float]) -> Option | None:
    """처리 한도에 막혔는데 수요가 넉넉하면 올리고, 수요에 막혀 처리 능력이 남으면 내린다 — 「수요 ≈ 처리량」 쪽으로.
    실험 5 · 6: 수요가 처리량의 4~19배인 가게는 값을 올려도 판매량이 거의 안 줄어 이익이 크게 늘었다.
    기준가가 움직여 고정 값은 낡는다(마트 순이익이 +3,220 → +1,011) — 그래서 날마다 다시 본다."""
    new, changes, detail = [], [], {}
    for it in b.items:
        price = it.price
        if it.item in base and it.cap > 0:
            lo, hi = base[it.item] * pb.price_min_mul, base[it.item] * pb.price_max_mul
            if it.limited_by == "cap" and it.demand > it.cap * (1 + pb.price_band):
                price = min(round(it.price * (1 + pb.price_step_up), 2), round(hi, 2))
            elif it.limited_by == "demand" and it.demand < it.cap * (1 - pb.price_band):
                price = max(round(it.price * (1 - pb.price_step_down), 2), round(lo, 2))
            detail[it.item] = {"값": it.price, "기준가 대비": round(it.price / base[it.item], 2), "수요": it.demand,
                               "처리 한도": it.cap, "판매": it.sold, "막힌 곳": it.limited_by}
        if price != it.price:
            changes.append(f"{it.item} {it.price}→{price}(수요 {it.demand} · 처리 한도 {it.cap})")
        new.append({"item": it.item, "price": price})
    if not changes:
        return None
    return Option(f"price:{b.id}", f"가게({b.x},{b.y}) 값 조정 — " + ", ".join(changes),
                  Action("configure_building", {"buildingId": b.id, "items": new}),
                  {**_evidence(b), "품목": detail})


def _crew_cut_option(b: Building, pb: Playbook, where: str) -> Option | None:
    """처리 한도에 막힌 품목이 없고 수요가 처리 한도보다 한참 적으면 직원을 줄인다 — 처리량은 인원에 비례.
    실제 회사 마트(2026-12-17): 직원 23명 인건비 월 $66,700, 처리 한도의 43%만 써서 30일 −$31,501."""
    stats = [i for i in b.items if i.cap > 0]
    if not stats or b.crew_target <= b.crew_min or any(i.limited_by == "cap" for i in stats):
        return None
    dem, cap = sum(i.demand for i in stats), sum(i.cap for i in stats)
    if dem >= cap * pb.crew_cut_below:
        return None
    want = max(b.crew_min, math.ceil(b.crew_target * dem / cap / pb.crew_fill_target))
    if want >= b.crew_target:
        return None
    save = (b.crew_target - want) * b.wage_per_head
    return Option(f"crew:{b.id}",
                  f"{where} 직원 목표 {b.crew_target}→{want} — 품목 {len(stats)}개 모두 수요에 막혀 처리 한도의 "
                  f"{dem / cap:.0%}만 씀(수요 {dem:,} · 한도 {cap:,}), 월 인건비 약 ${save:,.0f} 절감",
                  Action("configure_building", {"buildingId": b.id, "crewTarget": want}),
                  {**_evidence(b), "수요 합": dem, "처리 한도 합": cap, "1명 월 임금": b.wage_per_head,
                   "월 인건비 절감 추정": save, "해고 비용": "줄이는 인원마다 한 달 임금의 일부(게임 규칙)"})


def _crew_raise_option(b: Building, where: str) -> Option:
    """처리 한도에 막힌 품목이 있으면 가장 많이 막힌 품목의 수요를 받을 만큼만 늘린다 — 처리량은 인원에 비례.
    최대 인원으로 한 번에 올리면 줄이기 선택지와 오가기만 한다(실제 회사 마트 23→11→23, 2026-12-17)."""
    capped = [i for i in b.items if i.limited_by == "cap" and i.cap > 0]
    need = max((i.demand / i.cap for i in capped), default=0.0)
    want = min(b.crew_max, max(b.crew_target + 1, math.ceil(b.crew_target * need))) if capped else b.crew_max
    lost = round(sum(max(0, i.demand - i.sold) * i.price for i in capped), 2)
    more = (want - b.crew_target) * b.wage_per_head
    return Option(f"crew:{b.id}",
                  f"{where} 직원 목표 {b.crew_target}→{want} — 어제 {b.cap_limited_items}/{b.item_count} 품목이 처리 한도(cap)에 "
                  f"막혀 놓친 매출 약 ${lost:,.0f}/일(가장 막힌 품목 수요/한도 {need:.2f}), 월 인건비 약 ${more:,.0f} 늘어남",
                  Action("configure_building", {"buildingId": b.id, "crewTarget": want}),
                  {**_evidence(b), "어제 놓친 매출": lost, "1명 월 임금": b.wage_per_head, "월 인건비 증가 추정": more,
                   "판단": "놓친 매출은 매출이다 — 원가를 빼면 남는 돈은 그보다 적다. 인건비 증가와 견준다"})


def upkeep_options(s: Snapshot, pb: Playbook, retail_base: Mapping[str, float] | None = None) -> list[Option]:
    """retail_base(품목 → 소매 기준가)가 있으면 가격 조정 선택지도 낸다(값의 상 · 하한을 기준가로 잡으므로)."""
    out: list[Option] = []
    for b in s.buildings:
        where = f"{_NAME.get(b.type, b.type)}({b.x},{b.y})"
        if b.type == "shop" and b.item_count > 0:
            if b.cap_limited_items / b.item_count >= pb.shop_cap_limited_ratio and b.crew_target < b.crew_max:
                out.append(_crew_raise_option(b, where))
            cut = _crew_cut_option(b, pb, where)
            if cut:
                out.append(cut)
            if retail_base:
                price = _price_option(b, pb, retail_base)
                if price:
                    out.append(price)
            if b.auto_buy is False:
                out.append(_configure(b, f"{where} 도매 자동 매입 켜기 — 꺼져 있으면 재고가 떨어져 못 판다",
                                      "autobuy", autoBuy=True))
        if b.type in MEDICAL:
            if b.missed_patients > 0 and b.crew_target < b.crew_max:
                out.append(_configure(
                    b, f"{where} 의사 목표 {b.crew_target}→{b.crew_max} — 어제 환자 {b.missed_patients}명을 처리 한도로 놓침",
                    "crew", crewTarget=b.crew_max))
            if b.crew_actual < b.crew_target and b.wage_level < pb.clinic_wage_while_hiring:
                out.append(_configure(
                    b, f"{where} 임금 수준 {b.wage_level}→{pb.clinic_wage_while_hiring} — 의사 {b.crew_actual}/{b.crew_target}, "
                       f"임금이 높을수록 빨리 채용(실측 1.1: 5일에 1명, 1.3: 10일에 3명)",
                    "wage", wageLevel=pb.clinic_wage_while_hiring))
            if (b.crew_actual >= b.crew_target > 0 and b.wage_level > pb.clinic_wage_settled
                    and b.ramp_days_left == 0):   # 가동 초기엔 실적을 아직 모른다
                save = round(b.crew_actual * b.wage_per_head * (1 - pb.clinic_wage_settled / b.wage_level))
                o = _configure(
                    b, f"{where} 임금 수준 {b.wage_level}→{pb.clinic_wage_settled} — 의사 {b.crew_actual}/{b.crew_target} 다 채웠다, "
                       f"월 인건비 약 ${save:,} 감소. 다만 낮추면 일부가 그만둘 수 있고(규칙에서 확인 못 함) 다시 채용하려면 "
                       f"임금을 올려야 하며 채용은 느리다",
                    "wage", wageLevel=pb.clinic_wage_settled)
                out.append(Option(f"wagedown:{b.id}", o.summary, o.action,
                                  {**o.data, "1명 월 임금": b.wage_per_head, "월 인건비 감소 추정": save,
                                   "하이쿠만": True}))   # 규칙 기본값은 고르지 않는다 — 그만둘 수 있다
            if b.ramp_days_left == 0 and b.crew_target > b.crew_min > 0:
                save = round((b.crew_target - b.crew_min) * b.wage_per_head)
                o = _configure(
                    b, f"{where} 의사 목표 {b.crew_target}→{b.crew_min}(최소) — 월 인건비 약 ${save:,} 감소. 처리 한도도 그만큼 줄고, "
                       f"다시 늘리려면 채용이 느리다(의사 · 전문의는 시장에 모자란다). 인건비를 못 덮는 시설에서 고른다",
                    "crew", crewTarget=b.crew_min)
                out.append(Option(f"crewcut:{b.id}", o.summary, o.action,
                                  {**o.data, "1명 월 임금": b.wage_per_head, "월 인건비 감소 추정": save, "하이쿠만": True}))
    return out
