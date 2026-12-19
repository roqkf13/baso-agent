import itertools
import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from baso.mcp import AuthError, McpClient, ResultUnknown, ServerUnavailable, ToolError
from baso.model import Action
from baso.playbook import DEFAULT
from baso.runner import MUTATING_TOOLS, DecisionLog, execute, pick_window, run, tick
from tests.fakes import FakeClient, FakeDecider, fixture

ME = 7
FAST = replace(DEFAULT, shop_kind="mart", shop_cost=4_000_000, est_shop_net_per_month=200_000,
               min_shop_distance=13, max_land_price=600_000, shop_price_mul=1.05,
               invest_specs=(), production_types=())   # 회수 4개월 — 확장이 허가된다. 투자처 후보를 비워 상점 한 가지만 짓는 흐름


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
    client = FakeClient({"repay_loan": {}})
    with pytest.raises(ValueError):
        execute(client, Action("repay_loan", {"amount": 1}), dry_run=False, log=log_at(tmp_path))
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
    assert run(client, None, FAST, log_at(tmp_path), until=350, clock=clock, sleep=lambda s: None) == 0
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



# ---- 최종 검토에서 고친 것 ------------------------------------------------------------------
def fake_time():
    """잠잔 만큼만 흐르는 시계."""
    t, slept = [0.0], []

    def sleep(sec):
        slept.append(sec)
        t[0] += sec
    return (lambda: t[0]), sleep, slept


def idle_client(**over):
    base = {"get_status": status(cash=1_000_000), "get_economy": economy(), "get_world": world(),
            "get_facility_finance": {"facilities": []}}
    base.update(over)
    return FakeClient(base)


def test_wait_errors_sleep_and_give_up(tmp_path):
    clock, sleep, slept = fake_time()
    client = idle_client(wait_for_next_day=ToolError("wait_for_next_day", "잠시 뒤 다시"))
    code = run(client, None, FAST, log_at(tmp_path), until=100_000, clock=clock, sleep=sleep)
    waits = [c[0] for c in client.calls].count("wait_for_next_day")
    assert code == 1 and 1 < waits <= 20 and len(slept) >= waits - 1 and min(slept) > 0
    errors = [r for r in records(tmp_path) if r["kind"] == "error" and r.get("where") == "wait_for_next_day"]
    assert 1 <= len(errors) <= 2          # 같은 오류는 한 번만 + 포기 한 줄


def test_wait_not_advanced_sleeps_between_calls(tmp_path):
    clock, sleep, slept = fake_time()
    client = idle_client(wait_for_next_day={"advanced": False})
    assert run(client, None, FAST, log_at(tmp_path), until=60, clock=clock, sleep=sleep) == 0
    assert [c[0] for c in client.calls].count("wait_for_next_day") <= 7 and slept


def test_default_timeout_outlasts_server_wait():
    # 실측(2026-12-17): wait_for_next_day 가 서버에서 44 · 59초 붙잡았다 — 60초면 시간 초과 → 재시도가 돈다
    assert McpClient("t")._timeout >= 90


def test_unbuilt_land_blocks_next_purchase(tmp_path):
    client = opening_client(build=ToolError("build", "이 칸에는 지을 수 없다"), get_economy=economy())
    memo = {}
    tick(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), horizon_days=210, memo=memo)
    tick(client, FakeDecider([("survey:C5",), ("buy:27,33",)]), FAST, log_at(tmp_path), horizon_days=210, memo=memo)
    assert mutating(client).count("buy_land") == 1
    check = [r for r in records(tmp_path) if r["kind"] == "check"][-1]
    assert not check["ok"] and "못 지은" in check["why"]


def test_recent_ignores_other_window(tmp_path):
    clock = lambda: datetime(2026, 12, 18, 8, 50, tzinfo=timezone.utc)
    rehearsal = DecisionLog(tmp_path, clock=clock, scope="리허설")
    tick(opening_client(), FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, rehearsal, horizon_days=210)
    assert DecisionLog(tmp_path, clock=clock, scope="본대회").recent() == []
    assert len(DecisionLog(tmp_path, clock=clock, scope="리허설").recent()) == 2
    assert all(r.get("scope") == "리허설" for r in records(tmp_path))


class Broken:
    def choose(self, point, situation, options, pick):
        raise RuntimeError("HTTP 401 invalid x-api-key")


def test_run_flags_when_every_haiku_decision_failed(tmp_path, capsys):
    code = run(opening_client(), Broken(), FAST, log_at(tmp_path), until=1e9, once=True,
               clock=itertools.count().__next__)
    end = records(tmp_path)[-1]
    assert (end["llm_asked"], end["llm_failed"], code) == (2, 2, 1)
    assert "::warning::" in capsys.readouterr().out


def test_run_without_haiku_failures_stays_quiet(tmp_path, capsys):
    code = run(opening_client(), FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9,
               once=True, clock=itertools.count().__next__)
    end = records(tmp_path)[-1]
    assert (end["llm_asked"], end["llm_failed"], code) == (2, 0, 0)
    assert "::warning::" not in capsys.readouterr().out


def test_anthropic_version_pinned():
    from pathlib import Path
    reqs = (Path(__file__).resolve().parents[1] / "requirements.txt").read_text()
    assert "anthropic==" in reqs     # 출력 형식(output_config)을 시험한 판으로 고정


def test_no_cell_decision_when_only_hold(tmp_path):
    memo = {}
    decider = FakeDecider([("survey:D3",)])
    tick(opening_client(survey_block={"block": "D3", "cells": []}), decider, FAST, log_at(tmp_path),
         horizon_days=210, memo=memo)
    assert [p for p, _, _ in decider.seen] == ["확장 블록"] and "D3" in memo["skip"]


