"""주인(사람)에게 올리는 운영 보고.

가이드(guide://quickstart 「운영 원칙」 · server instructions): 무엇을 왜 했는지 기록하고 주인에게 보고한다.
한 번의 실행 기록(결정 · 행동 · 하루 요약)에서 그대로 만든다 — 하이쿠를 다시 부르지 않고, 기록에 없는 말을 지어내지 않는다.
"""
from __future__ import annotations

import json
import re

MAX_ROWS = 40          # 표 한 개 행 수 — 보고서가 읽히는 길이로
MAX_SUMMARY = 2000     # submit_report 한도
MAX_ACTIONS = 4000


def _done(r: dict) -> bool:
    """실제로 게임을 바꾼 행동(시험 모드 · 거절 · 오류 제외)."""
    return r.get("kind") == "action" and not r.get("dry_run") and not r.get("error")


def _cut(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _result_number(r: dict, key: str) -> float | None:
    """기록의 result 는 응답 앞부분을 자른 JSON 문자열이다(runner._brief) — 통째로 못 읽으면 그 키만 찾는다."""
    res = r.get("result")
    if isinstance(res, dict):
        v = res.get(key)
        return float(v) if isinstance(v, (int, float)) else None
    m = re.search(rf'"{key}":\s*(-?[0-9.]+)', res or "")
    return float(m.group(1)) if m else None


def _action_line(r: dict) -> str:
    a = r.get("args") or {}
    t = r["tool"]
    if t == "buy_land":
        price = _result_number(r, "price")
        return f"땅 매입 ({a.get('x')},{a.get('y')})" + (f" ${price:,.0f}" if price is not None else "")
    if t == "build":
        return f"건설 ({a.get('x')},{a.get('y')}) {a.get('kind') or a.get('type')} {a.get('size', '')}".rstrip()
    if t == "survey_block":
        return f"블록 조사 {a.get('block')}"
    if t == "take_loan":
        return f"{'담보' if a.get('kind') == 'secured' else '신용'} 대출 ${_num(a.get('amount')):,.0f}"
    if t == "survey_facility":
        return f"남의 시설 조사 ({a.get('x')},{a.get('y')})"
    if t == "configure_building":
        what = []
        if a.get("recipe"):
            what.append(f"생산품 {a['recipe']}" + (" · 자동 판매" if a.get("autoSell") else ""))
        if "crewTarget" in a:
            what.append(f"직원 목표 {a['crewTarget']}명")
        if "items" in a:
            what.append("품목 · 값 " + ", ".join(f"{i['item']} ${i['price']}" for i in a["items"]) if a["items"] else "품목 · 값")
        if "wageLevel" in a:
            what.append(f"임금 수준 {a['wageLevel']}")
        if "autoBuy" in a:
            what.append(f"자동 매입 {'켬' if a['autoBuy'] else '끔'}")
        return f"건물 {a.get('buildingId')} 설정: " + " · ".join(what)
    return f"{t} {json.dumps(a, ensure_ascii=False)}"


def run_report(records: list[dict], cash_before: float | None = None, strategy: dict | None = None) -> dict | None:
    """이번 실행의 기록으로 submit_report 인자를 만든다. 실제로 한 행동이 없으면 None(보고할 것이 없다).
    strategy(지금 운영 전략)가 있으면 방향 · 우선 업종 · 바라는 새 능력을 한 절로 싣는다 — 바라는 새 능력은 개발자가 본다."""
    done = [r for r in records if _done(r)]
    if not done:
        return None
    ticks = [r for r in records if r.get("kind") == "tick"]
    days = [r["day"] for r in ticks if "day" in r] or [r["day"] for r in records if "day" in r]
    d0, d1 = (min(days), max(days)) if days else (None, None)
    span = f"게임 {d0}~{d1}일" if d0 != d1 else f"게임 {d0}일"

    built = [r["args"] for r in done if r["tool"] == "build"]
    prices = sum(1 for r in done if r["tool"] == "configure_building" and "items" in (r.get("args") or {}))
    crews = sum(1 for r in done if r["tool"] == "configure_building" and "crewTarget" in (r.get("args") or {}))
    cash_end = ticks[-1].get("cash") if ticks else None
    if cash_before is None and ticks:
        cash_before = ticks[0].get("cash_start")

    parts = [f"{span} 동안 자동 운영(하이쿠가 규칙이 만든 선택지 중에서 고름) — 실제로 한 행동 {len(done)}건."]
    rewrote = [r for r in records if r.get("kind") == "strategy" and str(r.get("author", "")).startswith("하이쿠")]
    if rewrote:
        parts.append(f"전략을 다시 썼다(게임 {rewrote[-1].get('day')}일): {_cut(str((rewrote[-1].get('strategy') or {}).get('방향', '')), 300)}")
    loans = [r["args"] for r in done if r["tool"] == "take_loan"]
    if loans:
        parts.append("담보 대출 " + ", ".join(f"${_num(a.get('amount')):,.0f}" for a in loans) + ".")
    if built:
        parts.append(f"새 시설 {len(built)}곳: " + ", ".join(f"({b.get('x')},{b.get('y')}) {b.get('kind') or b.get('type')}"
                                                          for b in built) + ".")
    if crews:
        parts.append(f"직원 수 조정 {crews}건.")
    if prices:
        parts.append(f"품목 값 조정 {prices}건(어제 판매에서 처리 한도에 막힌 품목은 올리고, 수요에 막힌 품목은 내린다).")
    if cash_before is not None and cash_end is not None:
        parts.append(f"현금 ${cash_before:,.0f} → ${cash_end:,.0f}(땅 · 건물 매입은 현금이 줄어도 자산으로 남는다).")
    summary = _cut(" ".join(parts), MAX_SUMMARY)

    rows = []
    for r in records:
        if r.get("kind") != "decision" or not r.get("chosen") or r.get("chosen") == ["hold"]:
            continue
        reasons = r.get("reasons") or {}
        for c in r["chosen"]:
            rows.append([r.get("day"), r.get("point"), c, _cut(str(reasons.get(c, "")), 200)])
    holds = [[r.get("day"), r.get("point"), "hold", _cut(str((r.get("reasons") or {}).get("hold", "")), 200)]
             for r in records if r.get("kind") == "decision" and r.get("chosen") == ["hold"]]
    sections = [{"heading": "결정과 이유",
                 "body": "하루마다 규칙이 선택지를 만들고 하이쿠가 이유와 함께 골랐다. 위험 한도(예비 현금 · 땅값 상한 · 가게 수 상한)는 코드가 지킨다."
                         + (f" 표는 처음 {MAX_ROWS}건." if len(rows) > MAX_ROWS else ""),
                 "table": {"columns": ["게임 날", "결정", "고른 것", "이유"], "rows": rows[:MAX_ROWS]}}]
    if strategy:
        body = [f"- 방향: {strategy.get('방향', '')}"]
        body += [f"- 우선 업종: {r.get('업종')} — {r.get('이유')}" for r in strategy.get("우선 업종") or []]
        if strategy.get("빚 목표 비율") is not None:
            body.append(f"- 빚 목표: 땅 · 건물 평가의 {_num(strategy.get('빚 목표 비율')):.0%}")
        body += [f"- 바라는 새 능력(코드가 아직 못 하는 일): {x}" for x in strategy.get("바라는 새 능력") or []]
        sections.append({"heading": "지금 운영 전략", "body": _cut("\n".join(body), 1500)})
    if holds:
        sections.append({"heading": "하지 않기로 한 것", "body": "\n".join(f"- {d}일 {p}: {why}" for d, p, _, why in holds[:10])})

    lines = [f"- {_action_line(r)}" for r in done]
    actions = ""
    for i, line in enumerate(lines):
        more = f"\n…외 {len(lines) - i}건"
        if len(actions) + len(line) + 1 + len(more) > MAX_ACTIONS:
            actions += more
            break
        actions += ("\n" if actions else "") + line
    return {"type": "status", "title": _cut(f"자동 운영 보고 — {span}", 120), "summary": summary,
            "sections": sections, "actions_taken": actions}


# ---- 주인 메시지 · 보고서 요청 ------------------------------------------------------------
# 가이드 하루 루프: 「주인 응대가 먼저다」 — get_owner_requests → submit_report, get_owner_messages → reply_to_owner.
# 공개 저장소에 올라가는 기록에는 주인 말과 답장 내용을 싣지 않는다(건수 · 번호만).

REPORT_TYPES = ("status", "recommend", "plan", "improve")
CAN_DO = ("운영 전략 점검(며칠마다 회사 가치 추이 · 상위 회사 구성 · 조사 실측 · 시세 · 시장 포화를 보고 전략을 다시 쓴다) · "
          "투자처 고르기(편의점 · 소형 마트 · 대형 농장 · 과수원 · 목장(추가 설비 없는 품목)을 실측 또는 시세 계산 월 수익률로 비교, "
          "가치 상위 회사 시설을 조사해 실측을 모은다) · 짓기(관문 근처 땅 매입 · 건설 · 생산품과 자동 판매 설정) · "
          "담보 대출(돈이 모자라 못 짓는 실측 좋은 후보가 있을 때, 전략의 빚 목표와 코드 상한 안에서) · 품목 값 · 직원 수 · "
          "자동 매입 · 의료 시설 임금 · 되돌아보기(며칠마다 투자 예상과 실적 · 조정 이력을 보고 교훈을 다시 쓴다)")

REPLY_SCHEMA = {"type": "object", "properties": {"body": {"type": "string"}},
                "required": ["body"], "additionalProperties": False}
REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "sections": {"type": "array", "items": {
            "type": "object", "properties": {"heading": {"type": "string"}, "body": {"type": "string"}},
            "required": ["heading", "body"], "additionalProperties": False}},
    },
    "required": ["title", "summary", "sections"], "additionalProperties": False,
}
REPLY_TASK = ("주인이 남긴 메시지(상황의 「주인 메시지」 중 안 읽은 것)에 답장을 쓴다. 무엇을 했고 무엇을 할지, "
              "물은 것에 대한 답을 상황 자료의 숫자로 짧게(1000자 이내).")
