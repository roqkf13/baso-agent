from dataclasses import replace

import pytest

from baso.invest import (fresh_measures, invest_options, measure_from, samples, scout_options, spec_cost, spec_name)
from baso.model import Building, Snapshot, Spec
from baso.playbook import DEFAULT
from tests.fakes import fixture

RULES = fixture("rules.json")
BEAUTY_L = Spec("beauty_clinic", "", "large")
BEAUTY_S = Spec("beauty_clinic", "", "small")
PLASTIC_L = Spec("plastic_surgery", "", "large")
CONV = Spec("shop", "convenience", "small")
PB = replace(DEFAULT, cash_reserve=3_000_000, max_land_price=600_000, invest_max_cash_share=0.5, max_shops=12,
             measure_min_days=20, measure_max_age_days=90)


def shop(i, x, y, fmt="convenience", ramp=0):
    return Building(id=i, type="shop", x=x, y=y, size="small", crew_min=2, crew_max=6, crew_target=6, crew_actual=6,
                    wage_level=1.0, auto_buy=True, item_count=4, cap_limited_items=0, missed_patients=0,
                    ramp_days_left=ramp, format=fmt)


def snap(cash=17_000_000, buildings=(), day=200, ap=10):
    return Snapshot(season_id=2, day_index=day, company_id=61, cash=cash, ap_left=ap, buildings=tuple(buildings))


def measure(x, y, typ, size, profit, day=190, days=30, company="새벽풍차공방"):
    return {"day": day, "x": x, "y": y, "type": typ, "size": size, "company": company, "companyId": 50,
            "revenue": profit * 3, "profit": profit, "crew": 10, "daysWithData": days, "asOfDay": day}


def test_spec_cost_and_name_from_rules():
    assert spec_cost(RULES, BEAUTY_L) == 600_000
    assert spec_cost(RULES, BEAUTY_S) == pytest.approx(90_000)
    assert spec_cost(RULES, Spec("plastic_surgery", "", "medium")) == pytest.approx(1_160_000)
    assert spec_cost(RULES, CONV) == 300_000 and spec_cost(RULES, Spec("shop", "mart", "small")) == 4_000_000
    assert spec_cost(RULES, Spec("hospital", "", "large")) is None
    assert spec_name(RULES, BEAUTY_L) == "대형 피부·미용 클리닉(체인 거점)" and spec_name(RULES, CONV) == "편의점"


def test_spec_key_and_build_args():
    assert BEAUTY_L.key == "beauty_clinic:large" and CONV.key == "shop:convenience:small"
    assert BEAUTY_L.build_args(3, 4) == {"x": 3, "y": 4, "type": "beauty_clinic", "size": "large"}
    assert CONV.build_args(3, 4) == {"x": 3, "y": 4, "type": "shop", "kind": "convenience", "size": "small"}


def test_samples_use_own_steady_facilities_and_long_enough_surveys():
    s = snap(buildings=[shop(1, 10, 10), shop(2, 20, 20, ramp=5), shop(3, 30, 30, fmt="mart")])
    net = {(10, 10): 18_000, (20, 20): 400, (30, 30): 12_000}
    own = samples(CONV, s, net, [], 20)
    assert [x["30일 순이익"] for x in own] == [18_000]          # 가동 초기 · 다른 형식은 뺀다
    got = samples(BEAUTY_L, s, net, [measure(14, 26, "beauty_clinic", "large", 221_390),
                                     measure(15, 26, "beauty_clinic", "large", 99_000, days=8)], 20)
    assert [x["30일 순이익"] for x in got] == [221_390] and got[0]["출처"] == "새벽풍차공방"