def test_same_declined_question_not_asked_again_soon(tmp_path):
    tick(opening_client(), FakeDecider([("hold",)]), FAST, log_at(tmp_path), horizon_days=210)
    again = FakeDecider([("hold",)])
    tick(opening_client(), again, FAST, log_at(tmp_path), horizon_days=210)   # 새 실행 — 기록에서 읽는다
    assert again.seen == []
    assert any(r["kind"] == "note" and "다시 묻지 않는다" in r["text"] for r in records(tmp_path))
    later = status()
    later["gameDate"]["dayIndex"] += FAST.ask_again_days
    third = FakeDecider([("hold",)])
    tick(opening_client(get_status=later), third, FAST, log_at(tmp_path), horizon_days=210)
    assert [p for p, _, _ in third.seen] == ["확장 블록"]


def test_finance_error_does_not_stop_new_company(tmp_path):
    client = opening_client(get_facility_finance=ToolError("get_facility_finance", "시설이 없다"))
    tick(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), horizon_days=210)
    assert "buy_land" in mutating(client)


def test_finance_error_with_shops_defers_expansion(tmp_path):
    client = FakeClient({
        "get_status": status(), "get_economy": fixture("economy.json"),
        "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
        "get_facility_finance": ServerUnavailable("get_facility_finance: HTTP 502 — 4번 시도"),
        "get_catalog": fixture("catalog.json"), "get_map_overview": fixture("map_overview.json"),
    })
    tick(client, FakeDecider([()]), FAST, log_at(tmp_path), horizon_days=210)
    check = [r for r in records(tmp_path) if r["kind"] == "check"][-1]
    assert not check["ok"] and "재무" in check["why"]
    assert "survey_block" not in mutating(client)


def test_log_tag_writes_separate_file_and_reads_own(tmp_path):
    at = lambda d: (lambda: datetime(2026, 12, d, 2, 0, tzinfo=timezone.utc))
    DecisionLog(tmp_path, clock=at(18), scope="리허설").write(
        "decision", point="확장 블록", chosen=["hold"], reasons={}, source="haiku")
    for d in (19, 20):
        DecisionLog(tmp_path, clock=at(d), scope="실회사", tag="real").write(
            "decision", point="유지", chosen=[], reasons={}, source="haiku")
    names = sorted(p.name for p in (tmp_path / "log" / "auto").iterdir())
    assert names == ["2026-12-18.jsonl", "2026-12-19-real.jsonl", "2026-12-20-real.jsonl"]
    assert len(DecisionLog(tmp_path, clock=at(20), scope="리허설").recent()) == 1      # 실회사 파일이 뒤에 있어도
    assert len(DecisionLog(tmp_path, clock=at(20), scope="실회사", tag="real").recent()) == 2


def test_entry_resolves_token_scope_and_file():
    import argparse
    import run as entry
    a = lambda **kw: argparse.Namespace(**{"direct": False, "real": False, **kw})
    rehearsal = datetime(2026, 12, 18, 3, 0, tzinfo=timezone.utc)
    main = datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc)
    p = entry.resolve(a(), rehearsal, DEFAULT)
    assert (p["env"], p["scope"], p["tag"]) == ("BASO_TOKEN_REHEARSAL", "리허설", None)
    p = entry.resolve(a(real=True), main, DEFAULT)
    assert (p["env"], p["scope"], p["tag"]) == ("BASO_MCP_TOKEN", "실회사", "real")
    # 실제 회사는 시간 창이 아니라 시즌 끝까지 — 사람 없이도 운영 · 전략 점검이 이어진다(2026-12-17 21시)
    season_end = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
    assert p["end"] == season_end and p["horizon"] == "season"
    between = entry.resolve(a(real=True), datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc), DEFAULT)
    assert between is not None and between["end"] == season_end                      # 리허설 · 본대회 사이에도
    assert entry.resolve(a(real=True), datetime(2026, 12, 21, 0, 1, tzinfo=timezone.utc), DEFAULT) is None
    p = entry.resolve(a(direct=True), datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc), DEFAULT)
    assert (p["env"], p["scope"], p["end"]) == ("BASO_MCP_TOKEN", "직접", None)


def test_situation_shows_same_format_shop_profit(tmp_path):
    # 실제 회사 시험(2026-12-17): 하이쿠가 「새 가게 추정은 실측이 없다」며 관망 — 내 편의점 +18,389 가 있는데도
    eco = fixture("economy.json")
    eco["buildings"][1]["ramp"]["daysLeft"] = 0      # 가동 초기가 끝난 가게만 실측으로 친다
    client = FakeClient({
        "get_status": status(), "get_economy": eco,
        "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
        "get_facility_finance": {"facilities": [{"x": 25, "y": 31, "periodProfit": 5000},
                                                {"x": 44, "y": 48, "periodProfit": -39000}]},
        "get_catalog": fixture("catalog.json"), "get_map_overview": fixture("map_overview.json"),
    })
    decider = FakeDecider([(), ("hold",)])
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    assert decider.seen[0][1]["지으려는 형식의 내 가게 30일 순이익"] == {"mart (25,31)": 5000}


def test_situation_leaves_ramping_shop_out_of_measured_profit(tmp_path):
    # 실제 회사(2026-12-17): 지은 지 하루 된 편의점의 「30일 순이익 442」를 실측으로 읽고 관망했다
    eco = fixture("economy.json")
    eco["buildings"][1]["ramp"]["daysLeft"] = 0
    new = {**eco["buildings"][1], "id": 1900, "x": 30, "y": 30, "ramp": {"efficiency": 0.6, "opexMul": 1.5, "daysLeft": 25}}
    eco["buildings"].append(new)
    client = FakeClient({
        "get_status": status(), "get_economy": eco,
        "get_world": world(land=[(25, 31), (44, 48), (30, 30)], built=[(25, 31), (44, 48), (30, 30)]),
        "get_facility_finance": {"facilities": [{"x": 25, "y": 31, "periodProfit": 5000},
                                                {"x": 44, "y": 48, "periodProfit": -39000},
                                                {"x": 30, "y": 30, "periodProfit": 442}]},
        "get_catalog": fixture("catalog.json"), "get_map_overview": fixture("map_overview.json"),
    })
    decider = FakeDecider([(), ("hold",)])
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    situation = decider.seen[0][1]
    assert situation["지으려는 형식의 내 가게 30일 순이익"] == {"mart (25,31)": 5000}
    assert "가동 초기 25일 남음" in situation["가동 초기라 실적에서 뺀 가게"]["mart (30,30)"]


