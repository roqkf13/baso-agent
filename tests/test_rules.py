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


def test_wage_back_down_option_once_fully_staffed():
    # 2026-12-17: 성형 대형 · 미용 대형이 채용 임금 1.3 그대로 인건비를 못 덮었다 — 다 채운 뒤 되돌릴 선택지가 없었다
    def full(eco):
        eco["buildings"][0]["crew"].update(target=5, actual=5, wageLevel=1.3, wagePerHead=30_000)
        eco["buildings"][0]["ramp"] = {"daysLeft": 0}
    opts = by_id(upkeep_options(snap(full), DEFAULT))
    o = opts["wagedown:1787"]
    assert o.action.args == {"buildingId": 1787, "wageLevel": DEFAULT.clinic_wage_settled}
    assert o.data["월 인건비 감소 추정"] == round(5 * 30_000 * (1 - 1.0 / 1.3))
    assert "그만" in o.summary                                     # 낮추면 그만둘 수 있다는 주의
    def hiring(eco):
        eco["buildings"][0]["crew"].update(target=5, actual=4, wageLevel=1.3)
    assert "wagedown:1787" not in by_id(upkeep_options(snap(hiring), DEFAULT))
    def ramping(eco):
        eco["buildings"][0]["crew"].update(target=5, actual=5, wageLevel=1.3)
        eco["buildings"][0]["ramp"] = {"daysLeft": 20}
    assert "wagedown:1787" not in by_id(upkeep_options(snap(ramping), DEFAULT))   # 가동 초기엔 실적을 아직 모른다


def test_rule_default_never_lowers_wages():
    # 검토: 하이쿠가 실패하면 「유지」 규칙 기본값이 모든 선택지를 실행한다 — 그만둘 수 있는 임금 낮추기는 하이쿠만
    from baso.decide import rule_default
    def full(eco):
        eco["buildings"][0]["crew"].update(target=5, actual=5, wageLevel=1.3, wagePerHead=30_000)
        eco["buildings"][0]["ramp"] = {"daysLeft": 0}
    opts = upkeep_options(snap(full), DEFAULT)
    assert "wagedown:1787" in by_id(opts)
    assert "wagedown:1787" not in rule_default("유지", opts, "any", "하이쿠 없음").chosen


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


def overstaffed(eco):
    """실제 회사 마트(2026-12-17): 직원 23명, 모든 품목이 수요에 막혀 처리 한도의 절반 이하만 쓴다."""
    mart = eco["buildings"][1]
    mart["crew"].update(target=23, actual=23, wagePerHead=2900)
    for st in eco["reports"]["daily"]["shopStats"]["25,31"].values():
        st.update(limitedBy="demand", demand=st["cap"] * 2 // 5, sold=st["cap"] * 2 // 5)


def test_crew_cut_option_when_demand_far_below_capacity():
    import math
    s = snap(overstaffed)
    mart = s.buildings[1]
    dem, cap = sum(i.demand for i in mart.items), sum(i.cap for i in mart.items)
    want = max(5, math.ceil(23 * dem / cap / 0.85))
    o = by_id(upkeep_options(s, DEFAULT))["crew:1797"]
    assert o.action.args == {"buildingId": 1797, "crewTarget": want} and want < 23
    assert "23→" in o.summary and "인건비" in o.summary
    assert o.data["월 인건비 절감 추정"] == (23 - want) * 2900


def test_no_crew_cut_when_any_item_cap_limited():
    def mixed(eco):
        overstaffed(eco)
        eco["reports"]["daily"]["shopStats"]["25,31"]["cola"].update(limitedBy="cap")
    o = by_id(upkeep_options(snap(mixed), DEFAULT)).get("crew:1797")
    assert o is None or o.action.args["crewTarget"] >= 23


def test_snapshot_reads_format_and_wage():
    s = snap(overstaffed)
    assert s.buildings[1].format == "mart" and s.buildings[1].wage_per_head == 2900
    assert s.buildings[0].format == ""


def test_crew_raise_steps_to_what_demand_needs_not_to_max():
    # 실제 회사(2026-12-17): 마트를 23→11로 줄인 다음 날, 품목 3개가 살짝(최대 수요/한도 1.11) 막히자
    # 「11→23」이 다시 나와 하이쿠가 「비용 0」이라며 골랐다 — 오가기만 하고 인건비를 모른다
    def tight(eco):
        mart = eco["buildings"][1]
        mart["crew"].update(target=11, actual=11, wagePerHead=2900)
        eco["reports"]["daily"]["shopStats"]["25,31"] = {
            "cereal": {"demand": 564, "cap": 507, "sold": 507, "limitedBy": "cap"},
            "cooking_oil": {"demand": 133, "cap": 140, "sold": 133, "limitedBy": "demand"},
            "cola": {"demand": 283, "cap": 301, "sold": 285, "limitedBy": "demand"},
            "cookie": {"demand": 239, "cap": 235, "sold": 235, "limitedBy": "cap"},
            "chips": {"demand": 894, "cap": 909, "sold": 894, "limitedBy": "demand"},
            "detergent": {"demand": 125, "cap": 121, "sold": 121, "limitedBy": "cap"},
        }
    o = by_id(upkeep_options(snap(tight), DEFAULT))["crew:1797"]
    assert o.action.args == {"buildingId": 1797, "crewTarget": 13}       # ceil(11 × 564/507)
    assert "월 인건비" in o.summary and "놓친 매출" in o.summary
    assert o.data["월 인건비 증가 추정"] == 2 * 2900
    assert o.data["어제 놓친 매출"] == round(57 * 8.5 + 4 * 7.1 + 4 * 14.0, 2)


def test_upkeep_wage_option_for_elective_clinic_while_hiring():
    # 피부·미용 클리닉 · 성형외과도 현장 인원이 의사(전문의)다 — 채용 중이면 의원과 같은 임금 선택지
    def beauty(eco):
        eco["buildings"][0].update({"type": "beauty_clinic", "size": "large"})
    opts = by_id(upkeep_options(snap(beauty), DEFAULT))
    assert opts["wage:1787"].action.args == {"buildingId": 1787, "wageLevel": DEFAULT.clinic_wage_while_hiring}
    assert "의사 현재" in opts["wage:1787"].data and "피부" in opts["wage:1787"].summary


def test_medical_crew_cut_option_after_ramp_is_haiku_only():
    # 설계(2026-12-17): 가동 초기가 끝난 뒤 인건비를 못 덮으면 의사 목표나 임금을 낮춘다 — 의사 목표 쪽이 빠져 있었다
    from baso.decide import rule_default
    def settled(eco):
        eco["buildings"][0]["crew"].update(min=2, target=5, actual=5, wageLevel=1.0, wagePerHead=30_000)
        eco["buildings"][0]["ramp"] = {"daysLeft": 0}
    opts = upkeep_options(snap(settled), DEFAULT)
    o = by_id(opts)["crewcut:1787"]
    assert o.action.args == {"buildingId": 1787, "crewTarget": 2}
    assert o.data["월 인건비 감소 추정"] == 3 * 30_000 and o.data["하이쿠만"] is True
    assert "crewcut:1787" not in rule_default("유지", opts, "any", "하이쿠 없음").chosen
    def ramping(eco):
        settled(eco)
        eco["buildings"][0]["ramp"] = {"daysLeft": 10}
    assert "crewcut:1787" not in by_id(upkeep_options(snap(ramping), DEFAULT))
