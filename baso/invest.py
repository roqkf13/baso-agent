"""투자처 · 시장 조사 선택지 — 어느 업종 · 규모에 돈을 넣을지, 어느 회사 시설을 조사할지. 입출력 없음.

실측만 숫자로 쓴다: 우리 시설(가동 초기 제외)의 최근 30일 순이익과, 다른 회사 시설을 survey_facility 로 본 최근 30일 순이익.
실측이 없는 후보는 「실측 없음」으로 두고 같은 종류 다른 규모의 실측과 시장 수요를 붙인다 — 추정치를 지어내지 않는다.
"""
from __future__ import annotations

import statistics
from typing import Mapping, Sequence

from baso.model import HOLD, NEW_SEASON_GAP_DAYS, Action, Option, Snapshot, Spec
from baso.playbook import Playbook
from baso.produce import PRODUCTION, production_cost, season_mul

AP_SCOUT = 2
AP_INVEST = 9                 # 같은 날 블록 조사 3 + 매입 2 + 건설 4
AP_PRODUCE = 6                # 1차 생산: 매입 2 + 건설 4(땅 후보는 get_block — 행동력 없음)
SIZES = ("small", "medium", "large")
MEDICAL = frozenset({"clinic", "beauty_clinic", "plastic_surgery"})
TYPE_NAME = {"beauty_clinic": "피부·미용 클리닉", "plastic_surgery": "성형외과", "shop": "상점", "clinic": "의원",
             "farm": "농장", "orchard": "과수원", "ranch": "목장", "oilwell": "유정", "mine": "광산",
             "cancer_center": "암 전문병원", "hospital": "종합병원", "factory": "공장", "studio": "SW 스튜디오",
             "retail": "상가 건물", "house": "주택", "apartment": "아파트", "power": "발전소", "lab": "연구소"}
SIZE_NAME = {"small": "소형", "medium": "중형", "large": "대형"}
WHERE_HINT = {   # 규칙 문서(guide://rules 「비급여 미용·성형」)
    "beauty_clinic": "수요는 젊은 층이 많고 오피스 · 고급 주거 · 유흥 구역에 몰린다. 현장 인원은 의사(채용이 느리다)",
    "plastic_surgery": "수요는 젊은 층이 많고 오피스 · 고급 주거 · 유흥 구역에 몰린다. 현장 인원은 전문의(채용이 느리다)",
    **{t: "산출은 가장 가까운 관문으로 자동 판매된다 — 관문 근처 싼 땅. 칸은 코드가 지도(get_block, 행동력 없음)에서 찾는다"
       for t in PRODUCTION},
}


def spec_cost(rules: Mapping, spec: Spec) -> float | None:
    """get_rules 로 본 건설비. 상점은 형식 · 규모별 값, 그 밖은 종류 기준값 × 규모 배율. 모르면 None."""
    if spec.type == "shop":
        size = ((((rules.get("shopFormats") or {}).get(spec.kind) or {}).get("sizes")) or {}).get(spec.size) or {}
        return float(size["cost"]) if size.get("cost") is not None else None
    if spec.type in PRODUCTION:
        return production_cost(rules, spec)
    base = ((rules.get("buildings") or {}).get(spec.type) or {}).get("cost")
    mul = ((((rules.get("production") or {}).get("facilitySizesByType")) or {}).get(spec.type) or {}).get(spec.size)
    if base is None or not mul or mul.get("cost") is None:
        return None
    return float(base) * float(mul["cost"])


def spec_name(rules: Mapping, spec: Spec) -> str:
    if spec.type in PRODUCTION:
        return f"{SIZE_NAME.get(spec.size, spec.size)} {TYPE_NAME[spec.type]}({spec.recipe})"
    if spec.type == "shop":
        size = ((((rules.get("shopFormats") or {}).get(spec.kind) or {}).get("sizes")) or {}).get(spec.size) or {}
    else:
        size = ((((rules.get("production") or {}).get("facilitySizesByType")) or {}).get(spec.type) or {}).get(spec.size) or {}
    return size.get("name") or spec.key


def _size_mul(rules: Mapping, spec: Spec) -> dict | None:
    if spec.type == "shop":
        return None
    prod = rules.get("production") or {}
    sizes = ((prod.get("facilitySizesByType") or {}).get(spec.type)
             or (prod.get("facilitySizes") if spec.type in PRODUCTION else None) or {})
    return {z: {"산출": v.get("output"), "건설비": v.get("cost")} for z, v in sizes.items() if z in SIZES}