def test_entry_chains_next_run_only_inside_window_after_clean_run():
    import run as entry
    end = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    plan = {"end": end}
    at = lambda h, m=0: datetime(2026, 12, 18, h, m, tzinfo=timezone.utc)
    assert entry.should_continue(plan, 0, at(3), dry_run=False) is True
    # 사람 없이 돈다 — 실패(서버 · 하이쿠 장애)도 쉬었다 잇는다. 토큰이 무효(2)면 다시 걸어도 소용없어 멈춘다
    assert entry.should_continue(plan, 1, at(3), dry_run=False) is True
    assert entry.should_continue(plan, 2, at(3), dry_run=False) is False
    assert (entry.backoff_seconds(0), entry.backoff_seconds(1)) == (0, 180)
    assert entry.should_continue(plan, 0, at(3), dry_run=True) is False
    assert entry.should_continue(plan, 0, at(8, 58), dry_run=False) is False      # 창이 거의 끝났다
    assert entry.should_continue({"end": None}, 0, at(3), dry_run=False) is False  # --direct 는 한 번만
    assert entry.should_continue(None, 0, at(3), dry_run=False) is False           # 운영 시간 아님


def test_entry_keeps_chaining_when_the_run_itself_crashes(tmp_path, monkeypatch):
    import run as entry
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("BASO_MCP_TOKEN", "lnk_" + "x" * 40)
    monkeypatch.setattr(entry, "run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("뜻밖의 오류")))
    monkeypatch.setattr(entry, "DecisionLog", lambda *a, **k: DecisionLog(tmp_path, scope="실회사", tag="real"))
    monkeypatch.setattr(entry, "datetime", type("D", (datetime,), {"now": classmethod(
        lambda cls, tz=None: datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc))}))
    assert entry.main(["--real", "--minutes", "1"]) == 1
    assert "continue=true" in out.read_text() and "backoff=180" in out.read_text()


def test_workflow_chains_with_backoff_and_knows_season_end():
    # 실행 단계가 출력을 못 남겨도(설치 실패 · 강제 종료) 시즌 안이면 쉬었다 다시 건다 — 예비 cron 은 한 번도 안 돌았다
    wf = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "agent.yml").read_text()
    assert f'SEASON_END: "{DEFAULT.real_until}"' in wf
    assert "steps.run.outputs.backoff" in wf and "steps.run.outputs.continue" in wf


def test_eval_workflow_runs_main_window_with_its_own_token_and_group():
    # 본대회 평가 회사(평가용 토큰)는 실제 회사와 따로 돈다 — 그룹이 같으면 한쪽이 다른 쪽 대기열을 밀어낸다(2026-12-19)
    wfs = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    wf, real = (wfs / "agent-eval.yml").read_text(), (wfs / "agent.yml").read_text()
    name, _, end, env = next(w for w in DEFAULT.windows if w[0] == "본대회")
    assert f'SEASON_END: "{end}"' in wf
    assert f"{env}: ${{{{ secrets.{env} }}}}" in wf
    assert "python run.py --minutes" in wf and "--real" not in wf.split("run: python run.py")[1].splitlines()[0]
    assert "gh workflow run agent-eval.yml" in wf
    assert "group: baso-agent-eval" in wf and "group: baso-agent\n" in real


def test_one_broken_feature_does_not_stop_the_day(tmp_path, monkeypatch):
    # 사람 없이 돈다 — 전략 점검이 뜻밖의 오류를 내도 유지 · 확장은 그날 그대로 한다
    import baso.runner as runner_mod
    monkeypatch.setattr(runner_mod, "_strategy_review", lambda *a, **k: 1 / 0)
    measured(tmp_path)
    decider = FakeDecider([("hold",)])
    tick(prod_client(), decider, PROD, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in decider.seen] == ["투자처"]
    err = [r for r in records(tmp_path) if r["kind"] == "error"]
    assert err and err[0]["where"] == "전략 점검" and "ZeroDivisionError" in err[0]["error"]


def test_entry_writes_continue_to_github_output(tmp_path, monkeypatch):
    import run as entry
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    entry.set_output("continue", "true")
    assert out.read_text() == "continue=true\n"


# ---- 투자처: 하이쿠가 업종 · 규모를 고른다 ------------------------------------------------
INVEST = replace(DEFAULT, invest_specs=(("beauty_clinic", "", "large"), ("shop", "convenience", "small")),
                 max_land_price=600_000, cash_reserve=3_000_000, production_types=())
NEW_CLINIC = {"id": 901, "x": 25, "y": 31, "type": "beauty_clinic", "size": "large", "items": [],
              "ramp": {"daysLeft": 30}, "crew": {"job": "doctor", "min": 3, "max": 12, "target": 3, "actual": 0,
                                                  "wageLevel": 1}}
RANKING = {"ranking": [{"rank": 1, "id": 50, "name": "새벽풍차공방", "value": 55_000_000},
                       {"rank": 2, "id": 40, "name": "햇살도토리제작소", "value": 45_000_000}]}
TOP_WORLD = {"companies": [{"id": 50, "name": "새벽풍차공방", "buildings": {"plastic_surgery": 3, "studio": 2}},
                           {"id": 40, "name": "햇살도토리제작소", "buildings": {"shop": 20, "beauty_clinic": 2}}],
             "buildings": [{"id": 3, "x": 14, "y": 26, "type": "beauty_clinic", "companyId": 40, "size": "large",
                            "closed": 0}]}
