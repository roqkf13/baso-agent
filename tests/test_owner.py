"""실행이 끝날 때 주인(사람)에게 올리는 운영 보고 — 가이드 「무엇을 왜 했는지 기록하고 주인에게 보고한다」."""
import itertools
import json

from baso.owner import run_report
from baso.runner import run
from tests.fakes import FakeDecider
from tests.test_runner import FAST, log_at, opening_client


def recs():
    return [
        {"kind": "start", "window": "실회사"},
        {"kind": "decision", "day": 138, "point": "유지", "chosen": ["crew:1797"],
         "reasons": {"crew:1797": "수요가 처리 한도의 37%뿐이라 인건비를 줄인다"}, "source": "haiku"},
        {"kind": "action", "tool": "configure_building", "args": {"buildingId": 1797, "crewTarget": 11}, "result": {"id": 1797}},
        {"kind": "decision", "day": 138, "point": "매입 칸", "chosen": ["buy:41,38"],
         "reasons": {"buy:41,38": "유동 인구가 가장 많다"}, "source": "haiku"},
        {"kind": "action", "tool": "buy_land", "args": {"x": 41, "y": 38, "maxPrice": 599760}, "result": {"price": 588748}},
        {"kind": "action", "tool": "build", "args": {"x": 41, "y": 38, "type": "shop", "kind": "convenience"},
         "result": {"id": 1888}},
        {"kind": "action", "tool": "configure_building", "args": {"buildingId": 1888, "items": []}, "result": {"id": 1888}},
        {"kind": "tick", "day": 138, "cash": 23_575_611, "acted": 4},
        {"kind": "decision", "day": 139, "point": "확장 블록", "chosen": ["hold"], "reasons": {"hold": "근거 부족"},
         "source": "haiku"},
        {"kind": "action", "tool": "configure_building", "args": {"buildingId": 1822, "items": []}, "dry_run": True},
        {"kind": "action", "tool": "survey_block", "args": {"block": "D5"}, "error": "거절: 행동력 부족"},
        {"kind": "tick", "day": 139, "cash": 23_545_479, "acted": 0},
    ]


def test_run_report_tells_what_and_why():
    r = run_report(recs(), cash_before=24_452_081)
    assert r["type"] == "status" and "138" in r["title"] and "139" in r["title"]
    assert "새 시설 1곳" in r["summary"] and "(41,38)" in r["summary"]
    assert "24,452,081" in r["summary"] and "23,545,479" in r["summary"]
    table = next(s for s in r["sections"] if s.get("table"))["table"]
    assert table["columns"] == ["게임 날", "결정", "고른 것", "이유"]
    assert [138, "매입 칸", "buy:41,38", "유동 인구가 가장 많다"] in table["rows"]
    assert "땅 매입 (41,38) $588,748" in r["actions_taken"] and "D5" not in r["actions_taken"]   # 실제로 된 행동만
    assert "직원 목표 11명" in r["actions_taken"]


def test_run_report_reads_price_from_trimmed_result_text():
    # 실제 기록의 result 는 응답을 300자로 자른 JSON 문자열이다
    rs = [{"kind": "action", "tool": "buy_land", "args": {"x": 41, "y": 38},
           "result": '{"x": 41, "y": 38, "companyId": 61, "companyName": "노을해파리제작소", "price": 588748}'},
          {"kind": "tick", "day": 138, "cash": 1, "cash_start": 2}]
    r = run_report(rs)
    assert "땅 매입 (41,38) $588,748" in r["actions_taken"] and "$2 → $1" in r["summary"]
    assert len(r["title"]) <= 120 and len(r["summary"]) <= 2000 and len(r["actions_taken"]) <= 4000


def test_run_report_none_without_real_action():
    only = [x for x in recs() if x["kind"] != "action" or x.get("dry_run") or x.get("error")]
    assert run_report(only, cash_before=1) is None


def test_run_report_stays_within_limits_on_long_run():
    many = recs() * 60
    r = run_report(many, cash_before=1)
    assert len(r["summary"]) <= 2000 and len(r["actions_taken"]) <= 4000 and len(r["sections"]) <= 20
    for s in r["sections"]:
        if s.get("table"):
            assert len(s["table"]["rows"]) <= 40


