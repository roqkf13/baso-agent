"""투자처 · 시장 조사 선택지 — 어느 업종 · 규모에 돈을 넣을지, 어느 회사 시설을 조사할지. 입출력 없음.

실측만 숫자로 쓴다: 우리 시설(가동 초기 제외)의 최근 30일 순이익과, 다른 회사 시설을 survey_facility 로 본 최근 30일 순이익.
실측이 없는 후보는 「실측 없음」으로 두고 같은 종류 다른 규모의 실측과 시장 수요를 붙인다 — 추정치를 지어내지 않는다.
"""
from __future__ import annotations

import statistics
from typing import Mapping, Sequence

from baso.model import HOLD, Action, Option, Snapshot, Spec
from baso.playbook import Playbook

AP_SCOUT = 2
AP_INVEST = 9                 # 같은 날 블록 조사 3 + 매입 2 + 건설 4
SIZES = ("small", "medium", "large")
MEDICAL = frozenset({"clinic", "beauty_clinic", "plastic_surgery"})
TYPE_NAME = {"beauty_clinic": "피부·미용 클리닉", "plastic_surgery": "성형외과", "shop": "상점", "clinic": "의원"}
WHERE_HINT = {   # 규칙 문서(guide://rules 「비급여 미용·성형」)
    "beauty_clinic": "수요는 젊은 층이 많고 오피스 · 고급 주거 · 유흥 구역에 몰린다. 현장 인원은 의사(채용이 느리다)",
    "plastic_surgery": "수요는 젊은 층이 많고 오피스 · 고급 주거 · 유흥 구역에 몰린다. 현장 인원은 전문의(채용이 느리다)",
}


def spec_cost(rules: Mapping, spec: Spec) -> float | None:
    """get_rules 로 본 건설비. 상점은 형식 · 규모별 값, 그 밖은 종류 기준값 × 규모 배율. 모르면 None."""
    if spec.type == "shop":
        size = ((((rules.get("shopFormats") or {}).get(spec.kind) or {}).get("sizes")) or {}).get(spec.size) or {}
        return float(size["cost"]) if size.get("cost") is not None else None
    base = ((rules.get("buildings") or {}).get(spec.type) or {}).get("cost")
    mul = ((((rules.get("production") or {}).get("facilitySizesByType")) or {}).get(spec.type) or {}).get(spec.size)
    if base is None or not mul or mul.get("cost") is None:
        return None
    return float(base) * float(mul["cost"])


def spec_name(rules: Mapping, spec: Spec) -> str:
    if spec.type == "shop":
        size = ((((rules.get("shopFormats") or {}).get(spec.kind) or {}).get("sizes")) or {}).get(spec.size) or {}
    else:
        size = ((((rules.get("production") or {}).get("facilitySizesByType")) or {}).get(spec.type) or {}).get(spec.size) or {}
    return size.get("name") or spec.key


def _size_mul(rules: Mapping, spec: Spec) -> dict | None:
    if spec.type == "shop":
        return None
    sizes = (((rules.get("production") or {}).get("facilitySizesByType")) or {}).get(spec.type) or {}
    return {z: {"산출": v.get("output"), "건설비": v.get("cost")} for z, v in sizes.items() if z in SIZES}


def samples(spec: Spec, s: Snapshot, net_30d: Mapping[tuple[int, int], float], measures: Sequence[dict],
            min_days: int) -> list[dict]:
    """이 종류 · 규모의 실측. 우리 것은 가동 초기가 끝난 시설만(며칠치 숫자는 실적이 아니다)."""
    out = []
    for b in s.buildings:
        if (b.type == spec.type and b.size == spec.size and (spec.type != "shop" or b.format == spec.kind)
                and b.ramp_days_left == 0 and (b.x, b.y) in net_30d):
            out.append({"출처": "우리", "위치": [b.x, b.y], "30일 순이익": round(net_30d[(b.x, b.y)]),
                        "인원": b.crew_actual})
    if spec.type != "shop":   # 다른 회사 상점은 형식을 모른다 — 조사하지 않는다
        for m in measures:
            if m.get("type") == spec.type and m.get("size") == spec.size and (m.get("daysWithData") or 0) >= min_days:
                out.append({"출처": m.get("company"), "위치": [m.get("x"), m.get("y")], "30일 순이익": m.get("profit"),
                            "30일 매출": m.get("revenue"), "인원": m.get("crew"), "조사한 날": m.get("asOfDay")})
    return out