SURVEYED = {"x": 14, "y": 26, "type": "beauty_clinic", "company": "햇살도토리제작소", "companyId": 40, "size": "large",
            "asOfDay": 165, "revenue": 680_993, "profit": 221_390, "daysWithData": 30, "crew": 10}


def invest_client(mine=(world(), world(land=[(25, 31)])), **over):
    mine = list(mine)

    def get_world(args):
        if args.get("companyIds") == [ME]:
            return mine.pop(0) if len(mine) > 1 else mine[0]
        return TOP_WORLD

    responses = {
        "get_status": status(), "get_economy": [economy(), economy(), economy(NEW_CLINIC)],
        "get_world": get_world, "get_facility_finance": {"period": "30d", "facilities": []},
        "get_map_overview": fixture("map_overview.json"), "get_catalog": fixture("catalog.json"),
        "get_rules": fixture("rules.json"), "get_ranking": RANKING,
        "get_medical_market": {"elective": {"beauty_clinic": {"refPrice": 125, "perDoctorDaily": 15}},
                               "specialties": [{"specialty": "beauty_clinic", "demand": 1663, "playerClinics": 1203,
                                                "basicCare": 460}]},
        "get_labor_market": {"jobs": {"doctor": {"wage": 22_360, "unfilled": 78, "unemployment": 1}}},
        "survey_facility": SURVEYED, "survey_block": SURVEY_D3, "buy_land": {"x": 25, "y": 31, "price": 250_000},
        "build": {"id": 901}, "configure_building": {"id": 901},
    }
    responses.update(over)
    return FakeClient(responses)


def measured(tmp_path, day=None):
    rec = {"day": day if day is not None else status()["gameDate"]["dayIndex"], "x": 14, "y": 26,
           "type": "beauty_clinic", "size": "large", "company": "햇살도토리제작소", "companyId": 40,
           "revenue": 680_993, "profit": 221_390, "crew": 10, "daysWithData": 30, "asOfDay": 165}
    log_at(tmp_path).write("measure", **rec)


def test_invest_picks_kind_then_block_and_cell_then_builds_and_staffs_clinic(tmp_path):
    measured(tmp_path)
    client = invest_client()
    decider = FakeDecider([("invest:beauty_clinic:large",), ("survey:D3",), ("buy:25,31",)])
    tick(client, decider, INVEST, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in decider.seen] == ["투자처", "확장 블록", "매입 칸"]
    options = decider.seen[0][2]
    assert options[0].id == "invest:beauty_clinic:large" and options[0].data["월 순이익 추정"] == 221_390
    assert "투자 비교" in decider.seen[0][1]
    assert mutating(client) == ["survey_block", "buy_land", "build", "configure_building"]
    calls = {c[0]: c[1] for c in client.calls if c[0] in MUTATING_TOOLS}
    assert calls["build"] == {"x": 25, "y": 31, "type": "beauty_clinic", "size": "large"}
    assert calls["configure_building"] == {"buildingId": 901, "crewTarget": 12, "wageLevel": INVEST.clinic_wage_while_hiring}
    plan = [r for r in records(tmp_path) if r["kind"] == "plan"]
    assert plan and plan[0]["spec"] == "beauty_clinic:large" and (plan[0]["x"], plan[0]["y"]) == (25, 31)
    assert plan[0]["est_month"] == 221_390 and plan[0]["day"] == status()["gameDate"]["dayIndex"]   # 되돌아보기가 견줄 예상


def test_invest_hold_spends_nothing(tmp_path):
    measured(tmp_path)
    client = invest_client()
    decider = FakeDecider([("hold",)])
    tick(client, decider, INVEST, log_at(tmp_path), horizon_days=2000)
    assert mutating(client) == [] and [p for p, _, _ in decider.seen] == ["투자처"]


def test_invest_needs_haiku_judgement(tmp_path):
    measured(tmp_path)
    client = invest_client()
    tick(client, None, INVEST, log_at(tmp_path), horizon_days=2000)
    assert mutating(client) == []
    assert any(r["kind"] == "note" and "투자처" in r["text"] for r in records(tmp_path))


def test_scout_surveys_chosen_facility_and_records_measure(tmp_path):
    client = invest_client()
    decider = FakeDecider([("scout:14,26",)])
    tick(client, decider, INVEST, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in decider.seen] == ["시장 조사"]          # 행동력 10 − 2 = 8 < 9 — 그날 투자는 없다
    assert ("survey_facility", {"x": 14, "y": 26}, True) in client.calls
    m = [r for r in records(tmp_path) if r["kind"] == "measure" and (r["x"], r["y"]) == (14, 26)]
    assert m and m[0]["profit"] == 221_390 and m[0]["type"] == "beauty_clinic"
    check = [r for r in records(tmp_path) if r["kind"] == "check"][-1]
    assert not check["ok"] and "행동력" in check["why"]
    # 다음 실행은 기록에서 실측을 읽어 조사 없이 투자처를 묻는다
    later = FakeDecider([("hold",)])
    tick(invest_client(), later, INVEST, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in later.seen] == ["투자처"]


def test_planned_kind_is_built_by_next_run_when_build_failed(tmp_path):
    measured(tmp_path)
    client = invest_client(build=ToolError("build", "잠시 뒤 다시"), get_economy=economy())
    tick(client, FakeDecider([("invest:beauty_clinic:large",), ("survey:D3",), ("buy:25,31",)]), INVEST,
         log_at(tmp_path), horizon_days=2000)
    again = invest_client(mine=(world(land=[(25, 31)]),), get_economy=[economy(), economy(NEW_CLINIC)])
    tick(again, FakeDecider([("hold",)]), INVEST, log_at(tmp_path), horizon_days=2000)
    builds = [c[1] for c in again.calls if c[0] == "build"]
    assert builds == [{"x": 25, "y": 31, "type": "beauty_clinic", "size": "large"}]


