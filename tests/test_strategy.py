from dataclasses import replace

from baso.model import Action, Option
from baso.playbook import DEFAULT
from baso.strategy import (SEED, STRATEGY_SCHEMA, brief, debt_state, keep_strategy, loan_for, priority_keys, wanted_types,
                           with_loan)

PB = replace(DEFAULT, max_debt_ratio=0.5, loan_step=5_000_000, min_loan=500_000, loan_min_roi=0.03)
DEBT = {"빚": 0.0, "땅 · 건물 평가": 16_000_000, "담보 한도": 12_150_000, "담보 사용": 0.0, "담보 금리": 0.0737}


def cand(roi, basis="실측", cost=4_000_000, land=300_000, key="ranch:large:poultry"):
    return Option(f"invest:{key}", "x", Action("build", {}, 6, cost),
                  {"종류": key, "근거 종류": basis, "월 수익률": roi, "땅 상한": land})


def test_seed_matches_schema_and_names_buildable_keys():
    assert set(SEED) == set(STRATEGY_SCHEMA["required"])
    assert keep_strategy(SEED, PB) == {**SEED, **keep_strategy(SEED, PB)}   # 씨앗은 정규화해도 그대로
    assert all(k.count(":") == 2 for k in priority_keys(SEED))


def test_keep_strategy_clamps_debt_and_cuts_lists():
    out = keep_strategy({"판단": "x" * 2000, "방향": "y", "우선 업종": [{"이유": "r", "업종": f"k{i}"} for i in range(9)]
                         + [{"이유": "빈 업종", "업종": ""}], "피할 것": [], "빚 목표 비율": 0.9,
                         "빚 이유": "", "확인할 것": ["", "a"], "바라는 새 능력": None}, PB)
    assert len(out["판단"]) == 800 and len(out["우선 업종"]) == 6 and out["빚 목표 비율"] == 0.5
    assert out["확인할 것"] == ["a"] and out["바라는 새 능력"] == []
    assert keep_strategy({"빚 목표 비율": "많이"}, PB)["빚 목표 비율"] == 0.0
    assert keep_strategy({"빚 목표 비율": -1}, PB)["빚 목표 비율"] == 0.0
    assert keep_strategy({"빚 목표 비율": 30}, PB)["빚 목표 비율"] == 0.3                 # 퍼센트로 쓴 값


def test_brief_and_wanted_types():
    b = brief(SEED)
    assert "판단" not in b and b["우선 업종"][0].startswith("ranch:large:poultry — ")
    assert brief(None) is None
    assert wanted_types(SEED, ["farm", "oilwell", "mine", "cancer_center", "studio"]) == ["farm", "oilwell", "cancer_center"]


def test_debt_state_counts_used_loans_from_economy_not_cached_report():
    # 검토 1: 회사 보고(실행 내내 캐시)의 loans 가 아니라 날마다 새로 읽는 economy 의 대출 사용액으로 센다
    report = {"value": {"breakdown": {"land": 8e6, "buildings": 8e6, "loans": 0}}}
    econ = {"loanLimits": {"secured": {"rate": 0.07, "limit": 1e7, "used": 4e6}, "credit": {"used": 1e6}}}
    assert debt_state(report, econ) == {"빚": 5e6, "땅 · 건물 평가": 16e6, "담보 한도": 1e7, "담보 사용": 4e6, "담보 금리": 0.07}
    assert debt_state(report, {}) is None and debt_state({}, econ) is None


PB60 = replace(PB, cash_reserve=3_000_000, invest_max_cash_share=0.6)


def test_loan_covers_only_the_cash_shortfall_of_a_measured_candidate():
    # 현금 9M: 필요 현금 = 예비 3M + (4M + 0.3M) / 0.6 = 10.17M → 부족 1.17M → 10만 단위로 올려 1.2M
    assert loan_for(DEBT, 0.3, cand(0.12), 9_000_000, PB60) == 1_200_000
    assert loan_for(DEBT, 0.3, cand(0.12), 10_000_000, PB60) == 500_000                   # 최소 대출
    assert loan_for(DEBT, 0.3, cand(0.12, basis="시세로 계산한 추정(실측 아님)"), 9e6, PB60) is None
    assert loan_for(DEBT, 0.3, cand(0.02), 9e6, PB60) is None                              # 월 3% 미만
    assert loan_for(DEBT, 0.3, cand(0.12), 11_000_000, PB60) is None                      # 막히지 않았다


def test_loan_is_none_when_limits_cannot_cover_the_shortfall():
    # 검토 3: 빌려도 못 짓는 금액은 빌리지 않는다
    assert loan_for(DEBT, 0.3, cand(0.12), 6_000_000, PB60) == 4_200_000                  # 부족 4.17M ≤ 평가 16M × 30%
    assert loan_for(DEBT, 0.2, cand(0.12), 6_000_000, PB60) is None                       # 전략 목표 3.2M < 4.2M
    assert loan_for(DEBT, 0.5, cand(0.12), 3_000_000, PB60) is None                       # 부족 7.17M > 한 번 상한 5M
    assert loan_for({**DEBT, "빚": 7_500_000}, 0.9, cand(0.12), 9e6, PB60) is None        # 코드 상한 8M − 7.5M < 1.2M
    assert loan_for({**DEBT, "담보 사용": 11_500_000}, 0.9, cand(0.12), 9e6, PB60) is None  # 서버 한도 남은 65만 < 1.2M
    assert loan_for(DEBT, 0.0, cand(0.12), 9e6, PB60) is None


def test_with_loan_option_builds_after_borrowing():
    o = with_loan(cand(0.12), 1_200_000, DEBT)
    assert o.id == "invest:ranch:large:poultry+loan" and o.action.tool == "build"
    assert o.data["대출"]["금액"] == 1_200_000 and o.data["대출"]["대출 뒤 빚 비율"] == round(1.2e6 / 16e6, 3)
    assert o.summary.startswith("담보 대출 $1,200,000") and "월 이자" in o.summary