def test_invest_options_rank_measured_by_monthly_return_then_unmeasured_and_end_with_hold():
    s = snap(buildings=[shop(1, 10, 10), shop(2, 40, 40)])
    net = {(10, 10): 18_000, (40, 40): 18_000}
    ms = [measure(14, 26, "beauty_clinic", "large", 221_390), measure(20, 24, "plastic_surgery", "large", 388_863)]
    opts, excluded = invest_options([CONV, BEAUTY_S, BEAUTY_L, PLASTIC_L], RULES, s, net, ms, PB, horizon_days=2000)
    assert [o.id for o in opts] == ["invest:beauty_clinic:large", "invest:plastic_surgery:large",
                                    "invest:shop:convenience:small", "invest:beauty_clinic:small", "hold"]
    best = opts[0]
    assert best.data["월 순이익 추정"] == 221_390 and best.data["월 수익률"] == pytest.approx(221_390 / 600_000, abs=1e-3)
    assert best.data["가치 손실 회수 개월"] == pytest.approx(0.2 * 600_000 / 221_390, abs=0.01)
    assert "600,000" in best.summary and "221,390" in best.summary
    small = opts[3]
    assert small.data["월 순이익 추정"] is None and "실측 없음" in small.summary
    assert small.data["같은 종류 다른 규모 실측"] == {"large": {"월 순이익 중앙값": 221_390, "표본": 1}}
    assert best.action.ap == 9 and best.action.cost == 600_000
    assert excluded == {}


def test_invest_options_leave_out_what_cash_or_shop_limit_cannot_take():
    s = snap(cash=6_000_000, buildings=[shop(i, i * 10, 0) for i in range(1, 3)])
    pb = replace(PB, max_shops=2)
    opts, excluded = invest_options([CONV, BEAUTY_L, PLASTIC_L], RULES, s, {}, [], pb, horizon_days=2000)
    assert [o.id for o in opts] == ["invest:beauty_clinic:large", "hold"]
    assert "상한" in excluded["shop:convenience:small"]
    assert "예비금" in excluded["plastic_surgery:large"]          # 2,000,000 + 600,000 > (6,000,000 − 3,000,000) × 0.5 ≥ 600,000 + 600,000


def test_invest_options_drop_measured_spec_that_cannot_pay_back_in_time():
    ms = [measure(20, 24, "plastic_surgery", "large", 10_000)]   # 회수 0.2 × 2,000,000 ÷ 10,000 = 40개월
    opts, excluded = invest_options([PLASTIC_L], RULES, snap(), {}, ms, PB, horizon_days=300)
    assert [o.id for o in opts] == ["hold"] and "회수" in excluded["plastic_surgery:large"]


def test_invest_options_carry_market_for_medical():
    market = {"elective": {"beauty_clinic": {"refPrice": 125, "perDoctorDaily": 15}},
              "specialties": [{"specialty": "beauty_clinic", "demand": 1663, "playerClinics": 1203, "basicCare": 460}]}
    opts, _ = invest_options([BEAUTY_L], RULES, snap(), {}, [], PB, horizon_days=2000, market=market)
    m = opts[0].data["시장"]
    assert m["어제 수요"] == 1663 and m["플레이어 시설이 받음"] == 1203 and m["도시 밖으로 감"] == 460
    assert m["참고가"] == 125 and m["의사 1명 하루 처리"] == 15


def test_fresh_measures_keep_latest_per_place_within_age():
    ms = [measure(1, 1, "beauty_clinic", "large", 1, day=150), measure(1, 1, "beauty_clinic", "large", 2, day=180),
          measure(2, 2, "beauty_clinic", "large", 3, day=150), measure(3, 3, "beauty_clinic", "large", 4, day=100)]
    got = fresh_measures(ms, day=200, pb=PB)
    assert [m["profit"] for m in got] == [2, 3]


