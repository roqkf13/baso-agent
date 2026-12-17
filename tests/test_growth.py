from dataclasses import replace

import pytest

from baso.growth import block_center, block_options, cell_options, may_expand, payback_months, shop_config
from baso.model import Building, Snapshot
from baso.playbook import DEFAULT
from tests.fakes import fixture

MART = (25, 31)


def building(**kw):
    base = dict(id=1, type="shop", x=25, y=31, size="small", crew_min=5, crew_max=23, crew_target=23, crew_actual=23,
                wage_level=1.0, auto_buy=True, item_count=6, cap_limited_items=0, missed_patients=0, ramp_days_left=0)
    return Building(**{**base, **kw})


def snap(cash=30_000_000, ap=10, buildings=()):
    return Snapshot(season_id=2, day_index=0, company_id=7, cash=cash, ap_left=ap, buildings=tuple(buildings))


# 알고리즘 검사는 기본값이 바뀌어도 흔들리지 않게 마트 기준 플레이북을 명시한다
PB = replace(DEFAULT, shop_kind="mart", shop_cost=4_000_000, est_shop_net_per_month=60_000, min_shop_distance=13,
             max_land_price=600_000, max_shops=4,
             shop_items=("cereal", "cooking_oil", "cola", "cookie", "chips", "detergent"))
FAST = replace(PB, est_shop_net_per_month=200_000)   # 회수 0.2 × 4백만 ÷ 20만 = 4개월


def test_block_center():
    assert block_center("D3") == (25, 35) and block_center("A1") == (5, 5) and block_center("J10") == (95, 95)


def test_block_options_ranked_by_flow_skip_near_shops_and_end_with_hold():
    opts = block_options(fixture("map_overview.json"), [MART], PB, skip={"C5"})
    # D3(거리 4) · D4(거리 10)는 내 마트와 13칸 안이라 제외, B1 은 유동 0, C5 는 이미 본 블록
    assert [o.id for o in opts] == ["survey:D5", "survey:E5", "survey:A1", "hold"]
    d5 = opts[0]
    assert d5.action.tool == "survey_block" and d5.action.args == {"block": "D5"} and d5.action.ap == 3
    assert d5.data["avgDay"] == 205 and d5.data["avgNight"] == 100 and d5.data["내 상점까지"] == 20
    assert opts[-1].action is None


def test_block_options_without_shops_has_no_distance():
    opts = block_options(fixture("map_overview.json"), [], PB, n=2)
    assert [o.id for o in opts] == ["survey:D5", "survey:C5", "hold"]
    assert opts[0].data["내 상점까지"] is None


def test_cell_options_flow_under_price_cap_with_npc_premium():
    opts = cell_options(fixture("survey.json"), [MART, (61, 45)], PB)
    # road · owned 제외, (43,30) npc 200 → 75만 > 60만 제외, (49,39) 는 (61,45) 상점과 거리 12
    assert [o.id for o in opts] == ["buy:42,30", "buy:47,38", "buy:41,30", "hold"]
    npc = opts[0]
    assert npc.action.tool == "buy_land"
    assert npc.action.args == {"x": 42, "y": 30, "maxPrice": 489_600}
    assert (npc.action.ap, npc.action.cost) == (2, 480_000)
    assert npc.data["값"] == 480_000 and npc.data["태그"] == "npc" and npc.data["회수 개월"] == pytest.approx(13.33, abs=0.01)
    # 유동이 같으면(150) 싼 칸 먼저: (47,38) 22만5천 → (41,30) 25만
    assert opts[1].action.cost == 225_000 and opts[2].action.cost == 250_000


def test_cell_options_only_hold_when_all_too_expensive():
    opts = cell_options(fixture("survey.json"), [MART], replace(PB, max_land_price=100_000))
    assert [o.id for o in opts] == ["hold"]


def test_shop_config_prices_from_retail_base():
    cfg = shop_config(1797, fixture("catalog.json"), 23, replace(PB, shop_price_mul=1.05))
    assert cfg == {"buildingId": 1797,
                   "items": [{"item": "cereal", "price": 8.4}, {"item": "cola", "price": 3.6}, {"item": "chips", "price": 1.41}],
                   "autoBuy": True, "crewTarget": 23, "wageLevel": 1.0}
    assert shop_config(1, fixture("catalog.json"), 3, replace(PB, shop_crew_target=2))["crewTarget"] == 2


def test_shop_config_raises_when_no_item_in_catalog():
    with pytest.raises(ValueError):
        shop_config(1, {"items": [{"key": "iron", "basePrice": 100}]}, 3, PB)


def test_payback_months():
    assert payback_months(PB) == pytest.approx(13.333, abs=0.001)
    assert payback_months(FAST) == pytest.approx(4.0)


def test_may_expand_true_for_fresh_company():
    ok, why = may_expand(snap(), {}, FAST, horizon_days=210)
    assert ok, why


