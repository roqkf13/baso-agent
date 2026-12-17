from baso.snapshot import snapshot_from
from tests.fakes import fixture


def test_snapshot_reads_company_cash_ap_and_buildings():
    s = snapshot_from(fixture("status.json"), fixture("economy.json"))
    assert (s.season_id, s.day_index, s.company_id, s.cash, s.ap_left) == (2, 69, 61, 25055507, 10)
    clinic, mart = s.buildings
    assert (clinic.type, clinic.missed_patients, clinic.crew_actual, clinic.wage_level, clinic.ramp_days_left) == ("clinic", 533, 4, 1.1, 35)
    assert clinic.item_count == 0
    assert (mart.type, mart.x, mart.y, mart.item_count, mart.cap_limited_items, mart.auto_buy) == ("shop", 25, 31, 6, 6, True)
    assert (mart.crew_min, mart.crew_max, mart.crew_target) == (5, 23, 5)
    assert mart.missed_patients == 0


def test_snapshot_company_none_when_status_company_null():
    status = fixture("status.json")
    status["company"] = None
    s = snapshot_from(status, None)
    assert s.company_id is None and s.cash == 0 and s.buildings == ()


def test_snapshot_tolerates_missing_reports_and_ramp():
    eco = fixture("economy.json")
    eco["reports"] = {}
    eco["buildings"][1]["ramp"] = None
    s = snapshot_from(fixture("status.json"), eco)
    assert s.buildings[1].cap_limited_items == 0 and s.buildings[1].ramp_days_left == 0
    assert s.buildings[0].missed_patients == 0


def test_net_30d_from_facility_finance():
    from baso.snapshot import net_30d_from
    fin = {"period": "30d", "facilities": [
        {"buildingId": 1822, "x": 34, "y": 39, "type": "shop", "periodRevenue": 7107, "periodExpense": 7688, "periodProfit": -581},
        {"buildingId": 1797, "x": 25, "y": 31, "type": "shop", "periodProfit": 41_000}]}
    assert net_30d_from(fin) == {(34, 39): -581.0, (25, 31): 41_000.0}
    assert net_30d_from({}) == {}


def test_snapshot_reads_item_prices_and_stats():
    from baso.model import ItemStat
    s = snapshot_from(fixture("status.json"), fixture("economy.json"))
    mart = s.buildings[1]
    assert mart.items[2] == ItemStat("cola", 3.6, 4762, 261, 261, "cap")
    assert [i.item for i in mart.items] == ["cereal", "cooking_oil", "cola", "cookie", "chips", "detergent"]
    assert s.buildings[0].items == ()


def test_snapshot_item_without_stats_has_zeros():
    eco = fixture("economy.json")
    eco["reports"] = {}
    s = snapshot_from(fixture("status.json"), eco)
    assert s.buildings[1].items[0].demand == 0 and s.buildings[1].items[0].limited_by == ""
