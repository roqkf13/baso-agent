"""1차 생산(농장 · 과수원 · 목장) — 어떤 품목이 얼마나 남을지 시세로 계산하고, 관문 근처 땅 후보를 고른다. 입출력 없음.

계산은 「추정」이다: 하루 산출(배치 × 산출) 전부를 오늘 현물 매도가로 판다고 본다. NPC 가 하루에 받아 주는 양에 상한이 있고
많이 팔수록 값이 눌리므로 실제는 이보다 적을 수 있다 — 그래서 실측(우리 시설 · 남의 시설 조사)과 나눠 보여 준다.
"""
from __future__ import annotations

from typing import Mapping, Sequence

from baso.model import HOLD, Action, Option, Spec
from baso.playbook import Playbook

PRODUCTION = frozenset({"farm", "orchard", "ranch"})
TYPE_NAME = {"farm": "농장", "orchard": "과수원", "ranch": "목장"}
AP_BUY, AP_BUILD = 2, 4
LAND_UNIT = 2500          # 땅값 = 땅값 지수 × 2,500
NPC_PREMIUM = 1.5


def parse_io(text: str) -> dict[str, float]:
    """'wheat×12+electricity×0.5' → {'wheat': 12.0, 'electricity': 0.5}."""
    out: dict[str, float] = {}
    for part in (text or "").split("+"):
        if "×" in part:
            k, v = part.split("×", 1)
            out[k.strip()] = float(v)
    return out


def free_recipes(rules: Mapping, catalog: Mapping, types: Sequence[str]) -> dict[str, list[str]]:
    """설비 라인을 따로 사지 않고 돌릴 수 있는 생산품 — 종류별. 라인 비용이 있는 것(온실 · 돼지 · 소 · 양식)은 뺀다:
    코드가 라인 설치 방법을 모른다."""
    out: dict[str, list[str]] = {}
    for t in types:
        lines = ((((rules.get("facilities") or {}).get(t)) or {}).get("lines")) or {}
        paid = {r for ln in lines.values() if (ln.get("cost") or 0) > 0 for r in ln.get("recipes") or []}
        out[t] = [r["key"] for r in catalog.get("recipes") or [] if r.get("facility") == t and r["key"] not in paid]
    return out


def size_mul(rules: Mapping, size: str) -> Mapping:
    return (((rules.get("production") or {}).get("facilitySizes")) or {}).get(size) or {}


def production_cost(rules: Mapping, spec: Spec) -> float | None:
    base = ((rules.get("buildings") or {}).get(spec.type) or {}).get("cost")
    mul = size_mul(rules, spec.size).get("cost")
    return float(base) * float(mul) if base is not None and mul is not None else None