def test_measures_from_previous_season_are_not_fresh_and_do_not_block_scouting():
    # 시즌이 다시 시작돼 게임 일이 0 부터 — 지난 시즌(1300일대) 실측이 「미래 값」으로 남아 새 시즌 조사를 막았다(2026-12-19)
    old = [measure(9, 9, "ranch", "large", 5, day=1300, days=60)]
    assert fresh_measures(old, day=80, pb=PB) == []
    assert fresh_measures([measure(9, 9, "ranch", "large", 5, day=81)], day=80, pb=PB)   # 하루 앞선 기록은 그대로
    world = {"buildings": [{"id": 1, "x": 9, "y": 9, "type": "ranch", "size": "large", "companyId": 50}]}
    opts = scout_options(RANKING, world, 61, [], old, day=80, pb=PB)
    assert any("(9,9)" in o.summary for o in opts)


RANKING = {"ranking": [{"rank": 1, "id": 50, "name": "새벽풍차공방", "value": 55_000_000},
                       {"rank": 2, "id": 40, "name": "햇살도토리제작소", "value": 45_000_000},
                       {"rank": 10, "id": 61, "name": "노을해파리제작소", "value": 28_000_000}]}
WORLD = {"buildings": [
    {"id": 1, "x": 20, "y": 24, "type": "plastic_surgery", "companyId": 50, "size": "large", "closed": 0},
    {"id": 2, "x": 21, "y": 24, "type": "plastic_surgery", "companyId": 50, "size": "large", "closed": 0},
    {"id": 3, "x": 14, "y": 26, "type": "beauty_clinic", "companyId": 40, "size": "large", "closed": 0},
    {"id": 4, "x": 9, "y": 33, "type": "shop", "companyId": 40, "size": "small", "closed": 0},
    {"id": 5, "x": 5, "y": 5, "type": "beauty_clinic", "companyId": 61, "size": "small", "closed": 0},
    {"id": 6, "x": 6, "y": 6, "type": "beauty_clinic", "companyId": 40, "size": "medium", "closed": 1}]}


def test_scout_options_one_facility_per_unmeasured_kind_from_top_companies():
    opts = scout_options(RANKING, WORLD, 61, [], [], 200, PB)
    assert [o.id for o in opts] == ["scout:20,24", "scout:14,26"]          # 순위 순, 같은 종류 · 규모는 하나만
    assert opts[0].action.tool == "survey_facility" and opts[0].action.args == {"x": 20, "y": 24}
    assert opts[0].action.ap == 2 and "새벽풍차공방" in opts[0].summary


def test_scout_options_skip_kinds_already_measured():
    ms = [measure(20, 24, "plastic_surgery", "large", 388_863, day=190)]
    opts = scout_options(RANKING, WORLD, 61, [], ms, 200, PB)
    assert [o.id for o in opts] == ["scout:14,26"]


def test_scout_does_not_resurvey_a_facility_it_just_surveyed():
    # 실제 회사(2026-12-17): 지은 지 며칠 된 과수원(실적 4~7일)을 「실측 없음」으로 보고 날마다 다시 조사했다(행동력 낭비)
    young = [measure(20, 24, "plastic_surgery", "large", -7_562, day=195) | {"daysWithData": 4}]
    opts = scout_options(RANKING, WORLD, 61, [], young, 200, PB)
    assert [o.id for o in opts] == ["scout:21,24", "scout:14,26"]                               # 같은 종류의 다른 시설
    later = scout_options(RANKING, WORLD, 61, [], young, 195 + PB.rescout_days, PB)
    assert "scout:20,24" in [o.id for o in later]                                               # 실적이 쌓였을 때쯤 다시


