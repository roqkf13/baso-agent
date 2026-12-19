"""되돌아보기 — 지난 조정 · 투자의 결과를 모아 하이쿠에게 보여 주는 순수 함수."""
from baso.model import Action, Building, Option, Snapshot
from baso.review import LESSON_SCHEMA, due, facility_rows, flips, history, invest_results, keep_lessons, with_history


def shop(i=1797, x=25, y=31, target=5, actual=5, ramp=0):
    return Building(id=i, type="shop", x=x, y=y, size="small", crew_min=1, crew_max=23, crew_target=target,
                    crew_actual=actual, wage_level=1, auto_buy=True, item_count=10, cap_limited_items=0,
                    missed_patients=0, ramp_days_left=ramp, format="mart")


def clinic(i=1932, x=42, y=38, actual=10, ramp=0, typ="beauty_clinic", cmin=6, cmax=10):
    return Building(id=i, type=typ, x=x, y=y, size="large", crew_min=cmin, crew_max=cmax, crew_target=cmax,
                    crew_actual=actual, wage_level=1.3, auto_buy=None, item_count=0, cap_limited_items=0,
                    missed_patients=0, ramp_days_left=ramp)


def snap(*buildings, day=230):
    return Snapshot(season_id=2, day_index=day, company_id=61, cash=12_000_000, ap_left=10, buildings=tuple(buildings))


def fac(day, *rows):
    return {"kind": "facilities", "day": day, "rows": list(rows)}


def row(i, target, yday, actual=None, net30=None):
    return {"id": i, "crew_target": target, "crew_actual": target if actual is None else actual, "yday": yday,
            "net30": net30}


def upkeep(day, *chosen):
    return {"kind": "decision", "point": "유지", "day": day, "chosen": list(chosen)}


def test_flips_counts_direction_changes_ignoring_flat_steps():
    # 실제 회사 편의점(2026-12-17): 3,2,2,3,2,1,2,3,2,1,2,1 — 직원 목표가 내려갔다 올라갔다 여섯 번 방향을 바꿨다
    assert flips([3, 2, 2, 3, 2, 1, 2, 3, 2, 1, 2, 1]) == 6
    assert flips([3, 2, 1]) == 0 and flips([5]) == 0 and flips([]) == 0


def test_facility_rows_read_yesterday_profit_from_finance():
    # 실서버 get_facility_finance {period: 30d} 모양(2026-12-17): facilities[] {buildingId, x, y, type, periodProfit, yesterdayProfit, …}
    finance = {"period": "30d", "facilities": [
        {"buildingId": 1797, "x": 25, "y": 31, "type": "shop", "periodProfit": 31762, "yesterdayProfit": 2221}]}
    rows = facility_rows(snap(shop(target=6, actual=5), clinic()), finance)
    assert rows[0] == {"id": 1797, "x": 25, "y": 31, "type": "shop", "crew_target": 6, "crew_actual": 5, "ramp": 0,
                       "net30": 31762, "yday": 2221}
    assert rows[1]["id"] == 1932 and rows[1]["net30"] is None and rows[1]["yday"] is None   # 재무에 없는 시설


def test_history_shows_each_day_with_adjustment_made_that_day():
    facilities = [fac(200, row(1797, 9, 1500)), fac(201, row(1797, 5, 900), row(1888, 2, 100)),
                  fac(202, row(1797, 7, 1300)), fac(202, row(1797, 7, 1350))]   # 같은 날 두 번이면 뒤의 것
    decisions = [upkeep(200, "crew:1797"), upkeep(201, "crew:1797", "price:1797", "crew:1888"), upkeep(202)]
    h = history(facilities, decisions, 1797, n=8)
    assert h["날마다"] == [
        {"일": 200, "직원 목표": 9, "직원 실제": 9, "어제 순이익": 1500, "그날 한 조정": ["직원"]},
        {"일": 201, "직원 목표": 5, "직원 실제": 5, "어제 순이익": 900, "그날 한 조정": ["직원", "값"]},
        {"일": 202, "직원 목표": 7, "직원 실제": 7, "어제 순이익": 1350}]
    assert h["직원 목표가 방향을 바꾼 횟수"] == 1
    assert len(history(facilities, decisions, 1797, n=2)["날마다"]) == 2 and history(facilities, decisions, 9, 8) is None