def samples(spec: Spec, s: Snapshot, net_30d: Mapping[tuple[int, int], float], measures: Sequence[dict],
            min_days: int, catalog: Mapping | None = None) -> list[dict]:
    """이 종류 · 규모(1차 생산은 생산품까지)의 실측. 우리 것은 가동 초기가 끝난 시설만(며칠치 숫자는 실적이 아니다)."""
    out = []
    for b in s.buildings:
        if (b.type == spec.type and b.size == spec.size and (spec.type != "shop" or b.format == spec.kind)
                and (not spec.recipe or b.recipe == spec.recipe)
                and b.ramp_days_left == 0 and (b.x, b.y) in net_30d):
            out.append({"출처": "우리", "위치": [b.x, b.y], "30일 순이익": round(net_30d[(b.x, b.y)]),
                        "인원": b.crew_actual})
    if spec.type != "shop":   # 다른 회사 상점은 형식을 모른다 — 조사하지 않는다
        for m in measures:
            if (m.get("type") == spec.type and m.get("size") == spec.size and (m.get("daysWithData") or 0) >= min_days
                    and (not spec.recipe or m.get("recipe") == spec.recipe)):
                row = {"출처": m.get("company"), "위치": [m.get("x"), m.get("y")], "30일 순이익": m.get("profit"),
                       "30일 매출": m.get("revenue"), "인원": m.get("crew"), "조사한 날": m.get("asOfDay")}
                end = m.get("asOfDay") if isinstance(m.get("asOfDay"), int) else m.get("day")
                w = season_mul(catalog, spec.recipe, end) if catalog and spec.recipe and isinstance(end, int) else None
                if w is not None and w != 1:
                    if w < 0.05:   # 수확이 없던 30일 — 매출 0 이라 1년 평균을 알 수 없다
                        continue
                    rev, prof = float(m.get("revenue") or 0), float(m.get("profit") or 0)
                    row.update({"30일 순이익": round(prof - rev + rev / w), "실제 30일 순이익": m.get("profit"),
                                "수확 배율(그 30일 평균)": round(w, 2),
                                "환산": "과일 · 채소는 수확 달에 산출이 몰린다 — 매출을 그 30일의 수확 배율로 나눠 1년 평균으로 어림했다"})
                out.append(row)
    return out


def _market(spec: Spec, market: Mapping | None) -> dict | None:
    if not market or spec.type not in MEDICAL:
        return None
    row = next((r for r in market.get("specialties") or [] if r.get("specialty") == spec.type), {})
    el = (market.get("elective") or {}).get(spec.type) or {}
    return {"어제 수요": row.get("demand"), "플레이어 시설이 받음": row.get("playerClinics"),
            "도시 밖으로 감": row.get("basicCare"), "참고가": el.get("refPrice"),
            "의사 1명 하루 처리": el.get("perDoctorDaily")}


def land_allowance(spec: Spec, pb: Playbook) -> float:
    return pb.max_rural_land_price if spec.type in PRODUCTION else pb.max_land_price


def ap_needed(spec: Spec) -> int:
    """같은 날 끝낼 행동력 — 1차 생산은 땅 후보를 지도(get_block)에서 찾아 블록 조사(3)가 없다."""
    return AP_PRODUCE if spec.type in PRODUCTION else AP_INVEST