def test_fruit_measure_is_turned_into_a_yearly_average_and_offseason_window_is_dropped():
    from baso.invest import samples
    from tests.test_produce import SEASONAL
    grape = {"day": 281, "x": 36, "y": 60, "type": "orchard", "size": "medium", "recipe": "grape", "company": "남",
             "revenue": 843_511, "profit": 770_987, "crew": 8, "daysWithData": 30, "asOfDay": 281}
    off = grape | {"x": 37, "revenue": 0, "profit": -59_437, "asOfDay": 200, "day": 200}
    smp = samples(Spec("orchard", "", "medium", "grape"), snap(), {}, [grape, off], 20, catalog=SEASONAL)
    assert len(smp) == 1                                                        # 수확이 없던 30일은 연평균을 모른다
    w = 18 * 7 / 30
    assert smp[0]["30일 순이익"] == round(770_987 - 843_511 + 843_511 / w)      # 매출만 수확 배율로 나눈다(근사)
    assert smp[0]["실제 30일 순이익"] == 770_987 and smp[0]["수확 배율(그 30일 평균)"] == round(w, 2)
    plain = samples(Spec("orchard", "", "medium", "grape"), snap(), {}, [grape], 20)
    assert plain[0]["30일 순이익"] == 770_987                                    # 카탈로그가 없으면 그대로


def test_measure_from_survey_result():
    res = {"x": 20, "y": 24, "type": "plastic_surgery", "company": "새벽풍차공방", "companyId": 50, "size": "large",
           "asOfDay": 165, "revenue": 1339897, "profit": 388863, "daysWithData": 30, "crew": 13, "note": "…"}
    m = measure_from(res, 166)
    assert m == {"day": 166, "x": 20, "y": 24, "type": "plastic_surgery", "size": "large", "company": "새벽풍차공방",
                 "companyId": 50, "revenue": 1339897, "profit": 388863, "crew": 13, "daysWithData": 30, "asOfDay": 165}
    assert measure_from("text", 1) is None and measure_from({"x": 1}, 1) is None


def clinic(actual, ramp=60, cmin=6):
    return Building(id=9, type="beauty_clinic", x=50, y=50, size="large", crew_min=cmin, crew_max=10, crew_target=10,
                    crew_actual=actual, wage_level=1.3, auto_buy=None, item_count=0, cap_limited_items=0,
                    missed_patients=0, ramp_days_left=ramp)


def test_invest_options_wait_until_same_kind_medical_reaches_minimum_crew():
    # 의사는 모자란다 — 먼저 지은 같은 종류가 최소 인원을 못 채웠으면 겹쳐 짓지 않는다(실제 회사: 지은 날 의사 0/10)
    ms = [measure(14, 26, "beauty_clinic", "large", 221_390)]
    opts, excluded = invest_options([BEAUTY_S, BEAUTY_L, PLASTIC_L], RULES, snap(buildings=[clinic(actual=2)]), {}, ms,
                                    PB, horizon_days=2000)
    assert [o.id for o in opts] == ["invest:plastic_surgery:large", "hold"]
    assert "최소 인원 2/6" in excluded["beauty_clinic:large"] and "beauty_clinic:small" in excluded


def test_invest_options_allow_same_kind_once_minimum_crew_is_hired_even_while_ramping():
    # 가동 초기는 약 90게임일(실제 3시간) — 그동안 내내 막으면 현금이 논다. 막을 이유는 「의사를 못 구하는 것」이다
    ms = [measure(14, 26, "beauty_clinic", "large", 221_390)]
    opts, excluded = invest_options([BEAUTY_L], RULES, snap(buildings=[clinic(actual=6, ramp=80)]), {}, ms, PB,
                                    horizon_days=2000)
    assert [o.id for o in opts] == ["invest:beauty_clinic:large", "hold"] and excluded == {}


# ---- 1차 생산(2026-12-17 운영 전략) -------------------------------------------------
RULES_P = {**RULES, "buildings": {**RULES["buildings"], "ranch": {"cost": 4_000_000, "monthly": 130_000},
                                  "farm": {"cost": 5_000_000, "monthly": 130_000}},
           "production": {**RULES["production"], "facilitySizes": {"large": {"output": 1, "cost": 1, "monthly": 1}}}}
POULTRY = Spec("ranch", "", "large", "poultry")
CORN = Spec("farm", "", "large", "corn")
ECON = {POULTRY.key: {"월 순이익 추정": 320_000, "월 수익률 추정": 0.08},
        CORN.key: {"월 순이익 추정": 240_000, "월 수익률 추정": 0.048}}