def test_with_history_attaches_to_options_of_that_building_only():
    facilities = [fac(200, row(1797, 9, 1500)), fac(201, row(1797, 5, 900))]
    opts = [Option("crew:1797", "직원 5→4", Action("configure_building", {"buildingId": 1797, "crewTarget": 4}), {"건물": 1797}),
            Option("price:1888", "값", Action("configure_building", {"buildingId": 1888, "items": []}), {"건물": 1888})]
    out = with_history(opts, facilities, [upkeep(200, "crew:1797")], n=8)
    assert out[0].data["건물"] == 1797 and len(out[0].data["최근 조정과 실적"]["날마다"]) == 2
    assert out[1] == opts[1]                                       # 기록이 없는 시설은 그대로
    assert "최근 조정과 실적" not in opts[0].data                    # 원래 선택지는 바꾸지 않는다


def test_invest_results_compare_expected_and_actual():
    plans = [{"kind": "plan", "x": 42, "y": 38, "spec": "beauty_clinic:large", "cost": 600_000, "day": 185,
              "est_month": 142_123},
             {"kind": "plan", "x": 42, "y": 39, "spec": "plastic_surgery:large", "cost": 2_000_000},   # 이 기능 전 기록
             {"kind": "plan", "x": 9, "y": 9, "spec": "beauty_clinic:small", "cost": 90_000, "day": 100, "est_month": 1}]
    finance = {"facilities": [{"x": 42, "y": 38, "periodProfit": 120_000, "yesterdayProfit": 5_000},
                              {"x": 42, "y": 39, "periodProfit": -30_000, "yesterdayProfit": -1_000}]}
    s = snap(clinic(actual=10, ramp=0), clinic(i=1933, y=39, actual=0, ramp=58, typ="plastic_surgery", cmin=9, cmax=15))
    decisions = [{"kind": "decision", "point": "투자처", "day": 186, "chosen": ["invest:plastic_surgery:large"],
                  "reasons": {"invest:plastic_surgery:large": "실측 월 수익률 9.3%"}}]
    rows = invest_results(plans, s, finance, decisions)
    assert [r["위치"] for r in rows] == [[42, 38], [42, 39]]          # 없어진(못 지은) 시설은 뺀다
    assert rows[0]["예상 월 순이익"] == 142_123 and rows[0]["지금"]["30일 순이익"] == 120_000
    assert rows[0]["실적 ÷ 예상"] == 0.84
    assert rows[1]["예상 월 순이익"] is None and rows[1]["고를 때 이유"] == "실측 월 수익률 9.3%"
    assert rows[1]["지금"]["인원"] == "0/15(최소 9)" and "실적 ÷ 예상" not in rows[1]   # 가동 초기 — 아직 실적 아님


def test_due_every_n_days_and_first_time():
    assert due(None, 230, 7) and due(220, 230, 7) and not due(225, 230, 7) and not due(231, 230, 7)


def test_due_after_season_reset():
    # 2026-12-19 시즌이 다시 시작돼 게임 일이 1345 → 0 으로 돌아갔는데, 전략 점검 · 되돌아보기가 「아직 아님」으로 멈췄다
    assert due(1345, 80, 20) and due(1348, 3, 7)


def test_keep_lessons_cuts_count_and_length():
    out = {"observation": "o", "lessons": [{"evidence": "e" * 500, "lesson": f"교훈 {i}"} for i in range(12)]}
    kept = keep_lessons(out, n=8)
    assert len(kept) == 8 and kept[0] == {"교훈": "교훈 0", "근거": "e" * 200}
    assert keep_lessons({"lessons": [{"evidence": "", "lesson": "  "}]}, n=8) == []


def test_lesson_schema_puts_evidence_before_lesson():
    item = LESSON_SCHEMA["properties"]["lessons"]["items"]
    assert list(item["properties"]) == ["evidence", "lesson"] and item["additionalProperties"] is False


def test_history_counts_changes_over_longer_span_than_daily_rows():
    # 실제 회사 마트(2026-12-17 dry-run): 8일 창에선 방향 바뀜 0 — 30일(216~245일)엔 5→11→5→12 로 두 번. 오르내림 주기가 열흘 안팎이다
    targets = {208: 6, 209: 5, 218: 5, 219: 7, 220: 9, 221: 11, 226: 9, 227: 7, 228: 6, 229: 5, 235: 8, 237: 9, 245: 12}
    facilities, last = [], None
    for d in range(200, 246):
        last = targets.get(d, last if last is not None else 6)
        facilities.append(fac(d, row(1797, last, 100)))
    h = history(facilities, [], 1797, n=8, span=30)
    assert len(h["날마다"]) == 8
    assert h["직원 목표를 바꾼 날(최근 30일)"][0] == {"일": 218 + 1, "직원 목표": "5→7"}
    assert h["직원 목표를 바꾼 날(최근 30일)"][-1] == {"일": 245, "직원 목표": "9→12"}
    assert h["직원 목표가 방향을 바꾼 횟수"] == 2
    assert history(facilities, [], 1797, n=8, span=8)["직원 목표가 방향을 바꾼 횟수"] == 0