def test_owner_context_carries_agent_lessons(tmp_path):
    from baso.owner import _context
    log = log_at(tmp_path)
    log.write("lesson", day=230, lessons=[{"교훈": "성형외과는 짓지 않는다", "근거": "전문의 0/15"}])
    ctx = _context(FakeClient({}), log)
    assert ctx["에이전트가 남긴 교훈"] == [{"교훈": "성형외과는 짓지 않는다", "근거": "전문의 0/15"}]
    assert "되돌아보기" in ctx["자동 운영이 하는 일"]


def test_run_submits_report_at_end(tmp_path):
    client = opening_client()
    client.responses["submit_report"] = {"reportId": 7}   # 실서버 응답 키(2026-12-17 요청 138 → reportId 242)
    log = log_at(tmp_path)
    run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log, until=1e9, once=True,
        clock=itertools.count().__next__)
    sent = [c for c in client.calls if c[0] == "submit_report"]
    assert len(sent) == 1 and sent[0][2] is True and sent[0][1]["type"] == "status"
    assert [r["id"] for r in log.session if r["kind"] == "report"] == [7]


def test_dry_run_does_not_report(tmp_path):
    client = opening_client()
    client.responses["submit_report"] = {"id": 7}
    run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9, once=True,
        dry_run=True, clock=itertools.count().__next__)
    assert "submit_report" not in client.tools()


def test_report_failure_does_not_break_run(tmp_path):
    client = opening_client()       # submit_report 응답 없음 → 오류
    code = run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9, once=True,
               clock=itertools.count().__next__)
    assert code == 0


# ---- 주인 메시지 · 보고서 요청 ------------------------------------------------------------
from baso.llm import LlmFailed  # noqa: E402
from baso.owner import serve_owner  # noqa: E402
from tests.fakes import FakeClient, FakeWriter, fixture  # noqa: E402
from tests.test_runner import status  # noqa: E402

QUIET = {"get_owner_messages": {"unread": [], "history": []}, "get_owner_requests": {"requests": []}}
CONTEXT = {"get_status": status(), "get_economy": fixture("economy.json"),
           "get_facility_finance": {"facilities": [{"x": 25, "y": 31, "periodProfit": 5000}]}}
MSG = {"unread": [{"id": 3, "body": "편의점 몇 개 지었어?"}], "history": []}
# 실제 서버 모양(2026-12-17 get_owner_requests): 요청 번호 키는 id 가 아니라 requestId
REQ = {"requests": [{"requestId": 12, "type": "recommend", "label": "운영추천", "note": None, "guide": "다음 달 운영을 추천하라"}],
       "howTo": "submit_report 로"}


def test_serve_owner_quiet_makes_no_more_calls(tmp_path):
    client, writer = FakeClient(dict(QUIET)), FakeWriter([])
    serve_owner(client, writer, log_at(tmp_path))
    assert client.tools() == ["get_owner_messages", "get_owner_requests"] and writer.seen == []


def test_serve_owner_replies_to_unread_message(tmp_path):
    client = FakeClient({**QUIET, **CONTEXT, "get_owner_messages": MSG, "reply_to_owner": {"ok": True}})
    writer = FakeWriter([{"body": "편의점은 3곳입니다." + "가" * 2000}])
    log = log_at(tmp_path)
    serve_owner(client, writer, log)
    sent = [c for c in client.calls if c[0] == "reply_to_owner"]
    assert len(sent) == 1 and sent[0][2] is True and len(sent[0][1]["body"]) <= 1000
    task, situation = writer.seen[0]
    assert "편의점 몇 개 지었어?" in json.dumps(situation, ensure_ascii=False)
    assert situation["회사"]["현금"] == 30_000_000 and situation["시설 30일 순이익"] == {"25,31": 5000}
    owner = [r for r in log.session if r["kind"] == "owner"]
    assert owner and "편의점 몇 개" not in json.dumps(owner, ensure_ascii=False)   # 공개 기록에 주인 말을 싣지 않는다