def test_may_expand_false_below_reserve():
    ok, why = may_expand(snap(cash=6_000_000), {}, FAST, horizon_days=210)
    assert not ok and "현금" in why


def test_may_expand_allows_ramping_shop_when_net_positive():
    # 실험 5 · 6: 값을 맞춘 가게는 가동 초기에도 흑자 — 가동 초기 대신 30일 순이익이 관문이다
    ok, why = may_expand(snap(buildings=[building(ramp_days_left=10)]), {MART: 5_000}, FAST, horizon_days=210)
    assert ok, why


def test_may_expand_false_while_new_shop_losing():
    ok, why = may_expand(snap(buildings=[building(ramp_days_left=29)]), {MART: -300}, FAST, horizon_days=210)
    assert not ok and "순이익" in why


def test_may_expand_false_when_ap_short():
    ok, why = may_expand(snap(ap=8), {}, FAST, horizon_days=210)
    assert not ok and "행동력" in why


def test_may_expand_false_when_existing_net_negative():
    ok, why = may_expand(snap(buildings=[building()]), {MART: -10_000}, FAST, horizon_days=210)
    assert not ok and "순이익" in why


def test_may_expand_false_at_max_shops():
    shops = [building(id=i, x=i * 20) for i in range(4)]
    ok, why = may_expand(snap(buildings=shops), {}, FAST, horizon_days=210)
    assert not ok and "상점 수" in why


def test_may_expand_false_when_payback_exceeds_horizon():
    ok, why = may_expand(snap(), {}, PB, horizon_days=210)
    assert not ok and "회수" in why


def test_default_playbook_is_convenience_from_experiments():
    # 실험 5 · 6(log/2026-12-17.md): 편의점 회수 약 3개월 < 마트 약 9개월
    assert DEFAULT.shop_kind == "convenience" and DEFAULT.shop_cost == 300_000
    assert DEFAULT.min_shop_distance == 7 and len(DEFAULT.shop_items) <= 4
    assert payback_months(DEFAULT) <= 4


def test_may_expand_false_while_bought_land_unbuilt():
    ok, why = may_expand(snap(), {}, FAST, horizon_days=210, idle_lots=1)
    assert not ok and "못 지은" in why


def test_cell_options_tell_land_is_valued_at_price():
    # 리허설 실측(2026-12-17): NPC 칸 6개 매입가 합 2,919,901 → 랭킹의 땅 평가 2,959,885 — 웃돈도 가치에 그대로 들어간다.
    # 이 사실이 없으니 하이쿠가 「1.5배 값을 정당화할 근거가 없다」며 관망을 되풀이했다.
    npc = cell_options(fixture("survey.json"), [MART, (61, 45)], PB)[0]
    assert npc.data["짓는 순간 가치 손실"] == 0.2 * PB.shop_cost
    assert npc.data["가게 월 순이익 추정"] == PB.est_shop_net_per_month
    assert "산 값" in npc.data["땅 평가"]
    assert "평가도 그 값" in npc.summary
    # 사고 나서 코드가 바로 짓는다는 것도 알려 준다 — 없으니 「매입 칸 자체는 순이익을 안 만든다」며 관망했다(재현)
    assert "사서 바로" in npc.summary and "짓" in npc.summary
    assert npc.data["매입 뒤"].startswith("같은 날")


def test_may_expand_counts_only_shop_profit():
    # 실제 회사(노을해파리제작소)는 의원 적자가 크다 — 상점 확장 여부는 상점 순이익으로 본다
    clinic = building(id=2, type="clinic", x=44, y=48)
    ok, why = may_expand(snap(buildings=[building(), clinic]), {(25, 31): 5_000, (44, 48): -39_000}, FAST,
                         horizon_days=210)
    assert ok, why


def test_may_expand_judges_by_shops_of_the_format_it_builds():
    conv = replace(PB, shop_kind="convenience")
    mart = building(id=1, x=25, y=31, format="mart")
    store = building(id=2, x=34, y=39, format="convenience")
    net = {(25, 31): -31_501, (34, 39): 18_389}       # 실제 회사 30일(2026-12-17)
    ok, why = may_expand(snap(buildings=[mart, store]), net, replace(conv, est_shop_net_per_month=200_000),
                         horizon_days=210)
    assert ok, why
    ok, why = may_expand(snap(buildings=[mart, store]), {(25, 31): 5_000, (34, 39): -100},
                         replace(conv, est_shop_net_per_month=200_000), horizon_days=210)
    assert not ok and "convenience" in why


def test_block_options_tell_survey_leads_to_build_same_day():
    # 실제 회사 시험(2026-12-17): 「조사뿐이라 건설로 이어지지 않는다」며 관망 — 다음 단계가 선택지에 없었다
    o = block_options(fixture("map_overview.json"), [], PB, n=1)[0]
    assert "같은 날" in o.summary
    assert o.data["조사 뒤"].startswith("살 만한 칸이 있으면")
