import itertools
import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from baso.mcp import AuthError, ResultUnknown
from baso.model import Action
from baso.playbook import DEFAULT
from baso.runner import MUTATING_TOOLS, DecisionLog, execute, pick_window, run, tick
from tests.fakes import FakeClient, FakeDecider, fixture

ME = 7
FAST = replace(DEFAULT, shop_kind="mart", shop_cost=4_000_000, est_shop_net_per_month=200_000,
               min_shop_distance=13, max_land_price=600_000, shop_price_mul=1.05)   # 회수 4개월 — 확장이 허가된다


def status(cash=30_000_000, ap=10, company=True):
    s = fixture("status.json")
    s["company"] = {"id": ME, "name": "시험", "cash": cash} if company else None
    s["actionPoints"]["left"] = ap
    return s


def economy(*buildings):
    return {"buildings": list(buildings), "reports": {}}


NEW_SHOP = {"id": 900, "x": 25, "y": 31, "type": "shop", "size": "small", "autoBuy": False, "items": [],
            "ramp": {"daysLeft": 30}, "crew": {"min": 5, "max": 23, "target": 5, "actual": 0, "wageLevel": 1}}


def world(land=(), built=()):
    return {"companies": [], "land": [{"x": x, "y": y, "companyId": ME} for x, y in land],
            "buildings": [{"id": i, "x": x, "y": y, "type": "shop", "companyId": ME} for i, (x, y) in enumerate(built)]}


SURVEY_D3 = {"block": "D3", "cells": [
    {"x": 25, "y": 31, "land": 100, "day": 84, "night": 150, "tag": "vacant"},
    {"x": 27, "y": 33, "land": 90, "day": 60, "night": 100, "tag": "vacant"}]}


def opening_client(**over):
    responses = {
        "get_status": status(),
        "get_economy": [economy(), economy(), economy(NEW_SHOP)],
        "get_world": [world(), world(land=[(25, 31)])],
        "get_facility_finance": {"period": "30d", "facilities": []},
        "get_map_overview": fixture("map_overview.json"),
        "get_catalog": fixture("catalog.json"),
        "survey_block": SURVEY_D3,
        "buy_land": {"x": 25, "y": 31, "price": 250_000},
        "build": {"id": 900, "x": 25, "y": 31, "type": "shop", "size": "small"},
        "configure_building": {"id": 900},
        "create_company": {"id": ME},
    }
    responses.update(over)
    return FakeClient(responses)


def mutating(client):
    return [c[0] for c in client.calls if c[0] in MUTATING_TOOLS]


def records(tmp_path):
    out = []
    for f in sorted((tmp_path / "log" / "auto").glob("*.jsonl")):
        out += [json.loads(line) for line in f.read_text().splitlines()]
    return out


def log_at(tmp_path):
    return DecisionLog(tmp_path, clock=lambda: datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc))


def test_execute_refuses_tool_outside_allowlist(tmp_path):
    client = FakeClient({"take_loan": {}})
    with pytest.raises(ValueError):
        execute(client, Action("take_loan", {"amount": 1}), dry_run=False, log=log_at(tmp_path))
    assert client.calls == []


def test_dry_run_calls_no_mutating_tool(tmp_path):
    client = opening_client()
    decider = FakeDecider([("survey:D3",)])
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210, dry_run=True)
    assert mutating(client) == []
    acts = [r for r in records(tmp_path) if r["kind"] == "action"]
    assert acts and all(r["dry_run"] for r in acts) and acts[0]["tool"] == "survey_block"


def test_dry_run_without_company_creates_nothing(tmp_path):
    client = opening_client(get_status=status(company=False))
    tick(client, None, FAST, log_at(tmp_path), horizon_days=210, dry_run=True)
    assert mutating(client) == []