REPORT_TASK = ("주인이 요청한 보고서를 쓴다(상황의 「요청」 — 종류와 작성 지침을 따른다). summary 는 결론부터 몇 문장, "
               "sections 는 3~6개, body 는 markdown. 추천 · 계획은 자동 운영이 하는 일과 주인이 결정할 일을 나눠 적는다.")


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _context(client, log) -> dict:
    """답장 · 보고서에 쓸 사실 자료. 못 읽은 것은 빼고 간다(그 사실을 적는다)."""
    ctx: dict = {"자동 운영이 하는 일": CAN_DO, "최근 결정": log.recent()}
    if log.strategy():
        ctx["지금 운영 전략"] = {**log.strategy_meta(), **log.strategy()}
    if log.lessons():
        ctx["에이전트가 남긴 교훈"] = log.lessons()
    try:
        st = client.call("get_status")
        c = st.get("company") or {}
        ctx["회사"] = {"이름": c.get("name"), "현금": c.get("cash"), "게임 날": (st.get("gameDate") or {}).get("dayIndex"),
                     "자율성": (st.get("autonomy") or {}).get("level")}
    except Exception as e:
        ctx["회사"] = f"못 읽음({type(e).__name__})"
    try:
        eco = client.call("get_economy")
        ctx["시설"] = [{"id": b.get("id"), "종류": b.get("type"), "형식": b.get("format"), "위치": [b.get("x"), b.get("y")],
                      "직원": (b.get("crew") or {}).get("actual"),
                      "품목 · 값": [[i.get("item"), i.get("price")] for i in b.get("items") or []]}
                     for b in eco.get("buildings") or []]
    except Exception as e:
        ctx["시설"] = f"못 읽음({type(e).__name__})"
    try:
        fin = client.call("get_facility_finance", {"period": "30d"})
        ctx["시설 30일 순이익"] = {f"{f['x']},{f['y']}": _num(f.get("periodProfit"))
                             for f in (fin or {}).get("facilities") or []}
    except Exception as e:
        ctx["시설 30일 순이익"] = f"못 읽음({type(e).__name__})"
    mine = run_report(log.session, strategy=log.strategy())
    if mine:
        ctx["이번 실행에서 한 일"] = mine["summary"]
    return ctx