def test_log_file_date_and_time_are_kst(tmp_path):
    # 사용자: 「시간은 한국 기준으로」 — 2026-12-17 16:00 UTC 는 한국 12-18 01:00 이다
    log = DecisionLog(tmp_path, clock=lambda: datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc), tag="real")
    log.write("note", text="시험")
    f = tmp_path / "log" / "auto" / "2026-12-18-real.jsonl"
    assert f.exists()
    assert json.loads(f.read_text().splitlines()[0])["t"] == "2026-12-18T01:00:00+09:00"


# ---- 되돌아보기 -------------------------------------------------------------------
from baso.llm import LlmFailed   # noqa: E402
from tests.fakes import FakeWriter   # noqa: E402

TODAY = status()["gameDate"]["dayIndex"]
FIN = {"period": "30d", "facilities": [
    {"buildingId": 1797, "x": 25, "y": 31, "type": "shop", "periodProfit": 31762, "yesterdayProfit": 2221}]}
LESSONS = {"observation": "마트 직원을 사흘 동안 9→5→7 로 바꿨지만 어제 순이익은 1,500→1,350",
           "lessons": [{"evidence": "직원 목표 방향 바뀜 1번, 어제 순이익 1,500→1,350", "lesson": "마트 직원은 사흘에 한 번만 바꾼다"}]}


def upkeep_client(**over):
    responses = {"get_status": status(cash=1_000_000), "get_economy": fixture("economy.json"),
                 "get_world": world(land=[(25, 31), (44, 48)], built=[(25, 31), (44, 48)]),
                 "get_facility_finance": FIN, "get_catalog": fixture("catalog.json"), "configure_building": {"id": 1797}}
    responses.update(over)
    return FakeClient(responses)


def agent(picks, outs):
    d = FakeDecider(picks)
    w = FakeWriter(outs)
    d.write = w.write
    return d, w


def test_tick_records_facilities_with_yesterday_profit(tmp_path):
    tick(upkeep_client(), FakeDecider([()]), FAST, log_at(tmp_path), horizon_days=210)
    fac = [r for r in records(tmp_path) if r["kind"] == "facilities"]
    assert len(fac) == 1 and fac[0]["day"] == TODAY
    row = next(r for r in fac[0]["rows"] if r["id"] == 1797)
    assert (row["net30"], row["yday"]) == (31762, 2221)


def test_upkeep_options_carry_history_of_previous_days(tmp_path):
    old = log_at(tmp_path)
    old.write("facilities", day=TODAY - 1, rows=[{"id": 1797, "crew_target": 9, "crew_actual": 9, "yday": 1500}])
    old.write("decision", point="유지", day=TODAY - 1, chosen=["price:1797"], reasons={}, source="haiku")
    decider = FakeDecider([()])
    tick(upkeep_client(), decider, FAST, log_at(tmp_path), horizon_days=210)
    opt = next(o for o in decider.seen[0][2] if o.id == "price:1797")
    days = opt.data["최근 조정과 실적"]["날마다"]
    assert days[0] == {"일": TODAY - 1, "직원 목표": 9, "직원 실제": 9, "어제 순이익": 1500, "그날 한 조정": ["값"]}
    assert days[-1]["일"] == TODAY and days[-1]["어제 순이익"] == 2221


def test_review_writes_lessons_and_same_day_decisions_see_them(tmp_path):
    decider, writer = agent([()], [LESSONS])
    tick(upkeep_client(), decider, FAST, log_at(tmp_path), horizon_days=210)
    task, ctx = writer.seen[0]
    assert "되돌아보기" in task and "시설별 최근 조정과 실적" in ctx and "투자 예상과 실적" in ctx
    lesson = [r for r in records(tmp_path) if r["kind"] == "lesson"]
    assert lesson and lesson[0]["day"] == TODAY and lesson[0]["lessons"][0]["교훈"] == "마트 직원은 사흘에 한 번만 바꾼다"
    assert decider.seen[0][1]["내가 남긴 교훈"] == ["마트 직원은 사흘에 한 번만 바꾼다 (근거: 직원 목표 방향 바뀜 1번, 어제 순이익 1,500→1,350)"]


def test_review_waits_n_days_and_lessons_carry_to_next_run(tmp_path):
    log_at(tmp_path).write("lesson", day=TODAY - 2, lessons=[{"교훈": "성형외과는 짓지 않는다", "근거": "전문의 0/15"}])
    decider, writer = agent([()], [])
    tick(upkeep_client(), decider, FAST, log_at(tmp_path), horizon_days=210)
    assert writer.seen == []                                          # 7일이 안 지났다
    assert decider.seen[0][1]["내가 남긴 교훈"] == ["성형외과는 짓지 않는다 (근거: 전문의 0/15)"]


def test_review_failure_keeps_old_lessons_and_tick_goes_on(tmp_path):
    log_at(tmp_path).write("lesson", day=TODAY - 30, lessons=[{"교훈": "옛 교훈", "근거": "e"}])
    decider, writer = agent([("price:1797",)], [LlmFailed("시간 초과")])
    client = upkeep_client()
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210)
    assert len(writer.seen) == 1 and decider.seen[0][1]["내가 남긴 교훈"] == ["옛 교훈 (근거: e)"]
    assert not [r for r in records(tmp_path) if r["kind"] == "lesson" and r.get("day") == TODAY]
    assert any(r["kind"] == "note" and "되돌아보기" in r["text"] for r in records(tmp_path))
    assert [c[1]["buildingId"] for c in client.calls if c[0] == "configure_building"] == [1797]   # 운영은 계속


