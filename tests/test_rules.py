import dataclasses

from baso.playbook import DEFAULT
from baso.rules import upkeep_options
from baso.snapshot import snapshot_from
from tests.fakes import fixture


def snap(mutate=None):
    eco = fixture("economy.json")
    if mutate:
        mutate(eco)
    return snapshot_from(fixture("status.json"), eco)


def by_id(options):
    return {o.id: o for o in options}


def test_upkeep_option_raises_shop_crew_when_cap_limited():
    o = by_id(upkeep_options(snap(), DEFAULT))["crew:1797"]
    assert o.action.tool == "configure_building"
    assert o.action.args == {"buildingId": 1797, "crewTarget": 23}
    assert (o.action.ap, o.action.cost) == (0, 0)
    assert "6/6" in o.summary


def test_upkeep_no_option_when_demand_limited():
    def demand_limited(eco):
        for st in eco["reports"]["daily"]["shopStats"]["25,31"].values():
            st["limitedBy"] = "demand"
    assert "crew:1797" not in by_id(upkeep_options(snap(demand_limited), DEFAULT))


def test_upkeep_option_autobuy():
    def off(eco):
        eco["buildings"][1]["autoBuy"] = False
    o = by_id(upkeep_options(snap(off), DEFAULT))["autobuy:1797"]
    assert o.action.args == {"buildingId": 1797, "autoBuy": True}


def test_upkeep_options_clinic_crew_and_wage():
    def short(eco):
        eco["buildings"][0]["crew"].update(target=4, actual=3)
    opts = by_id(upkeep_options(snap(short), DEFAULT))
    assert opts["crew:1787"].action.args == {"buildingId": 1787, "crewTarget": 5}
    assert "533" in opts["crew:1787"].summary
    assert opts["wage:1787"].action.args == {"buildingId": 1787, "wageLevel": 1.3}


def test_upkeep_no_clinic_option_when_full_and_paid():
    def full(eco):
        eco["buildings"][0]["crew"].update(target=5, actual=5, wageLevel=1.3)
    opts = by_id(upkeep_options(snap(full), DEFAULT))
    assert "crew:1787" not in opts and "wage:1787" not in opts


def test_upkeep_is_idempotent_on_its_own_result():
    def apply_all(eco):
        eco["buildings"][0]["crew"].update(wageLevel=1.3)
        eco["buildings"][1]["crew"].update(target=23)
    assert upkeep_options(snap(apply_all), DEFAULT) == []


def test_playbook_is_frozen_data():
    assert dataclasses.is_dataclass(DEFAULT)
    assert DEFAULT.windows[1][3] == "BASO_TOKEN_MAIN"


def test_upkeep_option_data_carries_evidence_numbers():
    opts = by_id(upkeep_options(snap(), DEFAULT))
    shop = opts["crew:1797"].data
    assert (shop["처리 한도에 막힌 품목"], shop["품목 수"], shop["직원 목표"], shop["직원 최대"]) == (6, 6, 5, 23)
    clinic = opts["wage:1787"].data
    assert (clinic["어제 놓친 환자"], clinic["의사 현재"], clinic["의사 목표"], clinic["임금 수준"]) == (533, 4, 5, 1.1)


BASE = {"cereal": 8.0, "cooking_oil": 7.0, "cola": 3.43, "cookie": 7.0, "chips": 1.34, "detergent": 13.0}


def test_price_option_raises_cap_limited_items():
    o = by_id(upkeep_options(snap(), DEFAULT, BASE))["price:1797"]
    items = {i["item"]: i["price"] for i in o.action.args["items"]}
    assert o.action.tool == "configure_building" and o.action.args["buildingId"] == 1797
    assert items["cola"] == round(3.6 * (1 + DEFAULT.price_step_up), 2)      # 수요 4,762 ≫ 처리 한도 261
    assert len(items) == 6 and (o.action.ap, o.action.cost) == (0, 0)
    assert "콜라" in o.summary or "cola" in o.summary
    assert o.data["품목"]["cola"]["수요"] == 4762 and o.data["품목"]["cola"]["처리 한도"] == 261


def test_price_option_lowers_demand_limited_items_with_slack():
    def slack(eco):
        for st in eco["reports"]["daily"]["shopStats"]["25,31"].values():
            st.update(limitedBy="demand", demand=st["cap"] // 2, sold=st["cap"] // 2)
        for it in eco["buildings"][1]["items"]:
            it["price"] = round(BASE[it["item"]] * 1.5, 2)
    items = {i["item"]: i["price"] for i in by_id(upkeep_options(snap(slack), DEFAULT, BASE))["price:1797"].action.args["items"]}
    assert items["cola"] == round(round(3.43 * 1.5, 2) * (1 - DEFAULT.price_step_down), 2)


def test_no_price_option_when_demand_matches_capacity():
    def balanced(eco):
        for st in eco["reports"]["daily"]["shopStats"]["25,31"].values():
            st.update(demand=int(st["cap"] * 1.05))
    assert "price:1797" not in by_id(upkeep_options(snap(balanced), DEFAULT, BASE))


def test_price_option_clamped_to_bounds():
    def at_max(eco):
        for it in eco["buildings"][1]["items"]:
            it["price"] = round(BASE[it["item"]] * DEFAULT.price_max_mul, 2)
    assert "price:1797" not in by_id(upkeep_options(snap(at_max), DEFAULT, BASE))
    def low(eco):
        for st in eco["reports"]["daily"]["shopStats"]["25,31"].values():
            st.update(limitedBy="demand", demand=1, sold=1)
        for it in eco["buildings"][1]["items"]:
            it["price"] = round(BASE[it["item"]] * DEFAULT.price_min_mul, 2)
    assert "price:1797" not in by_id(upkeep_options(snap(low), DEFAULT, BASE))


def test_no_price_option_without_retail_base():
    assert "price:1797" not in by_id(upkeep_options(snap(), DEFAULT))