def _market(spec: Spec, market: Mapping | None) -> dict | None:
    if not market or spec.type not in MEDICAL:
        return None
    row = next((r for r in market.get("specialties") or [] if r.get("specialty") == spec.type), {})
    el = (market.get("elective") or {}).get(spec.type) or {}
    return {"어제 수요": row.get("demand"), "플레이어 시설이 받음": row.get("playerClinics"),
            "도시 밖으로 감": row.get("basicCare"), "참고가": el.get("refPrice"),
            "의사 1명 하루 처리": el.get("perDoctorDaily")}


def invest_options(specs: Sequence[Spec], rules: Mapping, s: Snapshot, net_30d: Mapping[tuple[int, int], float],
                   measures: Sequence[dict], pb: Playbook, horizon_days: int,
                   market: Mapping | None = None) -> tuple[list[Option], dict[str, str]]:
    """후보(실측 월 수익률 높은 순 → 실측 없음 → 적자) + 관망, 그리고 코드가 뺀 후보와 이유.
    코드가 빼는 것은 안전 한도뿐이다: 예비금 · 한 번 투자 상한 · 상점 수 상한 · 같은 종류 의료 시설이 최소 인원 미달 ·
    실측 회수 기간 > 남은 기간."""
    free = s.cash - pb.cash_reserve
    budget = max(0.0, free) * pb.invest_max_cash_share
    n_shops = len(s.shops())
    good, unknown, bad, excluded = [], [], [], {}
    for sp in specs:
        cost = spec_cost(rules, sp)
        if cost is None:
            excluded[sp.key] = "규칙(get_rules)에 건설비가 없다"
            continue
        if sp.type == "shop" and n_shops >= pb.max_shops:
            excluded[sp.key] = f"상점 수 {n_shops} ≥ 상한 {pb.max_shops}"
            continue
        short = [b for b in s.buildings if b.type == sp.type and b.crew_actual < b.crew_min]
        if sp.type in MEDICAL and len(short) >= pb.max_understaffed_medical:
            where = ", ".join(f"({b.x},{b.y}) 최소 인원 {b.crew_actual}/{b.crew_min}" for b in short)
            excluded[sp.key] = (f"같은 종류 {where} — 의사 · 전문의는 시장에 모자란다. 먼저 지은 곳이 "
                                f"최소 인원을 채워 사람을 구할 수 있다는 게 보일 때까지 겹쳐 짓지 않는다")
            continue
        if cost + pb.max_land_price > budget:
            excluded[sp.key] = (f"건설비 ${cost:,.0f} + 땅 상한 ${pb.max_land_price:,.0f} > 예비금 뺀 현금 "
                                f"${free:,.0f}의 {pb.invest_max_cash_share:.0%}")
            continue
        smp = samples(sp, s, net_30d, measures, pb.measure_min_days)
        est = statistics.median(x["30일 순이익"] for x in smp) if smp else None
        months = 0.2 * cost / est if est and est > 0 else None
        if months is not None and months > horizon_days / 30:
            excluded[sp.key] = f"실측 회수 {months:.1f}개월 > 남은 {horizon_days / 30:.1f}개월"
            continue
        others = {}
        for z in SIZES:
            if z != sp.size:
                o = samples(Spec(sp.type, sp.kind, z), s, net_30d, measures, pb.measure_min_days)
                if o:
                    others[z] = {"월 순이익 중앙값": statistics.median(x["30일 순이익"] for x in o), "표본": len(o)}
        name = spec_name(rules, sp)
        loss = 0.2 * cost
        if est is None:
            ref = ", ".join(f"{z} ${v['월 순이익 중앙값']:,.0f}({v['표본']}건)" for z, v in others.items())
            summary = f"{name} 짓기 — 건설비 ${cost:,.0f}, 실측 없음" + (f" — 같은 종류 다른 규모 실측: {ref}" if ref else "")
        else:
            src = ", ".join(sorted({str(x["출처"]) for x in smp}))
            summary = (f"{name} 짓기 — 건설비 ${cost:,.0f}, 실측 월 순이익 ${est:,.0f}(표본 {len(smp)}개: {src})"
                       + (f", 월 수익률 {est / cost:.1%}, 짓는 순간 가치 손실 ${loss:,.0f}을 {months:.1f}개월에 회수"
                          if months is not None else " — 적자"))
        data = {"종류": name, "건설비": cost, "땅 상한": pb.max_land_price, "짓는 순간 가치 손실": loss,
                "월 순이익 추정": est, "월 수익률": round(est / cost, 4) if est is not None else None,
                "가치 손실 회수 개월": round(months, 2) if months is not None else None,
                "표본": smp, "같은 종류 다른 규모 실측": others,
                "내가 가진 같은 종류": sum(1 for b in s.buildings if b.type == sp.type
                                    and (sp.type != "shop" or b.format == sp.kind))}
        mul = _size_mul(rules, sp)
        if mul:
            data["규모 배율(대형 대비)"] = mul
        mk = _market(sp, market)
        if mk:
            data["시장"] = mk
        if sp.type in WHERE_HINT:
            data["입지"] = WHERE_HINT[sp.type]
        opt = Option(f"invest:{sp.key}", summary,
                     Action("build", {k: v for k, v in sp.build_args(0, 0).items() if k not in ("x", "y")},
                            AP_INVEST, cost), data)
        (unknown if est is None else good if est > 0 else bad).append((est / cost if est else 0, opt))
    good.sort(key=lambda t: -t[0])
    return [o for _, o in good + unknown + bad] + [HOLD], excluded


