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


FAST = replace(DEFAULT, est_shop_net_per_month=200_000)   # 회수 0.2 × 4백만 ÷ 20만 = 4개월


def test_block_center():
    assert block_center("D3") == (25, 35) and block_center("A1") == (5, 5) and block_center("J10") == (95, 95)


def test_block_options_ranked_by_flow_skip_near_shops_and_end_with_hold():
    opts = block_options(fixture("map_overview.json"), [MART], DEFAULT, skip={"C5"})
    # D3(거리 4) · D4(거리 10)는 내 마트와 13칸 안이라 제외, B1 은 유동 0, C5 는 이미 본 블록
    assert [o.id for o in opts] == ["survey:D5", "survey:E5", "survey:A1", "hold"]
    d5 = opts[0]
    assert d5.action.tool == "survey_block" and d5.action.args == {"block": "D5"} and d5.action.ap == 3
    assert d5.data["avgDay"] == 205 and d5.data["avgNight"] == 100 and d5.data["내 상점까지"] == 20
    assert opts[-1].action is None


def test_block_options_without_shops_has_no_distance():
    opts = block_options(fixture("map_overview.json"), [], DEFAULT, n=2)
    assert [o.id for o in opts] == ["survey:D5", "survey:C5", "hold"]
    assert opts[0].data["내 상점까지"] is None


def test_cell_options_flow_under_price_cap_with_npc_premium():
    opts = cell_options(fixture("survey.json"), [MART, (61, 45)], DEFAULT)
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
    opts = cell_options(fixture("survey.json"), [MART], replace(DEFAULT, max_land_price=100_000))
    assert [o.id for o in opts] == ["hold"]


def test_shop_config_prices_from_retail_base():
    cfg = shop_config(1797, fixture("catalog.json"), 23, DEFAULT)
    assert cfg == {"buildingId": 1797,
                   "items": [{"item": "cereal", "price": 8.4}, {"item": "cola", "price": 3.6}, {"item": "chips", "price": 1.41}],
                   "autoBuy": True, "crewTarget": 23, "wageLevel": 1.0}
    assert shop_config(1, fixture("catalog.json"), 3, replace(DEFAULT, shop_crew_target=2))["crewTarget"] == 2


def test_shop_config_raises_when_no_item_in_catalog():
    with pytest.raises(ValueError):
        shop_config(1, {"items": [{"key": "iron", "basePrice": 100}]}, 3, DEFAULT)


def test_payback_months():
    assert payback_months(DEFAULT) == pytest.approx(13.333, abs=0.001)
    assert payback_months(FAST) == pytest.approx(4.0)


def test_may_expand_true_for_fresh_company():
    ok, why = may_expand(snap(), {}, FAST, horizon_days=210)
    assert ok, why


def test_may_expand_false_below_reserve():
    ok, why = may_expand(snap(cash=6_000_000), {}, FAST, horizon_days=210)
    assert not ok and "현금" in why


def test_may_expand_false_while_ramping():
    ok, why = may_expand(snap(buildings=[building(ramp_days_left=10)]), {MART: 50_000}, FAST, horizon_days=210)
    assert not ok and "가동 초기" in why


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
    ok, why = may_expand(snap(), {}, DEFAULT, horizon_days=210)
    assert not ok and "회수" in why