def season_mul(catalog: Mapping, recipe: str, end_day: int, days: int = 30) -> float | None:
    """그 생산품의 산출 배율(카탈로그 seasonOutput, 달마다 — 1년 평균 1)을 end_day 까지 days 일 동안 평균낸 값.
    철 없는 품목이면 None. 게임 한 달 = 30일, dayIndex 0 = 1월 1일."""
    recipe_row = next((r for r in catalog.get("recipes") or [] if r.get("key") == recipe), None)
    keys = list(parse_io(recipe_row.get("out", "")).keys()) if recipe_row else []
    items = {i.get("key"): i for i in catalog.get("items") or []}
    so = next((items[k]["seasonOutput"] for k in [recipe] + keys
               if k in items and len(items[k].get("seasonOutput") or []) == 12), None)
    if so is None:
        return None
    return sum(float(so[(d // 30) % 12]) for d in range(end_day - days + 1, end_day + 1)) / days


def economics(spec: Spec, rules: Mapping, catalog: Mapping, market: Mapping, labor: Mapping,
              pb: Playbook) -> dict | None:
    """대형 기준 월 순이익 추정(가동 초기가 끝난 뒤). 모르는 값이 있으면 None — 지어내지 않는다."""
    recipe = next((r for r in catalog.get("recipes") or [] if r.get("key") == spec.recipe
                   and r.get("facility") == spec.type), None)
    crew = dict(pb.production_crew).get(spec.size)
    batches = (((rules.get("production") or {}).get("batchesPerDay")) or {}).get(spec.type)
    mul = size_mul(rules, spec.size)
    monthly = ((rules.get("buildings") or {}).get(spec.type) or {}).get("monthly")
    wage = (((labor.get("jobs") or {}).get("primary")) or {}).get("wage")
    cost = production_cost(rules, spec)
    if not recipe or crew is None or not batches or not mul or monthly is None or not wage or not cost:
        return None
    prices = {i["key"]: i for i in market.get("items") or []}
    outs, ins = parse_io(recipe.get("out", "")), parse_io(recipe.get("in", ""))
    if any(k not in prices for k in list(outs) + list(ins)):
        return None
    per_day = batches * float(mul.get("output") or 0)
    revenue = sum(q * per_day * prices[k]["spotSell"] for k, q in outs.items())
    inputs = sum(q * per_day * prices[k]["spotBuy"] for k, q in ins.items())
    opex = float(monthly) * float(mul.get("monthly") or 1)
    payroll = crew * float(wage)
    net = 30 * (revenue - inputs) - opex - payroll

    def trend(k: str) -> str:
        p = prices[k]
        hist = p.get("history") or []
        now = p.get("price")
        start = hist[0][1] if hist else now
        state = {"short": " · 부족(값이 오르는 중일 수 있다)", "glut": " · 과잉(값이 내리는 중일 수 있다)"}.get(p.get("state"), "")
        if not isinstance(start, (int, float)) or not isinstance(now, (int, float)):
            return "시장가 기록 없음" + state
        return f"{start:,.2f} → {now:,.2f}{state}"

    return {"생산품": spec.recipe, "하루 산출": {k: round(q * per_day, 1) for k, q in outs.items()},
            "현물 매도가": {k: prices[k]["spotSell"] for k in outs},
            "시장가 추이(최근 기록 처음 → 지금)": {k: trend(k) for k in outs},
            "월 매출 추정": round(30 * revenue), "월 투입비 추정(전기 등)": round(30 * inputs),
            "월 운영비": round(opex), "월 인건비 추정": round(payroll), "월 순이익 추정": round(net),
            "건설비": round(cost), "월 수익률 추정": round(net / cost, 4),
            "계산": f"인원 {crew}명({'남의 대형 시설 조사 실측' if spec.size == 'large' else spec.size + ' 규모 어림'}) × "
                    f"1차 산업 월급 ${float(wage):,.0f}, 하루 배치 {per_day:g}, "
                    "산출 전부를 오늘 현물 매도가로 판다고 봤다",
            "주의": "NPC 가 하루에 받아 주는 양에 상한이 있고 많이 팔수록 값이 눌린다 — 같은 품목을 여러 곳에서 만들면 덜 번다. "
                    "가동 초기(대형 약 3개월)는 효율 0.6 에서 시작하고 운영비가 1.5배다"
                    + (". 과일 · 채소는 달마다 산출이 다르고 수확 달에 몰린다(카탈로그 freshRules) — 날마다 같은 양으로 본 이 추정은 "
                       "달에 따라 크게 틀린다. 신선 품목이라 쌓이면 상한다. 과수원은 작물을 바꾸면 오래 산출이 없다"
                       if spec.type == "orchard" else "")}


def production_specs(rules: Mapping, catalog: Mapping, market: Mapping, labor: Mapping, pb: Playbook,
                     keep: Sequence[str] = ()) -> tuple[list[Spec], dict[str, dict]]:
    """투자 후보로 보일 1차 생산 명세와 그 경제성. 추정 수익률 상위 production_top_n 개 + keep(전략의 우선 업종 · 실측이 있는 것)."""
    rows: list[tuple[float, Spec, dict]] = []
    # 기본은 production_sizes, 그리고 전략 · 실측 · 내 시설이 가리키는 다른 규모(규칙에 있는 것만) — 하이쿠가 찾은 규모를 지을 수 있게
    extra = {(k.split(":")[0], k.split(":")[1]) for k in keep if k.count(":") == 2}
    for t, recipes in free_recipes(rules, catalog, pb.production_types).items():
        sizes = list(pb.production_sizes) + sorted({z for tt, z in extra if tt == t} - set(pb.production_sizes))
        for size in sizes:
            for r in recipes:
                sp = Spec(t, "", size, r)
                e = economics(sp, rules, catalog, market, labor, pb)
                if e is not None:
                    rows.append((e["월 수익률 추정"], sp, e))
    rows.sort(key=lambda x: -x[0])
    econ = {sp.key: e for _, sp, e in rows}
    picked = [sp for _, sp, _ in rows[:pb.production_top_n]]
    for _, sp, _ in rows:
        if sp.key in keep and sp not in picked:
            picked.append(sp)
    return picked, econ


def _gates(overview: Mapping) -> list[tuple[str, int, int]]:
    return [(g.get("name", ""), g["x"], g["y"]) for g in overview.get("gates") or [] if "x" in g and "y" in g]


def _dist(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def block_name(x: int, y: int) -> str:
    """(x, y) → 'D1': 글자 = 세로 줄(y // 10), 숫자 = 가로 칸(x // 10 + 1)."""
    return f"{chr(ord('A') + y // 10)}{x // 10 + 1}"


def blocks_near_gates(overview: Mapping, n: int) -> list[str]:
    """관문(자동 판매 화물이 가는 곳)에 가까운 블록부터 n 개."""
    gates = _gates(overview)
    size = int(overview.get("size") or 100)
    found: list[tuple[int, float, str]] = []
    for _, gx, gy in gates:
        for by in range(0, size, 10):
            for bx in range(0, size, 10):
                d = max(bx - gx, 0, gx - (bx + 9), by - gy, gy - (by + 9))   # 블록 사각형까지 — 관문이 든 블록은 0
                found.append((d, abs(bx + 4.5 - gx) + abs(by + 4.5 - gy), block_name(bx, by)))
    out: list[str] = []
    for _, _, b in sorted(found):
        if b not in out:
            out.append(b)
        if len(out) >= n:
            break
    return out


def land_options(blocks: Mapping[str, Mapping], overview: Mapping, spec: Spec, name: str, cost: float,
                 est_month: float | None, pb: Playbook, n: int = 3) -> list[Option]:
    """get_block 결과(블록 → 응답)에서 그 종류를 지을 수 있는 빈 칸 — 가까운 관문 순, 같으면 싼 순. 땅값은 시즌 시작 값이라
    maxPrice 에 여유(land_slack 배)를 둔다: 그보다 비싸면 서버가 사지 않고 행동력도 안 쓴다."""
    gates = _gates(overview)
    cands = []
    for blk in blocks.values():
        cols = blk.get("cols") or []
        for row in blk.get("cells") or []:
            c = dict(zip(cols, row))
            tags = str(c.get("tags") or "")
            words = tags.split()
            build = next((w[len("build:"):].split("/") for w in words if w.startswith("build:")), [])
            if spec.type not in build or any(w.startswith(("owner:", "building:")) for w in words) or "road" in words:
                continue
            land = c.get("surveyedLand") or c.get("land") or 0
            price = float(land) * LAND_UNIT * (NPC_PREMIUM if "npc" in words else 1)
            if price <= 0 or price > pb.max_rural_land_price:
                continue
            xy = (c["x"], c["y"])
            gate = min(gates, key=lambda g: _dist(xy, (g[1], g[2])), default=None)
            d = _dist(xy, (gate[1], gate[2])) if gate else 999
            cands.append((d, price, c, gate))
    cands.sort(key=lambda t: (t[0], t[1]))
    out = []
    for d, price, c, gate in cands[:n]:
        npc = " (NPC 칸 — 값 1.5배, 평가도 그 값)" if "npc" in str(c.get("tags")) else ""
        out.append(Option(
            f"buy:{c['x']},{c['y']}",
            f"({c['x']},{c['y']}) 땅 약 ${price:,.0f}{npc}을 사서 바로 {name} 짓기(건설비 ${cost:,.0f}) — "
            f"가장 가까운 관문 {gate[0] if gate else '?'} {d}칸(자동 판매 화물이 가는 곳), 구역 {c.get('sub')}",
            Action("buy_land", {"x": c["x"], "y": c["y"], "maxPrice": round(price * pb.land_slack)}, AP_BUY, price),
            {"값(시즌 시작 땅값 기준)": price, "살 때 상한": round(price * pb.land_slack), "가까운 관문까지": d,
             "구역": c.get("sub"), "월 순이익 추정": est_month, "짓는 순간 가치 손실": 0.2 * cost,
             "매입 뒤": f"같은 날 코드가 {name}을 짓고 생산품 · 자동 판매 · 인원을 설정한다(행동력 4 추가)",
             "땅 평가": "산 값 그대로 기업 가치에 들어간다 — 땅값은 손실이 아니고 재산세만 든다"}))
    return out + [HOLD]


def production_config(building_id: int, recipe: str, crew_max: int, pb: Playbook) -> dict:
    """새 1차 생산 시설: 생산품 · 산출 자동 판매 · 인원 최대. 인원이 많을수록 산출이 는다(규칙)."""
    return {"buildingId": building_id, "recipe": recipe, "autoSell": True,
            **({"crewTarget": crew_max} if crew_max else {}), "wageLevel": pb.production_wage_level}