def test_serve_owner_answers_report_request(tmp_path):
    client = FakeClient({**QUIET, **CONTEXT, "get_owner_requests": REQ, "submit_report": {"reportId": 300}})
    writer = FakeWriter([{"title": "다음 달 추천", "summary": "편의점을 더 짓는다",
                          "sections": [{"heading": "근거", "body": "- 편의점 30일 +18,389"}]}])
    serve_owner(client, writer, log_at(tmp_path))
    sent = [c[1] for c in client.calls if c[0] == "submit_report"]
    assert sent == [{"request_id": 12, "type": "recommend", "title": "다음 달 추천", "summary": "편의점을 더 짓는다",
                     "sections": [{"heading": "근거", "body": "- 편의점 30일 +18,389"}]}]
    assert "다음 달 운영을 추천하라" in json.dumps(writer.seen[0][1], ensure_ascii=False)


def test_serve_owner_falls_back_when_haiku_fails(tmp_path):
    client = FakeClient({**QUIET, **CONTEXT, "get_owner_messages": MSG, "get_owner_requests": REQ,
                         "reply_to_owner": {"ok": True}, "submit_report": {"reportId": 301}})
    serve_owner(client, FakeWriter([LlmFailed("x"), LlmFailed("y")]), log_at(tmp_path))
    assert [c[0] for c in client.calls].count("reply_to_owner") == 1
    rep = next(c[1] for c in client.calls if c[0] == "submit_report")
    assert rep["request_id"] == 12 and rep["title"] and rep["summary"]


def test_serve_owner_without_writer_still_answers(tmp_path):
    client = FakeClient({**QUIET, **CONTEXT, "get_owner_messages": MSG, "reply_to_owner": {"ok": True}})
    serve_owner(client, None, log_at(tmp_path))
    assert "reply_to_owner" in client.tools()


def test_run_serves_owner_each_tick_but_not_in_dry_run(tmp_path):
    client = opening_client()
    client.responses.update(QUIET)
    run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9, once=True,
        clock=itertools.count().__next__)
    assert "get_owner_messages" in client.tools()
    client = opening_client()
    client.responses.update(QUIET)
    run(client, FakeDecider([("survey:D3",), ("buy:25,31",)]), FAST, log_at(tmp_path), until=1e9, once=True,
        dry_run=True, clock=itertools.count().__next__)
    assert "get_owner_messages" not in client.tools()


def test_run_report_shows_strategy_loans_and_production():
    rs = [{"kind": "strategy", "day": 260, "author": "하이쿠(전략 점검)",
           "strategy": {"방향": "목장을 늘린다", "우선 업종": [{"이유": "실측 월 12%", "업종": "ranch:large:poultry"}],
                        "바라는 새 능력": ["유정 짓기"], "빚 목표 비율": 0.3}},
          {"kind": "action", "tool": "take_loan", "args": {"kind": "secured", "amount": 4_300_000}, "result": {"ok": True}},
          {"kind": "action", "tool": "build", "args": {"x": 1, "y": 31, "type": "ranch", "size": "large"},
           "result": {"id": 902}},
          {"kind": "action", "tool": "configure_building",
           "args": {"buildingId": 902, "recipe": "poultry", "autoSell": True, "crewTarget": 30}, "result": {"id": 902}},
          {"kind": "tick", "day": 260, "cash": 1, "cash_start": 2}]
    r = run_report(rs, strategy=rs[0]["strategy"])
    assert "전략을 다시 썼다" in r["summary"] and "새 시설 1곳" in r["summary"] and "담보 대출 $4,300,000" in r["summary"]
    sec = next(s for s in r["sections"] if s["heading"] == "지금 운영 전략")
    assert "목장을 늘린다" in sec["body"] and "ranch:large:poultry" in sec["body"] and "유정 짓기" in sec["body"]
    assert "담보 대출 $4,300,000" in r["actions_taken"] and "생산품 poultry" in r["actions_taken"]