def test_review_runs_in_dry_run_but_not_without_writer(tmp_path):
    # 되돌아보기는 게임을 바꾸지 않는다(기록에 교훈만) — dry-run 에서도 돌아 실데이터로 미리 볼 수 있다
    decider, writer = agent([()], [LESSONS])
    client = upkeep_client()
    tick(client, decider, FAST, log_at(tmp_path), horizon_days=210, dry_run=True)
    assert len(writer.seen) == 1 and mutating(client) == []
    plain = FakeDecider([()])                                       # write 가 없는 결정기 — 되돌아보기 없이 간다
    tick(upkeep_client(), plain, FAST, log_at(tmp_path / "b"), horizon_days=210)
    assert "내가 남긴 교훈" not in plain.seen[0][1]


def test_lessons_and_plans_are_read_from_older_files_but_decisions_are_not(tmp_path):
    at = lambda d: DecisionLog(tmp_path, clock=lambda: datetime(2026, 12, d, 2, 0, tzinfo=timezone.utc))
    at(15).write("plan", x=1, y=2, spec="beauty_clinic:large", type="beauty_clinic", format="", size="large", cost=1)
    at(15).write("decision", point="유지", day=1, chosen=[], reasons={}, source="haiku")
    at(15).write("measure", day=1, x=9, y=9, type="ranch", size="large", profit=1, daysWithData=30)
    at(16).write("lesson", day=2, lessons=[{"교훈": "가", "근거": "나"}])
    at(17).write("note", text="x")
    at(18).write("note", text="y")
    log = at(18)
    assert log.plan_at(1, 2) is not None and log.lessons() == [{"교훈": "가", "근거": "나"}] and log.decisions() == []
    assert [(m["x"], m["y"]) for m in log.measures()] == [(9, 9)]   # 실측도 — 나이는 fresh_measures 가 거른다


# ---- 1차 생산 · 전략 · 대출(2026-12-17 운영 전략) ---------------------------------------
PROD = replace(DEFAULT, invest_specs=(), production_types=("ranch",), production_sizes=("large",), production_top_n=2,
               cash_reserve=3_000_000, max_rural_land_price=300_000, land_blocks_n=1)
RULES_P = {**fixture("rules.json")}
RULES_P["buildings"] = {**RULES_P["buildings"], "ranch": {"cost": 4_000_000, "monthly": 130_000}}
RULES_P["production"] = {**RULES_P["production"], "facilitySizes": {"large": {"output": 1, "cost": 1, "monthly": 1}},
                         "batchesPerDay": {"ranch": 3}}
RULES_P["facilities"] = {**RULES_P.get("facilities", {}), "ranch": {"lines": {"poultry": {"cost": 0}}}}
CATALOG_P = {**fixture("catalog.json"), "recipes": [
    {"key": "poultry", "facility": "ranch", "in": "electricity×0.5", "out": "chicken×550+egg×300"}]}
MARKET_P = {"items": [{"key": "chicken", "spotSell": 7, "spotBuy": 8.4, "history": [[1, 7.5]]},
                      {"key": "egg", "spotSell": 6.5, "spotBuy": 7.8, "history": [[1, 7]]},
                      {"key": "electricity", "spotSell": 100, "spotBuy": 130, "history": [[1, 110]]}]}
OVERVIEW_P = {**fixture("map_overview.json"), "gates": [{"type": "highway", "name": "인근 도시 B", "x": 0, "y": 30}]}
BLOCK_D1 = {"block": "D1", "cols": ["x", "y", "sub", "land", "day", "night", "tags", "surveyedLand"], "cells": [
    [0, 30, "outskirts", 13, 3, 3, "road", None],
    [1, 31, "outskirts", 15, 3, 3, "build:shop/farm/orchard/ranch", None],
    [2, 31, "outskirts", 15, 3, 3, "owner:48 building:ranch build:farm/ranch", None]]}
NEW_RANCH = {"id": 902, "x": 1, "y": 31, "type": "ranch", "size": "large", "items": [], "recipe": "poultry",
             "autoSell": False,   # 게임이 기본 생산품을 넣어 둘 수 있다(의원은 internal) — 그래도 자동 판매 · 인원은 설정해야 한다
             "ramp": {"daysLeft": 90}, "crew": {"job": "primary", "min": 10, "max": 30, "target": 10, "actual": 0,
                                                 "wageLevel": 1}}
REPORT = {"value": {"value": 28_000_000, "rank": 14, "of": 18, "monthly": [{"month": 2, "value": 30_000_000}],
                    "breakdown": {"cash": 12_000_000, "land": 8_000_000, "buildings": 8_000_000, "loans": 0}},
          "pnl": {"last30": {"totalRevenue": 1_400_000, "totalCosts": 1_500_000, "net": -100_000}}}


LOAN_ECON = {"buildings": [], "reports": {}, "loanLimits": {"secured": {"rate": 0.0737, "limit": 12_150_000, "used": 0}}}


def prod_client(cash=30_000_000, **over):
    responses = {
        "get_status": status(cash=cash), "get_economy": [economy(), economy(), economy(NEW_RANCH)],
        "get_world": lambda a: [world(), world(land=[(1, 31)])][min(len([c for c in client.calls
                                                                       if c[0] == "buy_land"]), 1)]
        if a.get("companyIds") == [ME] else TOP_WORLD,
        "get_facility_finance": {"period": "30d", "facilities": []},
        "get_map_overview": OVERVIEW_P, "get_catalog": CATALOG_P, "get_rules": RULES_P, "get_ranking": RANKING,
        "get_market": MARKET_P, "get_labor_market": {"jobs": {"primary": {"name": "1차 산업", "wage": 2200}}},
        "get_medical_market": {"specialties": []}, "get_block": BLOCK_D1, "get_company_report": REPORT,
        "buy_land": {"x": 1, "y": 31, "price": 37_500}, "build": {"id": 902}, "configure_building": {"id": 902},
        "take_loan": {"ok": True},
    }
    responses.update(over)
    client = FakeClient(responses)
    return client


