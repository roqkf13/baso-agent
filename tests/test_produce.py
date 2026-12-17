from dataclasses import replace

import pytest

from baso.model import Spec
from baso.playbook import DEFAULT
from baso.produce import (block_name, blocks_near_gates, economics, free_recipes, land_options, parse_io,
                          production_config, production_specs)

PB = replace(DEFAULT, production_types=("farm", "ranch"), production_sizes=("large",), production_top_n=2,
             max_rural_land_price=300_000, land_slack=2.0)
RULES = {
    "buildings": {"farm": {"cost": 5_000_000, "monthly": 130_000}, "ranch": {"cost": 4_000_000, "monthly": 130_000}},
    "production": {"facilitySizes": {"large": {"output": 1, "cost": 1, "monthly": 1},
                                     "medium": {"output": 0.42, "cost": 0.5, "monthly": 0.48}},
                   "batchesPerDay": {"farm": 6, "ranch": 3}},
    "facilities": {"farm": {"lines": {"field": {"cost": 0},
                                      "greenhouse": {"cost": 18_000_000, "recipes": ["strawberry"]}}},
                   "ranch": {"lines": {"poultry": {"cost": 0, "recipes": ["poultry"]},
                                       "cattle": {"cost": 13_000_000, "recipes": ["cattle"]}}}},
}
CATALOG = {"recipes": [
    {"key": "corn", "facility": "farm", "in": "electricity×0.2", "out": "corn×15"},
    {"key": "strawberry", "facility": "farm", "in": "electricity×0.5", "out": "strawberry×3000"},
    {"key": "poultry", "facility": "ranch", "in": "electricity×0.5", "out": "chicken×550+egg×300"},
    {"key": "cattle", "facility": "ranch", "in": "wheat×12+electricity×0.5", "out": "beef×500"},
    {"key": "flour", "facility": "factory", "in": "wheat×1", "out": "flour×1"},
]}


def item(key, sell, buy=None, hist=None, state=None):
    return {"key": key, "spotSell": sell, "spotBuy": buy or sell * 1.2, "price": sell * 1.1,
            "history": hist or [[1, sell * 1.1]], **({"state": state} if state else {})}


MARKET = {"items": [item("corn", 160), item("electricity", 100, 130), item("chicken", 7), item("egg", 6.5),
                    item("strawberry", 1.7), item("beef", 9), item("wheat", 240)]}
LABOR = {"jobs": {"primary": {"wage": 2200}}}


def test_parse_io():
    assert parse_io("wheat×12+electricity×0.5") == {"wheat": 12.0, "electricity": 0.5}
    assert parse_io("") == {}


def test_free_recipes_drop_lines_that_cost_extra():
    got = free_recipes(RULES, CATALOG, ("farm", "ranch"))
    assert got == {"farm": ["corn"], "ranch": ["poultry"]}   # 온실 딸기 · 소는 라인을 사야 한다


def test_economics_counts_revenue_inputs_opex_and_payroll():
    e = economics(Spec("ranch", "", "large", "poultry"), RULES, CATALOG, MARKET, LABOR, PB)
    # 하루 3배치: 닭 1,650 × 7 + 달걀 900 × 6.5 = 17,400 / 전기 1.5 × 130 = 195
    assert e["하루 산출"] == {"chicken": 1650.0, "egg": 900.0}
    assert e["월 매출 추정"] == 522_000 and e["월 투입비 추정(전기 등)"] == 5_850
    assert e["월 운영비"] == 130_000 and e["월 인건비 추정"] == 30 * 2200
    assert e["월 순이익 추정"] == 522_000 - 5_850 - 130_000 - 66_000
    assert e["월 수익률 추정"] == round(e["월 순이익 추정"] / 4_000_000, 4)


def test_economics_none_when_a_price_or_crew_is_unknown():
    assert economics(Spec("ranch", "", "large", "poultry"), RULES, CATALOG, {"items": [item("chicken", 7)]},
                     LABOR, PB) is None
    assert economics(Spec("ranch", "", "medium", "poultry"), RULES, CATALOG, MARKET, LABOR, PB) is None   # 중형 인원 실측 없음


def test_economics_shows_trend_and_shortage():
    m = {"items": [*MARKET["items"][1:], item("corn", 160, hist=[[1, 120.0], [2, 176.0]], state="short")]}
    e = economics(Spec("farm", "", "large", "corn"), RULES, CATALOG, m, LABOR, PB)
    assert e["시장가 추이(최근 기록 처음 → 지금)"]["corn"].startswith("120.00 → 176.00") and "부족" in \
        e["시장가 추이(최근 기록 처음 → 지금)"]["corn"]