def ranch(i, recipe="poultry", ramp=0):
    return Building(id=i, type="ranch", x=i, y=1, size="large", crew_min=10, crew_max=30, crew_target=30,
                    crew_actual=30, wage_level=1.0, auto_buy=None, item_count=0, cap_limited_items=0,
                    missed_patients=0, ramp_days_left=ramp, recipe=recipe)


def test_production_cost_and_name():
    assert spec_cost(RULES_P, POULTRY) == 4_000_000
    assert spec_name(RULES_P, POULTRY) == "대형 목장(poultry)"


def test_estimate_ranks_after_measured_and_before_unknown_and_is_labelled():
    ms = [measure(14, 26, "beauty_clinic", "large", 221_390)]
    opts, _ = invest_options([BEAUTY_L, CORN, POULTRY, PLASTIC_L], RULES_P, snap(), {}, ms, PB, 2000, econ=ECON)
    assert [o.id for o in opts] == ["invest:beauty_clinic:large", "invest:ranch:large:poultry",
                                    "invest:farm:large:corn", "invest:plastic_surgery:large", "hold"]
    p = opts[1]
    assert p.data["근거 종류"].startswith("시세로 계산한 추정") and p.data["월 순이익 추정"] == 320_000
    assert "실측 아님" in p.summary and p.data["시세 계산"] == ECON[POULTRY.key]
    assert p.action.args == {"type": "ranch", "size": "large", "recipe": "poultry"} and p.action.ap == 6
    assert opts[0].data["근거 종류"] == "실측"


def test_measured_production_must_match_recipe():
    egg = {**measure(2, 26, "ranch", "large", 483_039), "recipe": "poultry"}
    pig = {**measure(3, 26, "ranch", "large", 90_000), "recipe": "pig"}
    opts, _ = invest_options([POULTRY], RULES_P, snap(), {}, [egg, pig], PB, 2000, econ=ECON)
    assert opts[0].data["근거 종류"] == "실측" and opts[0].data["월 순이익 추정"] == 483_039


def test_same_recipe_cap_and_ap_and_rural_land():
    s = snap(buildings=[ranch(1), ranch(2), ranch(3)], ap=7)
    opts, excluded = invest_options([POULTRY, CORN, BEAUTY_L], RULES_P, s, {}, [], PB, 2000, econ=ECON, ap=7)
    assert "같은 품목(poultry)" in excluded[POULTRY.key]
    assert "행동력 7 < 9" in excluded[BEAUTY_L.key]             # 의료는 블록 조사까지 9, 1차 생산은 6
    assert [o.id for o in opts] == ["invest:farm:large:corn", "hold"]
    assert opts[0].data["땅 상한"] == PB.max_rural_land_price


def test_scout_includes_kinds_we_cannot_build_and_prefers_strategy_kinds():
    world = {"buildings": WORLD["buildings"] + [
        {"id": 7, "x": 80, "y": 40, "type": "farm", "companyId": 40, "size": "large", "closed": 0},
        {"id": 8, "x": 51, "y": 95, "type": "oilwell", "companyId": 50, "size": "large", "closed": 0}]}
    opts = scout_options(RANKING, world, 61, [], [], 200, replace(PB, scout_options_n=10))
    assert [o.id for o in opts] == ["scout:20,24", "scout:51,95", "scout:14,26", "scout:80,40"]
    opts = scout_options(RANKING, world, 61, ["farm"], [], 200, replace(PB, scout_options_n=1))
    assert [o.id for o in opts] == ["scout:80,40"]


def test_measure_from_keeps_recipe():
    res = {"x": 2, "y": 26, "type": "ranch", "size": "large", "recipe": "poultry", "profit": 483_039, "revenue": 578_030,
           "daysWithData": 30, "crew": 30, "asOfDay": 252}
    assert measure_from(res, 252)["recipe"] == "poultry"