def test_creates_company_when_none(tmp_path):
    client = opening_client(get_status=[status(company=False), status(cash=1_000_000)])
    tick(client, None, FAST, log_at(tmp_path), horizon_days=210)
    assert mutating(client) == ["create_company"]
    assert ("create_company", {}, True) in client.calls


def test_new_company_opening_survey_buy_build_configure(tmp_path):
    client = opening_client()
    decider = FakeDecider([("survey:D3",), ("buy:25,31",)])
    usage = tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    assert mutating(client) == ["survey_block", "buy_land", "build", "configure_building"]
    calls = {c[0]: c for c in client.calls if c[0] in MUTATING_TOOLS}
    assert calls["survey_block"][1] == {"block": "D3"}
    assert calls["buy_land"][1] == {"x": 25, "y": 31, "maxPrice": 255_000}
    assert calls["build"][1] == {"x": 25, "y": 31, "type": "shop", "kind": "mart", "size": "small"}
    cfg = calls["configure_building"][1]
    assert cfg["buildingId"] == 900 and cfg["autoBuy"] is True and cfg["crewTarget"] == 23
    assert all(c[2] for c in client.calls if c[0] in MUTATING_TOOLS)
    assert usage.calls == 2 and usage.input_tokens == 200
    assert [p for p, _, _ in decider.seen] == ["확장 블록", "매입 칸"]


def test_hold_at_block_decision_spends_nothing(tmp_path):
    client = opening_client()
    tick(client, FakeDecider([("hold",)]), FAST, log_at(tmp_path), horizon_days=210)
    assert mutating(client) == []


def test_hold_at_cell_skips_block_next_time(tmp_path):
    client = opening_client()
    memo = {}
    tick(client, FakeDecider([("survey:D3",), ("hold",)]), FAST, log_at(tmp_path), horizon_days=210, memo=memo)
    assert mutating(client) == ["survey_block"] and "D3" in memo["skip"]
    decider = FakeDecider([("hold",)])
    tick(opening_client(), decider, FAST, log_at(tmp_path), horizon_days=210, memo=memo)
    assert "survey:D3" not in [o.id for o in decider.seen[0][2]]


def test_decision_logged_before_action_with_options(tmp_path):
    client = opening_client()
    tick(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), horizon_days=210)
    recs = records(tmp_path)
    i = next(i for i, r in enumerate(recs) if r["kind"] == "decision" and r["point"] == "확장 블록")
    d = recs[i]
    assert len(d["options"]) == 4 and d["options"][-1]["id"] == "hold" and all("summary" in o for o in d["options"])
    assert d["chosen"] == ["survey:D3"] and d["reasons"] == {"survey:D3": "가짜 이유"} and d["source"] == "haiku"
    assert d["data"]["현금"] == 30_000_000 and d["usage"] == {"calls": 1, "input_tokens": 100, "output_tokens": 20}
    assert recs[i + 1]["kind"] == "action" and recs[i + 1]["tool"] == "survey_block"
    assert recs[-1]["kind"] == "tick" and recs[-1]["acted"] == 4


def test_tick_continues_after_result_unknown(tmp_path):
    client = FakeClient({
        "get_status": status(),
        "get_economy": fixture("economy.json"),
        "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
        "get_facility_finance": {"facilities": [{"x": 25, "y": 31, "periodProfit": 5000}]},
        "configure_building": ResultUnknown("configure_building: HTTP 502 — 서버에서 됐는지 모름"),
        "get_catalog": fixture("catalog.json"),
        "get_map_overview": fixture("map_overview.json"),
    })
    tick(client, FakeDecider([("crew:1797", "wage:1787"), ("hold",)]), FAST, log_at(tmp_path), horizon_days=210)
    assert [c[0] for c in client.calls].count("configure_building") == 2
    recs = records(tmp_path)
    assert sum(1 for r in recs if r["kind"] == "action" and "모름" in r.get("error", "")) == 2
    assert recs[-1]["kind"] == "tick"


