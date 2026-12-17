"""확장 선택지 — 어느 블록을 조사하고 어느 칸을 살지, 지금 넓혀도 되는지. 입출력 없음."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Mapping, Sequence

from baso.model import HOLD, Action, Option, Snapshot, Spec
from baso.playbook import Playbook

AP_SURVEY, AP_BUY, AP_BUILD = 3, 2, 4
LAND_UNIT = 2500          # 땅값 = land × 2500
NPC_PREMIUM = 1.5         # NPC 건물이 선 칸은 1.5배
BUY_SLACK = 1.02          # buy_land maxPrice 여유(조사 뒤 값이 조금 올라도 사게)
ROW_KEYS = ("zones", "vacantLots", "avgLand", "avgDay", "avgNight")


@dataclass(frozen=True)
class Plan:
    """이번 확장에서 지을 것 — 블록 · 칸 선택지의 문구와 거리 · 회수 계산에 쓴다."""
    spec: Spec
    name: str
    cost: float
    est_month: float | None       # 실측 월 순이익(없으면 None)
    min_distance: int             # 내 같은 종류 시설과 떨어질 칸 수
    hint: str = ""                # 입지 힌트(규칙 문서)

    @property
    def months(self) -> float | None:
        return 0.2 * self.cost / self.est_month if self.est_month and self.est_month > 0 else None


def shop_plan(pb: Playbook) -> Plan:
    """옛 흐름 — 플레이북의 상점 한 가지."""
    return Plan(Spec("shop", pb.shop_kind, pb.shop_size), pb.shop_kind, pb.shop_cost, pb.est_shop_net_per_month,
                pb.min_shop_distance)


def block_center(block: str) -> tuple[int, int]:
    """'D3' → (25, 35): 글자 = 세로 줄(A=0), 숫자 = 가로 칸(1부터), 블록 10×10."""
    row = ord(block[0].upper()) - ord("A")
    col = int(block[1:]) - 1
    return col * 10 + 5, row * 10 + 5


def _dist(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _nearest(xy: tuple[int, int], shops_xy: Sequence[tuple[int, int]]) -> int | None:
    return min((_dist(xy, s) for s in shops_xy), default=None)


def payback_months(pb: Playbook) -> float:
    """짓는 순간 회사 가치에서 빠지는 건설비 20% 를 월 순이익으로 되찾는 데 걸리는 개월."""
    return 0.2 * pb.shop_cost / pb.est_shop_net_per_month


def may_expand(s: Snapshot, net_30d: Mapping[tuple[int, int], float], pb: Playbook,
               horizon_days: int, idle_lots: int = 0) -> tuple[bool, str]:
    if idle_lots:  # 건물만 세면 건설이 계속 거절될 때 땅을 날마다 또 산다(최종 검토 I1)
        return False, f"사 놓고 못 지은 내 땅 {idle_lots}칸 — 먼저 짓는다"
    shops = s.shops()
    if len(shops) >= pb.max_shops:
        return False, f"상점 수 {len(shops)} ≥ 상한 {pb.max_shops}"
    need = pb.shop_cost + pb.max_land_price
    if s.cash - need < pb.cash_reserve:
        return False, f"현금 {s.cash:,.0f} − 확장비 {need:,.0f} < 예비금 {pb.cash_reserve:,.0f}"
    need_ap = AP_SURVEY + AP_BUY + AP_BUILD
    if s.ap_left < need_ap:
        return False, f"행동력 {s.ap_left} < {need_ap}(조사 · 매입 · 건설을 같은 날 끝내야 빈 땅 재산세가 안 붙는다)"
    # 가동 초기 대신 이 관문 — 지으려는 형식의 내 가게가 적자면 다음 확장을 멈춘다.
    # 다른 형식(실제 회사의 소형 마트)과 의원의 손익은 그 시설의 문제라 따로 본다. 형식을 모르는 가게는 센다.
    judged = [b for b in shops if b.format in (pb.shop_kind, "")]
    if judged:
        shop_xy = {(b.x, b.y) for b in judged}
        total = sum(v for xy, v in net_30d.items() if xy in shop_xy)
        if total < pb.min_net_30d_to_expand:
            return False, f"기존 {pb.shop_kind} 30일 순이익 합 {total:,.0f} < {pb.min_net_30d_to_expand:,.0f}"
    months = payback_months(pb)
    left = horizon_days / 30
    if months > left:
        return False, f"회수 {months:.1f}개월 > 남은 {left:.1f}개월 — 지으면 끝날 때 가치가 줄어든다"
    return True, f"확장 가능 — 현금 {s.cash:,.0f}, 행동력 {s.ap_left}, 회수 {months:.1f}개월 ≤ 남은 {left:.1f}개월"


def block_options(overview: dict, shops_xy: Sequence[tuple[int, int]], pb: Playbook,
                  skip: Collection[str] = (), n: int = 3, plan: Plan | None = None) -> list[Option]:
    """shops_xy: 거리를 둘 내 같은 종류 시설 자리."""
    plan = plan or shop_plan(pb)
    rows = []
    for row in overview.get("blocks") or []:
        block, data = row[0], dict(zip(ROW_KEYS, row[1:6]))
        flow = (data["avgDay"] or 0) + (data["avgNight"] or 0)
        if flow <= 0 or block in skip:
            continue
        near = _nearest(block_center(block), shops_xy)
        if near is not None and near < plan.min_distance:
            continue
        rows.append((flow, block, data, near))
    rows.sort(key=lambda r: -r[0])
    out = []
    for flow, block, data, near in rows[:n]:
        where = "" if near is None else f", 내 상점까지 {near}칸"
        out.append(Option(
            f"survey:{block}",
            f"{block} 조사 — 살 만한 칸이 있으면 같은 날 사서 {plan.name}을 짓는다. 평균 유동 낮 {data['avgDay']} · "
            f"밤 {data['avgNight']}, 빈 땅 {data['vacantLots']}칸, 평균 땅값 지수 {data['avgLand']}, 구역 {data['zones']}{where}",
            Action("survey_block", {"block": block}, AP_SURVEY, 0),
            {"블록": block, **data, "내 상점까지": near,
             "조사 뒤": f"살 만한 칸이 있으면 다음 결정(매입 칸)에서 고르고, 사면 같은 날 코드가 {plan.name}을 짓는다"
                       f"(행동력 조사 {AP_SURVEY} + 매입 {AP_BUY} + 건설 {AP_BUILD}). 유지 선택지(인원 · 값)는 행동력을 안 쓴다",
             **({"입지": plan.hint} if plan.hint else {})}))
    return out + [HOLD]


def cell_options(survey: dict, shops_xy: Sequence[tuple[int, int]], pb: Playbook, n: int = 3,
                 plan: Plan | None = None) -> list[Option]:
    plan = plan or shop_plan(pb)
    months = plan.months
    cands = []
    for c in survey.get("cells") or []:
        tag = c.get("tag")
        if tag not in ("vacant", "npc"):
            continue
        price = c["land"] * LAND_UNIT * (NPC_PREMIUM if tag == "npc" else 1)
        if price > pb.max_land_price:
            continue
        xy = (c["x"], c["y"])
        near = _nearest(xy, shops_xy)
        if near is not None and near < plan.min_distance:
            continue
        cands.append((c["day"] + c["night"], price, c, near))
    cands.sort(key=lambda t: (-t[0], t[1]))
    out = []
    for flow, price, c, near in cands[:n]:
        where = "" if near is None else f", 내 상점까지 {near}칸"
        npc = " (NPC 칸 — 값 1.5배, 평가도 그 값)" if c["tag"] == "npc" else ""
        out.append(Option(
            f"buy:{c['x']},{c['y']}",
            f"({c['x']},{c['y']}) 땅 ${price:,.0f}{npc}을 사서 바로 {plan.name} 짓기(건설비 ${plan.cost:,.0f}) — "
            f"유동 낮 {c['day']} · 밤 {c['night']}{where}, "
            + (f"월 순이익 실측 ${plan.est_month:,.0f}, 회수 약 {months:.1f}개월" if months is not None
               else "월 순이익 실측 없음"),
            Action("buy_land", {"x": c["x"], "y": c["y"], "maxPrice": round(price * BUY_SLACK)}, AP_BUY, price),
            {"값": price, "낮": c["day"], "밤": c["night"], "태그": c["tag"],
             "회수 개월": round(months, 2) if months is not None else None,
             "매입 뒤": f"같은 날 코드가 {plan.name}({plan.spec.size})를 짓고 "
                       + ("품목 · 값을 설정한다" if plan.spec.type == "shop" else "인원 최대 · 채용 임금을 설정한다")
                       + "(행동력 4 추가)",
             "짓는 순간 가치 손실": 0.2 * plan.cost,
             ("가게 월 순이익 추정" if plan.spec.type == "shop" else "월 순이익 실측"): plan.est_month,
             "땅 평가": "산 값 그대로 기업 가치에 들어간다(리허설 실측) — 땅값은 손실이 아니고 재산세만 든다"}))
    return out + [HOLD]


def facility_config(b, pb: Playbook) -> dict:
    """상점 밖(의료) 새 시설: 인원 최대 · 채용 임금. 값(servicePrice)은 주지 않는다 — 없으면 참고가(규칙 문서)."""
    return {"buildingId": b.id, **({"crewTarget": b.crew_max} if b.crew_max else {}),
            "wageLevel": pb.clinic_wage_while_hiring}


def shop_config(building_id: int, catalog: dict, crew_max: int, pb: Playbook) -> dict:
    base = {i["key"]: i["retailBase"] for i in catalog.get("items") or [] if i.get("retailBase") is not None}
    items = [{"item": k, "price": round(base[k] * pb.shop_price_mul, 2)} for k in pb.shop_items if k in base]
    if not items:
        raise ValueError(f"카탈로그에 상점 품목이 하나도 없다: {pb.shop_items}")
    return {"buildingId": building_id, "items": items, "autoBuy": True,
            "crewTarget": pb.shop_crew_target or crew_max, "wageLevel": pb.shop_wage_level}