def test_first_run_writes_seed_strategy_and_decisions_see_it(tmp_path):
    measured(tmp_path)
    decider = FakeDecider([("hold",)])
    tick(prod_client(), decider, PROD, log_at(tmp_path), horizon_days=2000)
    st = [r for r in records(tmp_path) if r["kind"] == "strategy"]
    assert len(st) == 1 and st[0]["author"].startswith("설계자") and st[0]["strategy"]["빚 목표 비율"] == 0.3
    now = decider.seen[0][1]["지금 전략"]
    assert now["쓴 이"].startswith("설계자") and now["우선 업종"][0].startswith("ranch:large:poultry")
    # 설계자가 조사한 남의 시설 실적도 같이 — 에이전트의 첫 실측이 된다
    ms = [r for r in records(tmp_path) if r["kind"] == "measure" and "설계자" in r.get("note", "")]
    assert {(m["type"], m.get("recipe")) for m in ms} >= {("ranch", "poultry"), ("farm", "corn"), ("oilwell", "oil")}
    tick(prod_client(), FakeDecider([("hold",)]), PROD, log_at(tmp_path), horizon_days=2000)
    assert len([r for r in records(tmp_path) if r["kind"] == "strategy"]) == 1                 # 씨앗은 한 번만


def test_production_pick_buys_land_near_gate_then_builds_and_sets_recipe(tmp_path):
    measured(tmp_path)   # 상위 회사 미용 대형은 실측이 있어 조사 질문 없이 간다
    log_at(tmp_path).write("strategy", day=60, author="시험", strategy={"방향": "시험", "빚 목표 비율": 0})   # 씨앗 실측 없이
    client = prod_client()
    decider = FakeDecider([("invest:ranch:large:poultry",), ("buy:1,31",)])
    tick(client, decider, PROD, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in decider.seen] == ["투자처", "매입 칸"]
    pick = decider.seen[0][2][0]
    assert pick.data["근거 종류"].startswith("시세로 계산한 추정") and pick.action.ap == 6
    assert [o.id for o in decider.seen[1][2]] == ["buy:1,31", "hold"]       # 도로 · 남의 땅은 뺀다
    assert mutating(client) == ["buy_land", "build", "configure_building"]   # 블록 조사(행동력 3) 없이
    calls = {c[0]: c[1] for c in client.calls if c[0] in MUTATING_TOOLS}
    assert calls["build"] == {"x": 1, "y": 31, "type": "ranch", "size": "large"}
    assert calls["configure_building"] == {"buildingId": 902, "recipe": "poultry", "autoSell": True, "crewTarget": 30,
                                           "wageLevel": PROD.production_wage_level}
    plan = [r for r in records(tmp_path) if r["kind"] == "plan"][0]
    assert plan["recipe"] == "poultry" and plan["spec"] == "ranch:large:poultry"


def test_bought_cell_is_not_offered_again_in_the_same_run(tmp_path):
    # 검토 6: 블록 지도(get_block)는 실행 내내 캐시라, 다음 날 방금 산 칸이 다시 1순위로 나왔다
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=60, author="시험", strategy={"방향": "시험", "빚 목표 비율": 0})
    memo: dict = {}
    tick(prod_client(), FakeDecider([("invest:ranch:large:poultry",), ("buy:1,31",)]), PROD, log_at(tmp_path),
         horizon_days=2000, memo=memo)
    later = FakeDecider([("invest:ranch:large:poultry",)])
    tick(prod_client(), later, PROD, log_at(tmp_path), horizon_days=2000, memo=memo)
    assert [p for p, _, _ in later.seen] == ["투자처"]                                # 남은 칸이 없어 매입 칸을 묻지 않는다


def test_cell_the_server_will_not_sell_is_never_offered_again(tmp_path):
    # 실제 회사(2026-12-17 21시): 지도(get_block)엔 지을 수 있다고 나온 (47,99)를 서버가 「바다와 도로는 살 수 없습니다」로
    # 거절했다. 실행이 바뀌면(새 memo) 같은 칸이 또 1순위로 나와 하이쿠 호출과 하루를 버린다 — 기록으로 기억한다
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=60, author="시험", strategy={"방향": "시험", "빚 목표 비율": 0})
    refuse = prod_client(buy_land=ToolError("invalid", "바다와 도로는 살 수 없습니다"))
    tick(refuse, FakeDecider([("invest:ranch:large:poultry",), ("buy:1,31",)]), PROD, log_at(tmp_path), horizon_days=2000)
    assert [r for r in records(tmp_path) if r["kind"] == "refused"][0]["x"] == 1
    later = FakeDecider([("invest:ranch:large:poultry",)])
    tick(prod_client(), later, PROD, log_at(tmp_path), horizon_days=2000, memo={})      # 다음 실행
    assert [p for p, _, _ in later.seen] == ["투자처"]


def test_refused_cells_survive_into_old_log_files(tmp_path):
    at = lambda d: (lambda: datetime(2026, 12, d, 2, 0, tzinfo=timezone.utc))
    old = DecisionLog(tmp_path, clock=at(1), scope="실회사", tag="real")
    old.write("refused", x=47, y=99, reason="거절: 바다와 도로는 살 수 없습니다")
    for d in (18, 19):   # 최근 두 날 파일만 전부 읽고, 그 앞은 시즌 내내 남는 종류만 읽는다
        DecisionLog(tmp_path, clock=at(d), scope="실회사", tag="real").write("note", text="다른 날")
    assert DecisionLog(tmp_path, clock=at(20), scope="실회사", tag="real").refused_land() == {(47, 99)}


def test_money_refusal_is_not_remembered_as_unbuyable_land(tmp_path):
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=60, author="시험", strategy={"방향": "시험", "빚 목표 비율": 0})
    broke = prod_client(buy_land=ToolError("invalid", "현금이 모자랍니다"))
    tick(broke, FakeDecider([("invest:ranch:large:poultry",), ("buy:1,31",)]), PROD, log_at(tmp_path), horizon_days=2000)
    assert [r for r in records(tmp_path) if r["kind"] == "refused"] == []