def test_production_specs_top_n_plus_kept():
    specs, econ = production_specs(RULES, CATALOG, MARKET, LABOR, replace(PB, production_top_n=1))
    assert [s.key for s in specs] == ["ranch:large:poultry"]   # 닭이 옥수수보다 수익률이 높다
    assert set(econ) == {"ranch:large:poultry", "farm:large:corn"}
    specs, _ = production_specs(RULES, CATALOG, MARKET, LABOR, replace(PB, production_top_n=1),
                                keep=("farm:large:corn",))
    assert [s.key for s in specs] == ["ranch:large:poultry", "farm:large:corn"]


def test_spec_key_carries_recipe_but_build_args_do_not():
    sp = Spec("ranch", "", "large", "poultry")
    assert sp.key == "ranch:large:poultry"
    assert sp.build_args(1, 2) == {"x": 1, "y": 2, "type": "ranch", "size": "large"}


def test_block_name_and_blocks_near_gates():
    assert block_name(0, 30) == "D1" and block_name(46, 99) == "J5"
    ov = {"size": 100, "gates": [{"name": "B", "x": 0, "y": 30}]}
    near = blocks_near_gates(ov, 3)
    assert near[0] == "D1" and len(near) == 3 and set(near) <= {"C1", "D1", "E1", "C2", "D2", "E2"}


BLOCK = {"cols": ["x", "y", "sub", "land", "day", "night", "tags", "surveyedLand"], "cells": [
    [0, 30, "outskirts", 13, 3, 3, "road", None],
    [1, 31, "outskirts", 15, 3, 3, "build:shop/farm/orchard/ranch", None],
    [5, 33, "farm", 14, 9, 6, "build:shop/farm/ranch", None],
    [2, 31, "outskirts", 15, 3, 3, "owner:48 building:ranch build:farm/ranch", None],
    [3, 32, "outskirts", 12, 3, 3, "npc build:farm/ranch", None],
    [4, 34, "house", 200, 9, 6, "vacant build:shop/farm/ranch", None],
    [6, 36, "forest", 10, 1, 1, "res:timber build:shop/lumber", None],
]}
OV = {"gates": [{"name": "인근 도시 B", "x": 0, "y": 30}]}


def test_land_options_buildable_unowned_cells_nearest_gate_first():
    opts = land_options({"D1": BLOCK}, OV, Spec("ranch", "", "large", "poultry"), "대형 목장(poultry)",
                        4_000_000, 300_000, PB, n=3)
    ids = [o.id for o in opts]
    assert ids == ["buy:1,31", "buy:3,32", "buy:5,33", "hold"]   # 도로 · 남의 땅 · 비싼 칸(50만) · 목장 못 짓는 칸은 뺀다
    first = opts[0]
    assert first.action.tool == "buy_land" and first.action.args == {"x": 1, "y": 31, "maxPrice": 75_000}
    assert opts[1].action.cost == 12 * 2500 * 1.5                    # NPC 칸은 1.5배


def test_land_options_orchard_needs_orchard_tag():
    opts = land_options({"D1": BLOCK}, OV, Spec("orchard", "", "large", "peach"), "과수원", 4_000_000, None, PB)
    assert [o.id for o in opts] == ["buy:1,31", "hold"]


def test_production_config():
    assert production_config(9, "poultry", 30, PB) == {"buildingId": 9, "recipe": "poultry", "autoSell": True,
                                                        "crewTarget": 30, "wageLevel": PB.production_wage_level}


def test_orchard_estimate_warns_about_harvest_months():
    rules = {**RULES, "buildings": {**RULES["buildings"], "orchard": {"cost": 4_000_000, "monthly": 130_000}},
             "production": {**RULES["production"], "batchesPerDay": {**RULES["production"]["batchesPerDay"], "orchard": 6}}}
    catalog = {"recipes": [{"key": "peach", "facility": "orchard", "in": "", "out": "peach×20"}]}
    market = {"items": [item("peach", 30)]}
    e = economics(Spec("orchard", "", "large", "peach"), rules, catalog, market, LABOR, PB)
    assert "수확 달" in e["주의"]
    assert "수확 달" not in economics(Spec("ranch", "", "large", "poultry"), RULES, CATALOG, MARKET, LABOR, PB)["주의"]