def test_run_returns_2_on_auth_error(tmp_path):
    client = FakeClient({"get_status": AuthError("get_status: HTTP 401")})
    code = run(client, None, FAST, log_at(tmp_path), until=1e9, clock=itertools.count().__next__)
    assert code == 2
    recs = records(tmp_path)
    assert any(r["kind"] == "error" and "401" in r["error"] for r in recs) and recs[-1]["kind"] == "end"


def test_pick_token_by_window():
    kst = lambda d, h, m: datetime(2026, 12, d, h - 9, m, tzinfo=timezone.utc)
    assert pick_window(kst(18, 17, 59), DEFAULT)[:2] == ("리허설", "BASO_TOKEN_REHEARSAL")
    assert pick_window(kst(18, 18, 1), DEFAULT) is None
    name, env, end = pick_window(kst(19, 10, 0), DEFAULT)
    assert (name, env, end) == ("본대회", "BASO_TOKEN_MAIN", datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc))
    assert pick_window(kst(19, 17, 0), DEFAULT) is None


def test_run_stops_at_window_end(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    client = FakeClient({
        "get_status": status(cash=1_000_000), "get_economy": economy(), "get_world": world(),
        "get_facility_finance": {"facilities": []}, "wait_for_next_day": [{"advanced": False}, {"advanced": True}],
    })
    clock = itertools.count(0, 100).__next__
    assert run(client, None, FAST, log_at(tmp_path), until=350, clock=clock) == 0
    end = records(tmp_path)[-1]
    assert end["kind"] == "end" and end["ticks"] >= 1 and end["ticks"] < 10
    assert [c[0] for c in client.calls].count("get_status") == end["ticks"]
    assert "하이쿠 호출" in summary.read_text()


def test_run_once_does_one_tick_and_reports_cost(tmp_path):
    client = opening_client()
    run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9, once=True,
        clock=itertools.count().__next__)
    end = records(tmp_path)[-1]
    assert end["ticks"] == 1 and end["llm_calls"] == 2 and end["input_tokens"] == 200 and end["output_tokens"] == 40
    assert end["cost_usd"] == pytest.approx(200 * 0.10e-6 + 40 * 0.50e-6)
    assert "wait_for_next_day" not in [c[0] for c in client.calls]


def test_recent_reads_previous_runs(tmp_path):
    client = opening_client()
    tick(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), horizon_days=210)
    fresh = log_at(tmp_path)
    lines = fresh.recent()
    assert len(lines) == 2 and "survey:D3" in lines[0] and "가짜 이유" in lines[0]


def test_price_option_uses_catalog_base_and_runs(tmp_path):
    client = FakeClient({
        "get_status": status(cash=1_000_000),
        "get_economy": fixture("economy.json"),
        "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
        "get_facility_finance": {"facilities": []},
        "get_catalog": fixture("catalog.json"),
        "configure_building": {"id": 1797},
    })
    decider = FakeDecider([("price:1797",)])
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    offered = [o.id for o in decider.seen[0][2]]
    assert "price:1797" in offered
    cfg = [c[1] for c in client.calls if c[0] == "configure_building"]
    assert len(cfg) == 1 and cfg[0]["buildingId"] == 1797
    prices = {i["item"]: i["price"] for i in cfg[0]["items"]}
    assert prices["cola"] == round(3.6 * 1.05, 2) and prices["cooking_oil"] == 7.25   # 기준가 없는 품목은 그대로


def test_no_price_option_when_catalog_unavailable(tmp_path):
    from baso.mcp import ServerUnavailable
    client = FakeClient({
        "get_status": status(cash=1_000_000),
        "get_economy": fixture("economy.json"),
        "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
        "get_facility_finance": {"facilities": []},
        "get_catalog": ServerUnavailable("get_catalog: HTTP 502 — 4번 시도"),
    })
    decider = FakeDecider([()])
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    assert "price:1797" not in [o.id for o in decider.seen[0][2]]