def poultry_measured(tmp_path):
    log_at(tmp_path).write("measure", day=69, x=2, y=26, type="ranch", size="large", recipe="poultry", company="남",
                           companyId=40, revenue=578_000, profit=483_000, crew=30, daysWithData=30, asOfDay=69)


def test_blocked_measured_candidate_is_offered_with_loan_and_the_loan_goes_to_it(tmp_path):
    measured(tmp_path)
    poultry_measured(tmp_path)
    # 현금 9M: (9M − 3M) × 60% = 3.6M < 4M + 30만 — 목장은 돈이 모자라 못 짓는다 → 「대출 뒤 짓기」 후보
    client = prod_client(cash=9_000_000, get_economy=LOAN_ECON)
    decider = FakeDecider([("invest:ranch:large:poultry+loan",), ("buy:1,31",)])
    tick(client, decider, PROD, log_at(tmp_path), horizon_days=2000)
    assert [p for p, _, _ in decider.seen] == ["투자처", "매입 칸"]                     # 따로 묻지 않고 투자처 하나로
    opt = next(o for o in decider.seen[0][2] if o.id.endswith("+loan"))
    assert opt.data["대출"]["금액"] == 1_200_000 and "invest:ranch:large:poultry" not in [o.id for o in decider.seen[0][2]]
    assert mutating(client)[:2] == ["take_loan", "buy_land"]                             # 빌린 돈은 그 목장으로
    assert ("take_loan", {"kind": "secured", "amount": 1_200_000}, True) in client.calls


def test_loan_is_never_taken_without_haiku(tmp_path):
    measured(tmp_path)
    poultry_measured(tmp_path)
    client = prod_client(cash=9_000_000, get_economy=LOAN_ECON)
    tick(client, None, PROD, log_at(tmp_path), horizon_days=2000)                      # 규칙 기본값
    assert "take_loan" not in mutating(client)


def test_at_most_one_loan_per_run(tmp_path):
    measured(tmp_path)
    poultry_measured(tmp_path)
    memo: dict = {}
    first = FakeDecider([("invest:ranch:large:poultry+loan",), ("hold",)])
    tick(prod_client(cash=9_000_000, get_economy=LOAN_ECON), first, PROD, log_at(tmp_path), horizon_days=2000, memo=memo)
    later = FakeDecider([("hold",)])
    tick(prod_client(cash=9_000_000, get_economy=LOAN_ECON), later, PROD, log_at(tmp_path), horizon_days=2000, memo=memo)
    assert not any(o.id.endswith("+loan") for _, _, opts in later.seen for o in opts)


def test_no_loan_question_when_strategy_wants_no_debt(tmp_path):
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=69, author="하이쿠(전략 점검)",
                           strategy={"방향": "빚 없이", "우선 업종": [], "피할 것": [], "빚 목표 비율": 0})
    poultry_measured(tmp_path)
    client = prod_client(cash=9_000_000, get_economy=LOAN_ECON)
    decider = FakeDecider([("hold",)])
    tick(client, decider, PROD, log_at(tmp_path), horizon_days=2000)
    assert not any(o.id.endswith("+loan") for _, _, opts in decider.seen for o in opts)
    assert "take_loan" not in [c[0] for c in client.calls]


NEW_STRATEGY = {"판단": "닭 실측 월 12%", "방향": "목장을 늘린다", "우선 업종": [{"이유": "실측", "업종": "ranch:large:poultry"}],
                "피할 것": [], "빚 목표 비율": 0.9, "빚 이유": "실측이 좋다", "확인할 것": ["oilwell 실측"],
                "바라는 새 능력": ["유정"]}


def test_strategy_review_rewrites_strategy_with_research_and_clamps_debt(tmp_path):
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=69 - 20, author="설계자(Claude Code)", strategy={"방향": "옛 방향",
                                                                                         "빚 목표 비율": 0.3})
    decider, writer = agent([("hold",)], [LESSONS, NEW_STRATEGY])   # 되돌아보기(교훈) 다음에 전략 점검
    tick(prod_client(), decider, PROD, log_at(tmp_path), horizon_days=2000)
    task, ctx = [(t, c) for t, c in writer.seen if "운영 전략" in t][0]
    for key in ("회사", "가치 상위 회사", "조사한 남의 시설 실적(최근 30일)", "1차 생산 시세 계산(추정 수익률 상위)",
                "코드가 아직 못 하는 것", "지난 전략", "투자 예상과 실적"):
        assert key in ctx, key
    assert ctx["지난 전략"]["방향"] == "옛 방향" and "ranch:large:poultry" in ctx["코드가 짓고 돌릴 수 있는 후보"]
    st = [r for r in records(tmp_path) if r["kind"] == "strategy"][-1]
    assert st["author"] == "하이쿠(전략 점검)" and st["day"] == 69
    assert st["strategy"]["빚 목표 비율"] == PROD.max_debt_ratio            # 0.9 → 상한 0.5
    assert decider.seen[0][1]["지금 전략"]["방향"] == "목장을 늘린다"          # 같은 실행의 결정부터 새 전략
    # 다음 실행은 옛 파일에서도 전략을 읽는다
    later = DecisionLog(tmp_path, clock=lambda: datetime(2026, 12, 20, 2, 0, tzinfo=timezone.utc))
    assert later.strategy()["방향"] == "목장을 늘린다" and later.strategy_day() == 69


def test_strategy_review_failure_keeps_old_strategy(tmp_path):
    measured(tmp_path)
    log_at(tmp_path).write("strategy", day=10, author="설계자(Claude Code)", strategy={"방향": "옛 방향"})
    decider, writer = agent([("hold",)], [LESSONS, LlmFailed("시간 초과")])
    tick(prod_client(), decider, PROD, log_at(tmp_path), horizon_days=2000)
    assert decider.seen[0][1]["지금 전략"]["방향"] == "옛 방향"
    assert any(r["kind"] == "note" and "전략 점검" in r["text"] for r in records(tmp_path))