def invest_options(specs: Sequence[Spec], rules: Mapping, s: Snapshot, net_30d: Mapping[tuple[int, int], float],
                   measures: Sequence[dict], pb: Playbook, horizon_days: int,
                   market: Mapping | None = None, econ: Mapping[str, dict] | None = None,
                   ap: int | None = None, catalog: Mapping | None = None) -> tuple[list[Option], dict[str, str]]:
    """후보(실측 월 수익률 높은 순 → 시세 추정 수익률 순 → 근거 없음 → 적자) + 관망, 그리고 코드가 뺀 후보와 이유.
    코드가 빼는 것은 안전 한도뿐이다: 예비금 · 한 번 투자 상한 · 상점 수 상한 · 같은 종류 의료 시설이 최소 인원 미달 ·
    같은 품목 1차 생산 상한 · 행동력 · 회수 기간 > 남은 기간. econ 은 1차 생산의 시세 계산(produce.economics, 키 = spec.key)."""
    free = s.cash - pb.cash_reserve
    budget = max(0.0, free) * pb.invest_max_cash_share
    n_shops = len(s.shops())
    econ = econ or {}
    good, guessed, unknown, bad, excluded = [], [], [], [], {}
    for sp in specs:
        cost = spec_cost(rules, sp)
        if cost is None:
            excluded[sp.key] = "규칙(get_rules)에 건설비가 없다"
            continue
        if ap is not None and ap < ap_needed(sp):
            excluded[sp.key] = f"행동력 {ap} < {ap_needed(sp)}(땅 매입 · 건설을 같은 날 끝내야 빈 땅 재산세가 안 붙는다)"
            continue
        if sp.type == "shop" and n_shops >= pb.max_shops:
            excluded[sp.key] = f"상점 수 {n_shops} ≥ 상한 {pb.max_shops}"
            continue
        same = sum(1 for b in s.buildings if sp.recipe and b.type == sp.type and b.recipe == sp.recipe)
        if sp.type in PRODUCTION and same >= pb.max_same_recipe:
            excluded[sp.key] = (f"같은 품목({sp.recipe}) 시설 {same}곳 ≥ 상한 {pb.max_same_recipe} — NPC 가 받아 주는 양에 "
                                f"상한이 있고 많이 팔수록 값이 눌린다")
            continue
        short = [b for b in s.buildings if b.type == sp.type and b.crew_actual < b.crew_min]
        if sp.type in MEDICAL and len(short) >= pb.max_understaffed_medical:
            where = ", ".join(f"({b.x},{b.y}) 최소 인원 {b.crew_actual}/{b.crew_min}" for b in short)
            excluded[sp.key] = (f"같은 종류 {where} — 의사 · 전문의는 시장에 모자란다. 먼저 지은 곳이 "
                                f"최소 인원을 채워 사람을 구할 수 있다는 게 보일 때까지 겹쳐 짓지 않는다")
            continue
        land = land_allowance(sp, pb)
        if cost + land > budget:
            excluded[sp.key] = (f"건설비 ${cost:,.0f} + 땅 상한 ${land:,.0f} > 예비금 뺀 현금 "
                                f"${free:,.0f}의 {pb.invest_max_cash_share:.0%}")
            continue
        smp = samples(sp, s, net_30d, measures, pb.measure_min_days, catalog)
        guess = econ.get(sp.key)
        est = statistics.median(x["30일 순이익"] for x in smp) if smp else None
        basis = "실측" if est is not None else None
        if est is None and guess is not None:
            est, basis = float(guess["월 순이익 추정"]), "시세로 계산한 추정(실측 아님)"
        months = 0.2 * cost / est if est and est > 0 else None
        if months is not None and months > horizon_days / 30:
            excluded[sp.key] = f"실측 회수 {months:.1f}개월 > 남은 {horizon_days / 30:.1f}개월"
            continue
        others = {}
        for z in SIZES:
            if z != sp.size:
                o = samples(Spec(sp.type, sp.kind, z, sp.recipe), s, net_30d, measures, pb.measure_min_days, catalog)
                if o:
                    others[z] = {"월 순이익 중앙값": statistics.median(x["30일 순이익"] for x in o), "표본": len(o)}
        name = spec_name(rules, sp)
        loss = 0.2 * cost
        if est is None:
            ref = ", ".join(f"{z} ${v['월 순이익 중앙값']:,.0f}({v['표본']}건)" for z, v in others.items())
            summary = f"{name} 짓기 — 건설비 ${cost:,.0f}, 실측 없음" + (f" — 같은 종류 다른 규모 실측: {ref}" if ref else "")
        elif basis != "실측":
            summary = (f"{name} 짓기 — 건설비 ${cost:,.0f}, 시세로 계산한 월 순이익 ${est:,.0f}(실측 아님)"
                       + (f", 월 수익률 {est / cost:.1%}, 가치 손실 ${loss:,.0f}을 {months:.1f}개월에 회수(추정)"
                          if months is not None else " — 적자 추정"))
        else:
            src = ", ".join(sorted({str(x["출처"]) for x in smp}))
            summary = (f"{name} 짓기 — 건설비 ${cost:,.0f}, 실측 월 순이익 ${est:,.0f}(표본 {len(smp)}개: {src})"
                       + (f", 월 수익률 {est / cost:.1%}, 짓는 순간 가치 손실 ${loss:,.0f}을 {months:.1f}개월에 회수"
                          if months is not None else " — 적자"))
        data = {"종류": name, "건설비": cost, "땅 상한": land, "짓는 순간 가치 손실": loss,
                "월 순이익 추정": est, "근거 종류": basis, "월 수익률": round(est / cost, 4) if est is not None else None,
                "가치 손실 회수 개월": round(months, 2) if months is not None else None,
                "표본": smp, "같은 종류 다른 규모 실측": others,
                "내가 가진 같은 종류": sum(1 for b in s.buildings if b.type == sp.type
                                    and (sp.type != "shop" or b.format == sp.kind))}
        if guess is not None:
            data["시세 계산"] = guess
            data["내가 가진 같은 품목"] = same
        mul = _size_mul(rules, sp)
        if mul:
            data["규모 배율(대형 대비)"] = mul
        mk = _market(sp, market)
        if mk:
            data["시장"] = mk
        if sp.type in WHERE_HINT:
            data["입지"] = WHERE_HINT[sp.type]
        args = {k: v for k, v in sp.build_args(0, 0).items() if k not in ("x", "y")}
        if sp.recipe:
            args["recipe"] = sp.recipe   # 지은 뒤 설정할 생산품 — runner 가 build 인자에서 뺀다
        opt = Option(f"invest:{sp.key}", summary, Action("build", args, ap_needed(sp), cost), data)
        group = (unknown if est is None else bad if est <= 0 else good if basis == "실측" else guessed)
        group.append((est / cost if est else 0, opt))
    good.sort(key=lambda t: -t[0])
    guessed.sort(key=lambda t: -t[0])
    return [o for _, o in good + guessed + unknown + bad] + [HOLD], excluded