def _fallback_reply(ctx: dict) -> str:
    c = ctx.get("회사") if isinstance(ctx.get("회사"), dict) else {}
    shops = [s for s in ctx.get("시설") or [] if isinstance(s, dict) and s.get("종류") == "shop"]
    now = (f" 지금 게임 {c.get('게임 날')}일, 현금 ${_num(c.get('현금')):,.0f}, 상점 {len(shops)}곳입니다." if c else "")
    return (f"메시지 받았습니다. 지금은 자동 운영 중이라 정해진 일({CAN_DO})만 스스로 합니다. "
            f"말씀하신 내용은 개발자가 확인해 반영합니다.{now}")


def _fallback_report(ctx: dict) -> dict:
    c = ctx.get("회사") if isinstance(ctx.get("회사"), dict) else {}
    net = ctx.get("시설 30일 순이익") if isinstance(ctx.get("시설 30일 순이익"), dict) else {}
    rows = [[s.get("id"), s.get("형식") or s.get("종류"), f"{s['위치'][0]},{s['위치'][1]}",
             net.get(f"{s['위치'][0]},{s['위치'][1]}", "")] for s in ctx.get("시설") or [] if isinstance(s, dict)]
    return {"title": f"현황 — 게임 {c.get('게임 날', '?')}일",
            "summary": (f"현금 ${_num(c.get('현금')):,.0f}, 시설 {len(rows)}곳. 자동 운영({CAN_DO}) 중이다. "
                        "글로 된 분석은 이번에 만들지 못해 숫자만 올린다."),
            "sections": [{"heading": "시설과 30일 순이익", "body": "최근 30일 순이익(달러).",
                          "table": {"columns": ["건물", "형식", "위치", "30일 순이익"], "rows": rows}},
                         {"heading": "최근 결정", "body": "\n".join(f"- {x}" for x in ctx.get("최근 결정") or []) or "없음"}]}