def fresh_measures(measures: Sequence[dict], day: int, pb: Playbook) -> list[dict]:
    """기간 안의 조사 결과 — 같은 자리는 가장 최근 것만, 최근 순."""
    latest: dict[tuple, dict] = {}
    for m in measures:
        d = m.get("day")
        if not isinstance(d, int) or day - d > pb.measure_max_age_days:
            continue
        xy = (m.get("x"), m.get("y"))
        if xy not in latest or d >= latest[xy]["day"]:
            latest[xy] = m
    return sorted(latest.values(), key=lambda m: -m["day"])


def scout_options(ranking: Mapping, world: Mapping, me: int | None, specs: Sequence[Spec], measures: Sequence[dict],
                  day: int, pb: Playbook) -> list[Option]:
    """가치 상위 회사의 시설 가운데, 아직 실측이 없는 종류 · 규모마다 하나(순위가 높은 회사 것)."""
    order = [c for c in ranking.get("ranking") or [] if c.get("id") != me][:pb.scout_top]
    pos = {c["id"]: i for i, c in enumerate(order)}
    company = {c["id"]: c for c in order}
    wanted = {(sp.type, sp.size) for sp in specs if sp.type != "shop"}
    have = {(m.get("type"), m.get("size")) for m in fresh_measures(measures, day, pb)
            if (m.get("daysWithData") or 0) >= pb.measure_min_days}
    cands = sorted((b for b in world.get("buildings") or []
                    if b.get("companyId") in pos and not b.get("closed") and (b.get("type"), b.get("size")) in wanted - have),
                   key=lambda b: (pos[b["companyId"]], b.get("id", 0)))
    out, seen = [], set()
    for b in cands:
        k = (b["type"], b["size"])
        if k in seen:
            continue
        seen.add(k)
        c = company[b["companyId"]]
        what = f"{TYPE_NAME.get(b['type'], b['type'])} {b['size']}"
        out.append(Option(
            f"scout:{b['x']},{b['y']}",
            f"{c.get('name')}(가치 {c.get('rank')}위 ${c.get('value') or 0:,.0f})의 {what} ({b['x']},{b['y']}) 조사 — "
            f"최근 30일 매출 · 순이익 · 인원을 본다. 이 종류 · 규모는 아직 실측이 없다",
            Action("survey_facility", {"x": b["x"], "y": b["y"]}, AP_SCOUT, 0),
            {"회사": c.get("name"), "순위": c.get("rank"), "종류": b["type"], "규모": b["size"], "위치": [b["x"], b["y"]],
             "조사 뒤": "결과는 실측으로 기록되어 투자처 비교에 쓰인다(행동력 2 — 그날 확장에 쓸 행동력이 줄어든다)"}))
        if len(out) >= pb.scout_options_n:
            break
    return out


def measure_from(res, day: int) -> dict | None:
    """survey_facility 결과 → 기록할 실측 한 줄."""
    if not isinstance(res, dict) or "profit" not in res or "x" not in res:
        return None
    return {"day": day, "x": res["x"], "y": res["y"], "type": res.get("type"), "size": res.get("size", ""),
            "company": res.get("company"), "companyId": res.get("companyId"), "revenue": res.get("revenue"),
            "profit": res.get("profit"), "crew": res.get("crew"), "daysWithData": res.get("daysWithData"),
            "asOfDay": res.get("asOfDay")}