def fresh_measures(measures: Sequence[dict], day: int, pb: Playbook) -> list[dict]:
    """기간 안의 조사 결과 — 같은 자리는 가장 최근 것만, 최근 순."""
    latest: dict[tuple, dict] = {}
    for m in measures:
        d = m.get("day")
        if not isinstance(d, int) or day - d > pb.measure_max_age_days or d - day > NEW_SEASON_GAP_DAYS:
            continue   # 오래됐거나 지난 시즌 것
        xy = (m.get("x"), m.get("y"))
        if xy not in latest or d >= latest[xy]["day"]:
            latest[xy] = m
    return sorted(latest.values(), key=lambda m: -m["day"])


def scout_options(ranking: Mapping, world: Mapping, me: int | None, prefer: Sequence[str], measures: Sequence[dict],
                  day: int, pb: Playbook) -> list[Option]:
    """가치 상위 회사의 시설 가운데, 아직 실측이 없는 종류 · 규모마다 하나 — 우리가 지을 수 있는 종류에 한하지 않는다
    (무엇으로 돈을 버는지 알아야 전략을 고친다). 상점은 형식을 몰라 뺀다. prefer(전략이 확인하고 싶은 종류)를 먼저,
    그다음 순위가 높은 회사 것."""
    order = [c for c in ranking.get("ranking") or [] if c.get("id") != me][:pb.scout_top]
    pos = {c["id"]: i for i, c in enumerate(order)}
    company = {c["id"]: c for c in order}
    have = {(m.get("type"), m.get("size")) for m in fresh_measures(measures, day, pb)
            if (m.get("daysWithData") or 0) >= pb.measure_min_days}
    # 방금 조사한 시설은 실적이 덜 쌓였어도(지은 지 며칠) 다시 조사하지 않는다 — 같은 종류의 다른 시설을 본다
    recent = {(m.get("x"), m.get("y")) for m in measures
              if isinstance(m.get("day"), int) and -NEW_SEASON_GAP_DAYS <= day - m["day"] < pb.rescout_days}
    first = set(prefer)
    cands = sorted((b for b in world.get("buildings") or []
                    if b.get("companyId") in pos and not b.get("closed") and b.get("type") != "shop"
                    and (b.get("type"), b.get("size")) not in have and (b.get("x"), b.get("y")) not in recent),
                   key=lambda b: (b.get("type") not in first, pos[b["companyId"]], b.get("id", 0)))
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
             "조사 뒤": "결과는 실측으로 기록되어 투자처 비교 · 전략 점검에 쓰인다(행동력 2 — 그날 확장에 쓸 행동력이 줄어든다)"}))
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
            "asOfDay": res.get("asOfDay"), **({"recipe": res["recipe"]} if res.get("recipe") else {})}