def _write(writer, task: str, ctx: dict, schema: dict, log):
    """하이쿠로 쓰고, 없거나 실패하면 None(규칙 문구로 대신한다)."""
    if writer is None:
        return None, None
    try:
        return writer.write(task, ctx, schema)
    except Exception as e:
        log.write("note", text=f"주인 응대 글을 하이쿠로 못 썼다 — 기본 문구로 대신한다({type(e).__name__})")
        return None, None


def serve_owner(client, writer, log):
    """대기 중인 주인 메시지에 답하고 보고서 요청을 처리한다. 쓴 하이쿠 사용량(Usage)을 돌려준다."""
    from baso.model import Usage
    used = Usage()
    msgs = client.call("get_owner_messages", {"recent": 5}) or {}
    reqs = (client.call("get_owner_requests") or {})
    unread, pending = msgs.get("unread") or [], reqs.get("requests") or []
    if not unread and not pending:
        return used
    ctx = _context(client, log)
    if unread:
        out, u = _write(writer, REPLY_TASK, {**ctx, "주인 메시지": {"안 읽은 것": unread, "지난 대화": msgs.get("history")}},
                        REPLY_SCHEMA, log)
        used = used + (u or Usage())
        body = (out or {}).get("body") or _fallback_reply(ctx)
        client.call("reply_to_owner", {"body": _cut(body, 1000)}, mutating=True)
        log.write("owner", what="reply", messages=len(unread), source="haiku" if out else "rule")
    for req in pending:
        out, u = _write(writer, REPORT_TASK, {**ctx, "요청": req, "작성 방법": reqs.get("howTo")}, REPORT_SCHEMA, log)
        used = used + (u or Usage())
        rep = out or _fallback_report(ctx)
        args = {"request_id": req.get("requestId"), "type": req.get("type") if req.get("type") in REPORT_TYPES else "status",
                "title": _cut(rep["title"] or "보고서", 120), "summary": _cut(rep["summary"] or "-", MAX_SUMMARY),
                "sections": [{k: v for k, v in s.items() if k in ("heading", "body", "table")} for s in rep["sections"][:20]]}
        res = client.call("submit_report", args, mutating=True)
        log.write("owner", what="report", request_id=req.get("requestId"),
                  report_id=(res or {}).get("reportId") if isinstance(res, dict) else None, source="haiku" if out else "rule")
    return used
