"""운영 전략 — 처음 전략(설계자), 하이쿠가 전략을 다시 쓸 때의 자료 · 지시 · 출력 형식, 빚 선택지. 입출력 없음.

설계: docs/superpowers/specs/2026-12-17-operating-strategy-design.md
처음 전략은 씨앗이다. 그 뒤로는 하이쿠가 strategy_every_days 마다 자료를 보고 다시 쓴다 — 설계자의 판단도 틀릴 수 있다.
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

from baso.model import Option
from baso.playbook import Playbook

TEXT_LEN = 400
LIST_LEN = {"우선 업종": 6, "피할 것": 6, "확인할 것": 5, "바라는 새 능력": 5}

SEED = {
    "판단": "게임 252일, 가치 $2,807만(18곳 중 14위)이고 2월 $3,004만에서 달마다 줄었다. 최근 30일 매출은 상점 $141만뿐이고 "
            "의료 셋(성형 대형 · 미용 대형 · 의원)은 인건비(월 $21만~$51만)를 겨우 덮거나 못 덮는다. 미용 수요 1,722명 중 1,415명, "
            "성형 90명 중 81명을 이미 플레이어가 받고, 의사 · 전문의는 실업률 1%다. 상위 회사는 관문 근처 대형 농장 · 목장 · 과수원과 "
            "유정 · 암 전문병원을 빚으로 크게 지었다. 조사한 대형 목장(닭)은 30일 순이익 $48.3만(건설 $400만), 대형 농장(옥수수) $35.6만"
            "($500만)이다. 1차 산업 월급은 $2,204로 의사의 10분의 1이다.",
    "방향": "돈 버는 축을 1차 생산(대형 과수원 · 목장 · 농장)으로 옮긴다. 품목을 나눠 짓고, 첫 시설의 실적이 보이면 담보 대출로 "
            "속도를 올린다. 의료 · 상점은 더 짓지 않고, 이미 있는 의료 시설은 가동 초기가 끝난 뒤 인건비를 못 덮으면 의사 목표나 임금을 낮춘다.",
    "우선 업종": [
        {"이유": "남의 대형 목장(닭) 실측 30일 순이익 $48.3만 ÷ 건설 $400만 = 월 12%, 투입물 없음", "업종": "ranch:large:poultry"},
        {"이유": "시세 계산 월 13~15%(복숭아는 부족 상태라 값이 올라 있다 — 오래가지 않을 수 있다)", "업종": "orchard:large:peach"},
        {"이유": "시세 계산 월 약 13%", "업종": "orchard:large:tangerine"},
        {"이유": "남의 대형 농장(옥수수) 실측 월 7%, 곡물은 값이 안정적이다", "업종": "farm:large:corn"},
    ],
    "피할 것": [
        {"이유": "도시 수요를 플레이어가 이미 거의 다 받고 의사 · 전문의를 못 구한다", "것": "새 미용 · 성형 · 의원"},
        {"이유": "NPC 가 하루에 받아 주는 양에 상한이 있다 — 값이 눌린다", "것": "같은 품목 1차 생산을 한꺼번에 여러 곳"},
    ],
    "빚 목표 비율": 0.3,
    "빚 이유": "담보 대출 연 7.4% 로 월 8% 넘는 시설을 지으면 이자의 10배 넘게 남는다. 그러나 우리 1차 생산 실적이 아직 없어 "
              "땅 · 건물 평가의 30% 부터 — 실적이 보이면 올린다.",
    "확인할 것": ["첫 1차 생산 시설의 가동 초기 효율과 하루 순이익이 시세 계산과 맞는지",
                "같은 품목을 늘릴 때 시세가 얼마나 눌리는지(시장가 추이)",
                "유정(oilwell) · 암 전문병원(cancer_center) 실측(조사) — 상위 회사가 가장 크게 버는 곳"],
    "바라는 새 능력": ["유정 · 광산(매장지 선점 · 규모 선택) 짓고 돌리기 — 상위 1위의 대형 유정 30일 순이익 $2,042만",
                    "암 전문병원(의료 장비 설치 · 항암제 조달) — 중형 30일 순이익 $597만, 다만 전문의가 모자라다"],
}

# 설계자가 처음 전략을 세우며 survey_facility(행동력 2씩)로 본 남의 시설 — 씨앗과 함께 기록해 에이전트의 첫 실측이 된다.
# 오래되면(measure_max_age_days) 저절로 빠지고, 그때부터는 에이전트가 시장 조사로 새로 잰다.
SEED_MEASURES = (
    {"x": 2, "y": 26, "type": "ranch", "size": "large", "recipe": "poultry", "company": "포근판다", "companyId": 48,
     "revenue": 578030, "profit": 483039, "crew": 30, "daysWithData": 30, "asOfDay": 252},
    {"x": 80, "y": 40, "type": "farm", "size": "large", "recipe": "corn", "company": "분홍연필산업", "companyId": 49,
     "revenue": 480288, "profit": 356325, "crew": 30, "daysWithData": 30, "asOfDay": 252},
    {"x": 51, "y": 95, "type": "oilwell", "size": "large", "recipe": "oil", "company": "햇살도토리제작소", "companyId": 40,
     "revenue": 22988363, "profit": 20423427, "crew": 326, "daysWithData": 30, "asOfDay": 252},
    {"x": 25, "y": 29, "type": "cancer_center", "size": "medium", "company": "새벽풍차공방", "companyId": 50,
     "revenue": 11116950, "profit": 5974456, "crew": 40, "daysWithData": 30, "asOfDay": 252},
    {"x": 18, "y": 32, "type": "beauty_clinic", "size": "medium", "company": "산들다람쥐", "companyId": 55,
     "revenue": 222966, "profit": 66630, "crew": 4, "daysWithData": 30, "asOfDay": 252},
)

STRATEGY_SCHEMA = {
    "type": "object",
    "properties": {
        "판단": {"type": "string"},
        "방향": {"type": "string"},
        "우선 업종": {"type": "array", "items": {
            "type": "object", "properties": {"이유": {"type": "string"}, "업종": {"type": "string"}},
            "required": ["이유", "업종"], "additionalProperties": False}},
        "피할 것": {"type": "array", "items": {
            "type": "object", "properties": {"이유": {"type": "string"}, "것": {"type": "string"}},
            "required": ["이유", "것"], "additionalProperties": False}},
        "빚 목표 비율": {"type": "number"},
        "빚 이유": {"type": "string"},
        "확인할 것": {"type": "array", "items": {"type": "string"}},
        "바라는 새 능력": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["판단", "방향", "우선 업종", "피할 것", "빚 목표 비율", "빚 이유", "확인할 것", "바라는 새 능력"],
    "additionalProperties": False,
}

STRATEGY_TASK = (
    "위 자료로 회사의 운영 전략을 다시 쓴다. 「지난 전략」은 너나 설계자가 이전 자료로 쓴 것이다 — 맞으면 이어 가고, 자료와 맞지 않으면 고친다. "
    "고칠 때는 무엇이 달라졌는지 판단에 숫자로 적는다.\n"
    "- 판단: 지금 회사 · 시장을 숫자로 진단한다 — 가치 추이, 어디서 벌고 어디서 잃나, 상위 회사는 무엇으로 크나, 지난 투자의 예상과 실적.\n"
    "- 방향: 다음 점검까지의 운영 방향 두세 문장.\n"
    "- 우선 업종: 「코드가 짓고 돌릴 수 있는 후보」의 키로만, 최대 6개, 먼저 지을 것부터. 이유에 근거 수치(실측인지 시세 추정인지 구분).\n"
    "- 피할 것: 하지 않을 업종 · 행동과 이유.\n"
    "- 빚 목표 비율: 땅 · 건물 평가 대비 빚(0 이상, 「빚 상한」 이하). 실측 수익률이 금리보다 크게 높을 때만 올린다.\n"
    "- 확인할 것: 다음 점검까지 확인할 가설 — 시장 조사로 볼 종류(영문 종류 이름을 넣으면 그 종류를 먼저 조사한다) 등.\n"
    "- 바라는 새 능력: 자료상 돈이 되는데 코드가 아직 못 하는 일. 주인 보고에 실려 개발자가 본다."
)


def _cut(v, n: int = TEXT_LEN) -> str:
    s = str(v or "").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def keep_strategy(out: Mapping, pb: Playbook) -> dict:
    """하이쿠 출력 → 기록할 전략. 길이를 자르고 빚 목표를 0 ~ 상한 안으로."""
    try:
        debt = float(out.get("빚 목표 비율") or 0)
    except (TypeError, ValueError):
        debt = 0.0
    if debt > 1:   # 30(%) 처럼 퍼센트로 쓴 값
        debt /= 100
    pairs = {"우선 업종": ("이유", "업종"), "피할 것": ("이유", "것")}
    res: dict = {"판단": _cut(out.get("판단"), 800), "방향": _cut(out.get("방향"))}
    for k, (why, what) in pairs.items():
        rows = [{why: _cut(r.get(why), 200), what: _cut(r.get(what), 80)}
                for r in out.get(k) or [] if isinstance(r, Mapping) and str(r.get(what) or "").strip()]
        res[k] = rows[:LIST_LEN[k]]
    res["빚 목표 비율"] = round(min(max(debt, 0.0), pb.max_debt_ratio), 3)
    res["빚 이유"] = _cut(out.get("빚 이유"))
    for k in ("확인할 것", "바라는 새 능력"):
        res[k] = [_cut(x, 200) for x in out.get(k) or [] if str(x or "").strip()][:LIST_LEN[k]]
    return res


def brief(strategy: Mapping | None) -> dict | None:
    """날마다의 결정에 붙일 요약 — 판단은 길어서 뺀다."""
    if not strategy:
        return None
    return {"방향": strategy.get("방향"), "우선 업종": [f"{r['업종']} — {r['이유']}" for r in strategy.get("우선 업종") or []],
            "피할 것": [f"{r['것']} — {r['이유']}" for r in strategy.get("피할 것") or []],
            "빚 목표 비율": strategy.get("빚 목표 비율"), "확인할 것": strategy.get("확인할 것") or []}


def priority_keys(strategy: Mapping | None) -> list[str]:
    return [str(r.get("업종")) for r in (strategy or {}).get("우선 업종") or [] if r.get("업종")]


def wanted_types(strategy: Mapping | None, known: Sequence[str]) -> list[str]:
    """「확인할 것」 · 「우선 업종」에 나온 종류 이름(영문) — 시장 조사가 먼저 본다."""
    text = " ".join(list((strategy or {}).get("확인할 것") or []) + priority_keys(strategy))
    return [t for t in known if t in text]


def debt_state(report: Mapping | None, economy: Mapping | None) -> dict | None:
    """빚 · 담보 한도 · 땅 · 건물 평가. 모르면 None.
    빚은 날마다 새로 읽는 economy 의 대출 사용액(담보 + 신용)으로 센다 — 회사 보고는 한 실행 내내 캐시라
    그걸로 세면 같은 실행에서 빌린 돈이 안 보인다(검토 2026-12-17). 평가(땅 · 건물)는 회사 보고에서."""
    br = ((report or {}).get("value") or {}).get("breakdown") or {}
    limits = (economy or {}).get("loanLimits") or {}
    sec = limits.get("secured") or {}
    if "land" not in br or "buildings" not in br or "limit" not in sec:
        return None
    used = float(sec.get("used") or 0) + float((limits.get("credit") or {}).get("used") or 0)
    return {"빚": used, "땅 · 건물 평가": float(br["land"]) + float(br["buildings"]),
            "담보 한도": float(sec["limit"]), "담보 사용": float(sec.get("used") or 0), "담보 금리": sec.get("rate")}


def loan_for(debt: Mapping, target_ratio: float, cand: Option, cash: float, pb: Playbook) -> int | None:
    """돈이 모자라 못 짓는 후보(cand)를 짓는 데 모자란 만큼만 — 실측 월 수익률 loan_min_roi 이상일 때,
    서버 담보 한도 · 평가 × 코드 상한 · 평가 × 전략 목표 · 한 번 상한 안에서. 다 못 채우면 None(빌려도 못 짓는 돈은 안 빌린다)."""
    if cand.data.get("근거 종류") != "실측" or (cand.data.get("월 수익률") or 0) < pb.loan_min_roi or cand.action is None:
        return None
    need = pb.cash_reserve + (float(cand.action.cost) + float(cand.data.get("땅 상한") or 0)) / pb.invest_max_cash_share
    short = need - cash
    if short <= 0:
        return None
    amount = max(math.ceil(short / 100_000) * 100_000, pb.min_loan)
    worth = debt["땅 · 건물 평가"]
    cap = min(worth * pb.max_debt_ratio, worth * max(0.0, min(target_ratio, pb.max_debt_ratio)))
    room = min(cap - debt["빚"], debt["담보 한도"] - debt["담보 사용"], pb.loan_step)
    return int(amount) if amount <= room else None


def with_loan(cand: Option, amount: int, debt: Mapping) -> Option:
    """「담보 대출 뒤 짓기」 선택지 — 고르면 빌리고 그 돈으로 이 후보를 짓는다(빌린 돈이 다른 데로 새지 않게)."""
    rate = float(debt.get("담보 금리") or 0)
    worth = debt["땅 · 건물 평가"]
    loan = {"금액": amount, "연 금리": rate, "월 이자 추정": round(amount * rate / 12), "빚 지금": debt["빚"],
            "땅 · 건물 평가": worth, "대출 뒤 빚 비율": round((debt["빚"] + amount) / worth, 3) if worth else None,
            "담보 한도": debt["담보 한도"],
            "주의": "이자는 월 정산에 나간다. 빚이 늘면 신용 점수(빚 ÷ 이익 · 가치)가 나빠져 다음 대출 금리가 오를 수 있다"}
    return Option(f"{cand.id}+loan",
                  f"담보 대출 ${amount:,}(연 {rate:.2%}, 월 이자 약 ${amount * rate / 12:,.0f}) 뒤 짓기 — {cand.summary}",
                  cand.action, {**cand.data, "대출": loan})


# ---- 전략 점검 자료(게임 응답 → 하이쿠가 읽을 표) ------------------------------------------
CANNOT = ("의원(급여 진료 — MCP build 가 진료과를 못 받는다), 공장 · 광산 · 유정 · 발전소 · 스튜디오 · 종합병원 · 암 전문병원"
          "(매장지 · 장비 · 투입물 설정을 아직 못 한다), 온실 · 돼지 · 소 · 양식(설비 라인을 따로 산다), 시설 매각, 계약 · 수출")


def company_view(report: Mapping | None, debt: Mapping | None) -> dict:
    v = (report or {}).get("value") or {}
    last30 = (((report or {}).get("pnl") or {}).get("last30")) or {}
    return {"가치": v.get("value"), "순위": f"{v.get('rank')} / {v.get('of')}",
            "달마다 가치": [f"{m.get('month')}월 {m.get('value'):,.0f}" for m in v.get("monthly") or []
                        if isinstance(m.get("value"), (int, float))],
            "구성": v.get("breakdown"),
            "최근 30일 손익": {"매출": last30.get("revenue"), "매출 합": last30.get("totalRevenue"),
                           "비용 합": last30.get("totalCosts"), "순": last30.get("net")},
            "빚 · 담보": debt}


def facility_view(buildings, net: Mapping, economy: Mapping | None) -> list[dict]:
    raw = {b.get("id"): b for b in (economy or {}).get("buildings") or []}
    rows = []
    for b in buildings:
        crew = (raw.get(b.id) or {}).get("crew") or {}
        cost = (crew.get("monthlyCost") or 0) + ((crew.get("nurses") or {}).get("monthlyCost") or 0)
        rows.append({"id": b.id, "종류": b.type + (f"/{b.format}" if b.format else "") + (f"/{b.recipe}" if b.recipe else ""),
                     "규모": b.size, "위치": [b.x, b.y], "30일 순이익": round(net.get((b.x, b.y), 0)),
                     "가동 초기 남은 일수": b.ramp_days_left, "인원": f"{b.crew_actual}/{b.crew_max}",
                     "월 인건비": round(cost) if cost else None})
    return rows


def top_view(ranking: Mapping | None, world: Mapping | None, me: int | None, n: int = 8) -> list[dict]:
    counts = {c.get("id"): c.get("buildings") for c in (world or {}).get("companies") or []}
    return [{"순위": c.get("rank"), "회사": c.get("name"), "가치": c.get("value"), "빚": c.get("loans"),
             "시설 구성": counts.get(c.get("id"))}
            for c in ((ranking or {}).get("ranking") or []) if c.get("id") != me][:n]


def measure_view(measures: Sequence[Mapping]) -> list[dict]:
    return [{"종류": m.get("type"), "규모": m.get("size"), **({"생산품": m["recipe"]} if m.get("recipe") else {}),
             "회사": m.get("company"), "30일 순이익": m.get("profit"), "30일 매출": m.get("revenue"),
             "인원": m.get("crew"), "조사한 날": m.get("day")} for m in measures]


def economics_view(econ: Mapping[str, Mapping], n: int = 10) -> dict:
    rows = sorted(econ.items(), key=lambda kv: -(kv[1].get("월 수익률 추정") or 0))[:n]
    return {k: {"월 순이익 추정": e.get("월 순이익 추정"), "월 수익률 추정": e.get("월 수익률 추정"),
                "시장가 추이": e.get("시장가 추이(최근 기록 처음 → 지금)")} for k, e in rows}


def medical_view(medical: Mapping | None) -> dict:
    return {r.get("specialty"): f"하루 수요 {r.get('demand')} · 플레이어 시설이 받음 {r.get('playerClinics')} · "
                                f"도시 밖으로 감 {r.get('basicCare')}"
            for r in (medical or {}).get("specialties") or [] if r.get("specialty")}


def labor_view(labor: Mapping | None) -> dict:
    return {(v or {}).get("name") or k: f"월급 {v.get('wage')} · 실업률 {v.get('unemployment')}% · 미충원 {v.get('unfilled')}"
            for k, v in ((labor or {}).get("jobs") or {}).items() if isinstance(v, Mapping)}
