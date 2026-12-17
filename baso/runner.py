"""실행기 — 상태를 읽고, 선택지를 만들고, 하이쿠에게 고르게 하고, 허용된 도구만 부르고, 전부 기록한다."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from baso.decide import Decider, decide
from baso.growth import (AP_BUILD, Plan, block_options, cell_options, facility_config, may_expand, payback_months,
                         shop_config)
from baso.invest import (AP_INVEST, AP_PRODUCE, AP_SCOUT, fresh_measures, invest_options, measure_from, scout_options)
from baso.mcp import AuthError, ResultUnknown, ServerUnavailable, ToolError
from baso.model import Action, Decision, Option, Snapshot, Spec, Usage
from baso.owner import run_report, serve_owner
from baso.llm import REVIEW_SYSTEM, STRATEGY_SYSTEM
from baso.playbook import Playbook
from baso.produce import PRODUCTION, blocks_near_gates, land_options, production_config, production_specs
from baso.strategy import (CANNOT, SEED, SEED_MEASURES, STRATEGY_SCHEMA, STRATEGY_TASK, brief, company_view, debt_state,
                           economics_view, facility_view, keep_strategy, labor_view, loan_for, measure_view,
                           medical_view, priority_keys, top_view, wanted_types, with_loan)
from baso.review import LESSON_SCHEMA, REVIEW_TASK, due, facility_rows, history, invest_results, keep_lessons, with_history
from baso.rules import upkeep_options
from baso.snapshot import net_30d_from, snapshot_from

MUTATING_TOOLS = frozenset({"create_company", "survey_block", "buy_land", "build", "configure_building",
                            "survey_facility", "take_loan"})   # survey_facility 은 판을 안 바꾸지만 행동력을 쓴다 — 다시 보내지 않는다
PRICE_IN, PRICE_OUT = 0.10e-6, 0.50e-6   # claude-haiku-5-5, 달러 / 토큰
REAL_SECONDS_PER_GAME_DAY = 120
WAIT_RETRY_SECONDS = 10      # 다음 날 대기가 실패하거나 아직 안 넘어갔을 때 쉬는 시간
WAIT_MAX_ERRORS = 20         # 연속 실패가 이만큼이면 이번 실행을 끝낸다(다음 예약 실행이 다시 시작)


KST = timezone(timedelta(hours=9), "KST")   # 기록의 날짜 · 시각은 한국 시간(사용자 요청, 2026-12-17)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _brief(obj: Any, n: int = 300) -> str:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, default=str)
    return text[:n]


# ---- 기록 -----------------------------------------------------------------------
class DecisionLog:
    """log/auto/<한국 날짜>.jsonl 에 한 줄씩(시각 t 도 한국 시간, +09:00) 덧붙이고 표준출력에도 한 줄. 공개 저장소에 올라가므로 비밀값을 넣지 않는다."""

    def __init__(self, root: Path, clock: Callable[[], datetime] = _utcnow, scope: str | None = None,
                 tag: str | None = None):
        """scope(리허설 · 본대회 · 직접)를 주면 모든 기록에 싣고, 「최근 결정」도 그 창 것만 읽는다 —
        창마다 회사가 달라 다른 회사의 결정을 제 기억으로 읽지 않게(최종 검토 I2).
        tag 를 주면 파일을 <날짜>-<tag>.jsonl 로 따로 쓴다 — 동시에 도는 두 작업이 같은 파일을 커밋하다 충돌하지 않게."""
        self.dir = Path(root) / "log" / "auto"
        self.clock = clock
        self.scope = scope
        self.suffix = f"-{tag}.jsonl" if tag else ".jsonl"
        self._decisions: list[dict] = []
        self._measures: list[dict] = []   # 다른 회사 시설 조사 결과(투자처 비교의 실측)
        self._plans: dict[tuple, dict] = {}   # 산 땅에 지을 것 — 건설이 실패해도 다음 실행이 같은 것을 짓게
        self._facilities: list[dict] = []     # 틱마다 시설별 상태(직원 · 어제 순이익) — 조정 전후를 견준다
        self._lesson: dict | None = None      # 가장 최근 되돌아보기(교훈 목록 전체)
        self._strategy: dict | None = None    # 가장 최근 운영 전략(처음엔 설계자, 그 뒤 하이쿠)
        self._refused: set[tuple[int, int]] = set()   # 서버가 「살 수 없다」고 거절한 칸
        self.session: list[dict] = []     # 이 실행에서 쓴 기록 전부 — 끝날 때 주인 보고를 만든다
        mine = re.compile(r"^\d{4}-\d{2}-\d{2}" + re.escape(self.suffix) + "$")
        files = sorted(p for p in self.dir.glob("*.jsonl") if mine.match(p.name))
        for i, f in enumerate(files):
            old = i < len(files) - 2   # 오래된 날은 지은 계획 · 교훈만 — 시즌 내내 남아야 하는 것
            for line in f.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if scope is not None and rec.get("scope") != scope:
                    continue
                if old and rec.get("kind") not in ("plan", "lesson", "strategy", "measure", "refused"):
                    continue
                self._keep(rec)

    def write(self, kind: str, **fields) -> None:
        now = self.clock().astimezone(KST)
        rec = {"t": now.isoformat(timespec="seconds"), "kind": kind,
               **({"scope": self.scope} if self.scope else {}), **fields}
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.dir / f"{now:%Y-%m-%d}{self.suffix}", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        self.session.append(rec)
        self._keep(rec)
        print(self._line(rec), flush=True)

    def _keep(self, rec: dict) -> None:
        kind = rec.get("kind")
        if kind == "decision":
            self._decisions.append(rec)
        elif kind == "measure":
            self._measures.append(rec)
        elif kind == "plan" and isinstance(rec.get("x"), int) and isinstance(rec.get("y"), int):
            self._plans[(rec["x"], rec["y"])] = rec
        elif kind == "facilities":
            self._facilities = (self._facilities + [rec])[-60:]
        elif kind == "lesson":
            self._lesson = rec
        elif kind == "strategy" and isinstance(rec.get("strategy"), dict):
            self._strategy = rec
        elif kind == "refused" and isinstance(rec.get("x"), int) and isinstance(rec.get("y"), int):
            self._refused.add((rec["x"], rec["y"]))

    def measures(self) -> list[dict]:
        return list(self._measures)

    def refused_land(self) -> set[tuple[int, int]]:
        """서버가 「살 수 없다」고 거절한 칸 — 지도엔 지을 수 있다고 나와도 다시 내지 않는다."""
        return set(self._refused)

    def plan_at(self, x: int, y: int) -> dict | None:
        return self._plans.get((x, y))

    def plans(self) -> list[dict]:
        return list(self._plans.values())

    def decisions(self) -> list[dict]:
        return list(self._decisions)

    def facilities(self) -> list[dict]:
        return list(self._facilities)

    def lessons(self) -> list[dict]:
        return list((self._lesson or {}).get("lessons") or [])

    def lesson_day(self) -> int | None:
        day = (self._lesson or {}).get("day")
        return day if isinstance(day, int) else None

    def strategy(self) -> dict | None:
        return (self._strategy or {}).get("strategy")

    def strategy_meta(self) -> dict:
        r = self._strategy or {}
        return {"쓴 이": r.get("author"), "쓴 날(게임 일)": r.get("day")}

    def strategy_day(self) -> int | None:
        day = (self._strategy or {}).get("day")
        return day if isinstance(day, int) else None

    @staticmethod
    def _line(r: dict) -> str:
        k = r["kind"]
        if k == "decision":
            first = next(iter(r.get("reasons", {}).values()), "")
            return f"[결정] {r['point']}: {', '.join(r['chosen']) or '없음'} ({r['source']}) — {first[:120]}"
        if k == "action":
            tail = "dry-run" if r.get("dry_run") else (f"오류: {r['error']}" if "error" in r else _brief(r.get("result", ""), 120))
            return f"[행동] {r['tool']} {_brief(r['args'], 120)} → {tail}"
        if k == "facilities":
            return f"[facilities] 게임 {r.get('day')}일 · 시설 {len(r.get('rows') or [])}곳의 직원 · 어제 순이익"
        if k == "strategy":
            st = r.get("strategy") or {}
            return (f"[strategy] 게임 {r.get('day')}일 {r.get('author')} — {_brief(st.get('방향', ''), 160)} · 우선 "
                    f"{', '.join(priority_keys(st))} · 빚 목표 {st.get('빚 목표 비율')}")
        rest = {key: v for key, v in r.items() if key not in ("t", "kind")}
        return f"[{k}] {_brief(rest, 300)}"

    def declined_recently(self, fingerprint: str, day: int, within: int) -> bool:
        """같은 질문(지문)에 가장 최근 답이 within 게임 일 안의 「아무것도 안 함」이면 True."""
        for r in reversed(self._decisions):
            if r.get("fingerprint") == fingerprint and isinstance(r.get("day"), int):
                return 0 <= day - r["day"] < within and (r.get("chosen") or []) in ([], ["hold"])
        return False

    def recent(self, n: int = 8) -> list[str]:
        out = []
        for r in self._decisions[-n:]:
            reasons = r.get("reasons") or {}
            why = next(iter(reasons.values()), "")
            out.append(f"{r['t'][:16]} {r['point']}: {', '.join(r.get('chosen') or []) or '없음'} — {why[:100]} ({r.get('source', '')})")
        return out


def _fingerprint(point: str, options: list[Option]) -> str:
    raw = json.dumps([point, [[o.id, o.summary] for o in options]], ensure_ascii=False)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


# ---- 시간 창 ---------------------------------------------------------------------
def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def pick_window(now: datetime, pb: Playbook) -> tuple[str, str, datetime] | None:
    for name, start, end, env in pb.windows:
        s, e = _parse(start), _parse(end)
        if s <= now < e:
            return name, env, e
    return None


# ---- 실행 ------------------------------------------------------------------------
def execute(client, action: Action, *, dry_run: bool, log: DecisionLog) -> Any | None:
    if action.tool not in MUTATING_TOOLS:
        raise ValueError(f"허용 목록 밖의 도구: {action.tool}")
    if dry_run:
        log.write("action", tool=action.tool, args=action.args, dry_run=True)
        return None
    try:
        res = client.call(action.tool, action.args, mutating=True)
    except ToolError as e:
        log.write("action", tool=action.tool, args=action.args, error=f"거절: {e.message}")
        return None
    except ResultUnknown as e:
        log.write("action", tool=action.tool, args=action.args, error=str(e))
        return None
    log.write("action", tool=action.tool, args=action.args, result=_brief(res))
    return res


class _Tick:
    """한 틱 동안의 사용량 · 한 일 수 · 실행 설정."""

    def __init__(self, client, decider, pb: Playbook, log: DecisionLog, horizon_days: int | None, dry_run: bool, memo: dict):
        self.client, self.decider, self.pb, self.log = client, decider, pb, log
        self.horizon_days, self.dry_run, self.memo = horizon_days, dry_run, memo
        self.usage = Usage()
        self.acted = 0
        self.idle: list[tuple[int, int]] = []   # 사 놓고 못 지은 내 땅

    def do(self, action: Action) -> Any | None:
        res = execute(self.client, action, dry_run=self.dry_run, log=self.log)
        if res is not None or self.dry_run:
            self.acted += 1
        return res

    def choose(self, point: str, situation: dict, options: list[Option], pick: str) -> Decision:
        day, fp = situation.get("오늘(게임 일)"), _fingerprint(point, options)
        if self.decider is not None and isinstance(day, int) and self.log.declined_recently(fp, day, self.pb.ask_again_days):
            self.log.write("note", text=f"{point}: 같은 선택지를 {self.pb.ask_again_days}일 안에 이미 거절했다 — 다시 묻지 않는다")
            return Decision(point, ("hold",) if pick == "one" else (), {}, {}, "", "rule: 최근에 거절한 같은 질문", Usage())
        d = decide(self.decider, point, situation, options, pick)
        asked = 1 if self.decider is not None else 0
        failed = 1 if asked and d.source.startswith("rule:") else 0
        self.usage = self.usage + d.usage + Usage(asked=asked, failed=failed)
        data = {k: v for k, v in situation.items() if k != "최근 결정"}
        self.log.write("decision", point=point, day=day, fingerprint=fp, data=data,
                       options=[{"id": o.id, "summary": o.summary} for o in options],
                       chosen=list(d.chosen), reasons=d.reasons, rejected=d.rejected,
                       observation=d.observation, source=d.source,
                       usage={"calls": d.usage.calls, "input_tokens": d.usage.input_tokens,
                              "output_tokens": d.usage.output_tokens})
        return d

    # 3 · 4단계: 설정 안 된 상점 설정, 놀리는 내 땅에 짓기 — 판단 없음(규칙)
    def economy(self) -> dict:
        """get_economy 를 읽고 원본을 memo 에 둔다 — 전략 점검이 대출 한도 · 시설별 인건비를 본다."""
        econ = self.client.call("get_economy")
        self.memo["economy_raw"] = econ
        return econ

    def settle(self, status: dict | None = None) -> tuple[dict, Snapshot]:
        status = status or self.client.call("get_status")
        s = snapshot_from(status, self.economy())
        self._configure_new(s)
        world = self.client.call("get_world", {"withLand": True, "companyIds": [s.company_id]})
        mine = s.company_id
        owned = {(l["x"], l["y"]) for l in world.get("land") or [] if l.get("companyId") == mine}
        built = {(b["x"], b["y"]) for b in world.get("buildings") or [] if b.get("companyId") == mine}
        new: list[tuple[int, int, Spec]] = []
        self.idle = []
        for x, y in sorted(owned - built):
            spec, cost = self._planned(x, y)
            if s.ap_left < AP_BUILD or s.cash - cost < self.pb.cash_reserve:
                self.log.write("note", text=f"({x},{y}) 빈 내 땅 — 행동력 {s.ap_left} · 현금 {s.cash:,.0f} 이라 이번엔 못 짓는다")
                self.idle.append((x, y))
                continue
            res = self.do(Action("build", spec.build_args(x, y), AP_BUILD, cost))
            if res is None:
                self.idle.append((x, y))
            else:
                new.append((x, y, spec))
        if new:
            status = self.client.call("get_status")
            s = snapshot_from(status, self.economy())
            self._configure_new(s)
            for x, y, spec in new:   # 의료는 지은 날 인원 최대 · 채용 임금 — 의사는 채용이 느리다(1차 생산은 _configure_new)
                b = next((b for b in s.buildings if (b.x, b.y) == (x, y)), None)
                if spec.type not in ("shop", *PRODUCTION) and b is not None:
                    self.do(Action("configure_building", facility_config(b, self.pb)))
        return status, s

    def _planned(self, x: int, y: int) -> tuple[Spec, float]:
        """산 땅에 지을 것 — 투자처 결정 때 남긴 계획, 없으면 플레이북의 상점."""
        rec = self.log.plan_at(x, y)
        if rec and rec.get("type") and rec.get("size"):
            return (Spec(rec["type"], rec.get("format") or "", rec["size"], rec.get("recipe") or ""),
                    float(rec.get("cost") or self.pb.shop_cost))
        return Spec("shop", self.pb.shop_kind, self.pb.shop_size), self.pb.shop_cost

    def retail_base(self, s: Snapshot) -> dict[str, float] | None:
        """가격 조정의 상 · 하한에 쓰는 소매 기준가 — 이번 실행에서 한 번 읽는다. 못 읽으면 가격 선택지 없이 간다."""
        if not any(b.item_count for b in s.shops()):
            return None
        if "catalog" not in self.memo:
            try:
                self.memo["catalog"] = self.client.call("get_catalog")
            except (ServerUnavailable, ToolError) as e:
                self.log.write("note", text=f"카탈로그를 못 읽어 이번엔 값 조정을 건너뛴다 — {e}")
                return None
        return {i["key"]: i["retailBase"] for i in self.memo["catalog"].get("items") or [] if i.get("retailBase")}

    def _configure_new(self, s: Snapshot) -> None:
        for b in s.shops():
            if b.item_count == 0:
                if "catalog" not in self.memo:
                    self.memo["catalog"] = self.client.call("get_catalog")
                self.do(Action("configure_building", shop_config(b.id, self.memo["catalog"], b.crew_max, self.pb)))
        for b in s.buildings:   # 1차 생산 시설이 지을 때 정한 생산품 · 자동 판매가 아니면 맞춘다(건설 다음 설정이 실패했어도).
            plan = self.log.plan_at(b.x, b.y) or {}   # 게임이 기본 생산품을 넣어 둘 수 있어(의원은 internal) 자동 판매까지 본다
            if b.type in PRODUCTION and plan.get("recipe") and (b.recipe != plan["recipe"] or b.auto_sell is not True):
                self.do(Action("configure_building", production_config(b.id, plan["recipe"], b.crew_max, self.pb)))

    def situation(self, status: dict, s: Snapshot, net: dict, horizon: int) -> dict:
        base = {
            "오늘(게임 일)": s.day_index, "현금": round(s.cash), "행동력": s.ap_left, "남은 일수": horizon,
            "건물": [{"id": b.id, "종류": b.type + (f"/{b.format}" if b.format else ""), "위치": [b.x, b.y],
                     "규모": b.size, "인원": f"{b.crew_actual}/{b.crew_target}(최대 {b.crew_max})",
                     "가동 초기 남은 일수": b.ramp_days_left}
                    for b in s.buildings],
            "시설 30일 순이익": {f"{x},{y}": v for (x, y), v in net.items()},
        }
        strategy = brief(self.log.strategy())
        if strategy:   # 운영 전략 — 처음엔 설계자, 그 뒤 전략 점검에서 하이쿠가 다시 쓴다
            base["지금 전략"] = {**self.log.strategy_meta(), **strategy}
        lessons = self.log.lessons()
        if lessons:   # 되돌아보기에서 하이쿠가 직접 쓴 교훈 — 다음 결정마다 함께 간다
            base["내가 남긴 교훈"] = [f"{x['교훈']} (근거: {x['근거']})" if x.get("근거") else x["교훈"] for x in lessons]
        if self.pb.invest_specs or self.pb.production_types:
            return {**base,
                    "가동 초기라 실적에서 뺀 시설": {
                        f"{b.type}{'/' + b.format if b.format else ''} ({b.x},{b.y})":
                            f"가동 초기 {b.ramp_days_left}일 남음 — 30일 순이익 {net.get((b.x, b.y), 0):,.0f} 는 며칠치라 아직 실적이 아니다"
                        for b in s.buildings if b.ramp_days_left > 0},
                    "운영 수치": {"예비 현금": self.pb.cash_reserve, "땅 상한": self.pb.max_land_price,
                               "1차 생산 땅 상한": self.pb.max_rural_land_price,
                               "한 번 투자 상한": f"예비금 뺀 현금의 {self.pb.invest_max_cash_share:.0%}",
                               "같은 품목 1차 생산 상한": self.pb.max_same_recipe,
                               "빚 상한(땅 · 건물 평가 대비)": self.pb.max_debt_ratio},
                    "최근 결정": self.log.recent()}
        return {
            **base,
            # 가동 초기(효율 · 비용 보정 중)인 가게의 30일 숫자는 며칠치뿐이라 실측으로 치지 않는다
            "지으려는 형식의 내 가게 30일 순이익": {f"{b.format} ({b.x},{b.y})": net[(b.x, b.y)] for b in s.shops()
                                         if b.format in (self.pb.shop_kind, "") and (b.x, b.y) in net
                                         and b.ramp_days_left == 0},
            "가동 초기라 실적에서 뺀 가게": {
                f"{b.format} ({b.x},{b.y})": f"가동 초기 {b.ramp_days_left}일 남음 — 30일 순이익 "
                                             f"{net.get((b.x, b.y), 0):,.0f} 는 며칠치라 아직 실적이 아니다"
                for b in s.shops() if b.format in (self.pb.shop_kind, "") and b.ramp_days_left > 0},
            "운영 수치": {"예비 현금": self.pb.cash_reserve, "가게 형식": f"{self.pb.shop_kind} {self.pb.shop_size}",
                       "가게 건설비": self.pb.shop_cost, "가게 월 순이익 추정": self.pb.est_shop_net_per_month,
                       "회수 개월": round(payback_months(self.pb), 1)},
            "최근 결정": self.log.recent(),
        }


def _guard(t: _Tick, where: str, fn, *args) -> None:
    """한 기능을 돌리고 뜻밖의 오류는 기록만 하고 넘어간다. 토큰 무효(AuthError)는 실행을 멈춰야 하니 그대로 올린다."""
    try:
        fn(*args)
    except AuthError:
        raise
    except Exception as e:
        t.log.write("error", where=where, error=f"{type(e).__name__}: {e}"[:300])


def _upkeep(t: _Tick, status: dict, s: Snapshot, net: dict, horizon: int) -> None:
    upkeep = with_history(upkeep_options(s, t.pb, t.retail_base(s)), t.log.facilities(), t.log.decisions(),
                          t.pb.history_days, t.pb.history_span_days)
    if upkeep:
        d = t.choose("유지", t.situation(status, s, net, horizon), upkeep, "any")
        for o in upkeep:
            if o.id in d.chosen:
                t.do(o.action)


def tick(client, decider: Decider | None, pb: Playbook, log: DecisionLog, *, horizon_days: int | None,
         dry_run: bool = False, memo: dict | None = None) -> Usage:
    t = _Tick(client, decider, pb, log, horizon_days, dry_run, memo if memo is not None else {})
    t.memo.setdefault("skip", set())
    try:
        status = client.call("get_status")
    except ServerUnavailable as e:
        log.write("error", where="get_status", error=str(e))
        return t.usage
    # 2. 회사가 없으면 세운다(규칙)
    if not status.get("company"):
        if t.do(Action("create_company", {})) is None:
            log.write("tick", day=status["gameDate"]["dayIndex"], cash=0, ap=0, acted=t.acted, llm_calls=0)
            return t.usage
        status = None   # 새 회사 — 다시 읽는다
    status, s = t.settle(status)
    horizon = horizon_days if horizon_days is not None else int(status["season"].get("fullDaysLeft") or 0)
    try:
        finance = client.call("get_facility_finance", {"period": "30d"})
        net, finance_ok = net_30d_from(finance), True
    except (ServerUnavailable, ToolError) as e:   # 시설이 없는 새 회사에서 오류일 수 있다 — 틱을 멈추지 않는다
        log.write("note", text=f"재무를 못 읽었다 — {e}")
        finance, net, finance_ok = None, {}, False
    if s.buildings:   # 그날 아침 시설별 상태 — 다음 결정 · 되돌아보기가 조정 전후를 견준다
        log.write("facilities", day=s.day_index, rows=facility_rows(s, finance))
    if log.strategy() is None:   # 처음 전략 — 설계자(Claude Code)가 게임 252일 자료로 쓴 씨앗. 그 뒤는 하이쿠가 고친다
        log.write("strategy", day=s.day_index, author="설계자(Claude Code)", strategy=SEED)
        for m in SEED_MEASURES:
            log.write("measure", day=m["asOfDay"], **m, note="설계자가 처음 전략을 세우며 survey_facility 로 조사")
    # 기능마다 따로 지킨다 — 사람 없이 도니, 한 기능의 뜻밖의 오류가 그날의 다른 일(유지 · 확장)을 막지 않게
    _guard(t, "되돌아보기", _review, t, s, finance)
    _guard(t, "전략 점검", _strategy_review, t, s, finance, net, horizon)
    # 5. 유지 — 하이쿠가 여럿 고른다. 선택지마다 그 시설의 최근 조정과 실적을 붙인다
    _guard(t, "유지", _upkeep, t, status, s, net, horizon)
    # 6. 확장 — 투자처 후보가 있으면 시장 조사 → 투자처(업종 · 규모) → 블록 → 칸, 없으면 플레이북의 상점 한 가지
    if not finance_ok and s.buildings:
        log.write("check", what="확장 허가", ok=False,
                  why="재무를 못 읽어 기존 시설 순이익을 모른다 — 이번엔 확장 판단을 미룬다")
    elif pb.invest_specs or pb.production_types:
        _guard(t, "확장", _grow, t, status, s, net, horizon)
    else:
        ok, why = may_expand(s, net, pb, horizon, idle_lots=len(t.idle))
        log.write("check", what="확장 허가", ok=ok, why=why)
        if ok:
            _expand(t, status, s, net, horizon)
    final = client.call("get_status") if t.acted and not dry_run else status
    company = final.get("company") or {}
    log.write("tick", day=final["gameDate"]["dayIndex"], cash=company.get("cash"), cash_start=s.cash,
              ap=(final.get("actionPoints") or {}).get("left"), acted=t.acted, llm_calls=t.usage.calls,
              input_tokens=t.usage.input_tokens, output_tokens=t.usage.output_tokens)
    return t.usage


def _review(t: _Tick, s: Snapshot, finance: dict | None) -> None:
    """되돌아보기 — review_every_days 마다 하이쿠가 투자 예상 · 실적과 조정 이력을 보고 교훈을 다시 쓴다(행동력 안 듦).
    실패하면 지난 교훈을 그대로 쓴다."""
    writer = t.decider if hasattr(t.decider, "write") else None
    if writer is None or not due(t.log.lesson_day(), s.day_index, t.pb.review_every_days):
        return
    facs, decs = t.log.facilities(), t.log.decisions()
    ctx = {"오늘(게임 일)": s.day_index, "지난 교훈": t.log.lessons(),
           "투자 예상과 실적": invest_results(t.log.plans(), s, finance, decs),
           "시설별 최근 조정과 실적": {f"{b.type}({b.x},{b.y}) id {b.id}": h for b in s.buildings
                                if (h := history(facs, decs, b.id, t.pb.history_days, t.pb.history_span_days))},
           "읽는 법": "날마다의 직원 목표 · 어제 순이익은 그날 아침 값이고, 그날 한 조정은 그 뒤에 했다 — 효과는 다음 날부터 보인다",
           "최근 결정": t.log.recent(15)}
    try:
        out, used = writer.write(REVIEW_TASK, ctx, LESSON_SCHEMA, system=REVIEW_SYSTEM)
    except Exception as e:
        t.log.write("note", text=f"되돌아보기를 못 했다 — 지난 교훈을 그대로 쓴다({type(e).__name__})")
        return
    t.usage = t.usage + (used or Usage())
    t.log.write("lesson", day=s.day_index, observation=str((out or {}).get("observation") or "")[:500],
                lessons=keep_lessons(out, t.pb.max_lessons))


def _strategy_review(t: _Tick, s: Snapshot, finance: dict | None, net: dict, horizon: int) -> None:
    """전략 점검 — strategy_every_days 마다 하이쿠가 설계자가 본 것과 같은 자료(회사 가치 추이 · 상위 회사 구성 · 조사 실측 ·
    1차 생산 시세 계산 · 의료 · 노동 시장 · 투자 예상 대비 실적)를 보고 운영 전략을 다시 쓴다(행동력 안 듦).
    실패하면 지난 전략을 그대로 쓴다."""
    writer = t.decider if hasattr(t.decider, "write") else None
    if writer is None or not due(t.log.strategy_day(), s.day_index, t.pb.strategy_every_days):
        return
    report = _read(t, "report", "get_company_report")
    ranking, world = _top(t, s)
    measures = fresh_measures(t.log.measures(), s.day_index, t.pb)
    _, econ = _production(t, s, measures)
    ctx = {"오늘(게임 일)": s.day_index, "남은 일수": horizon,
           "회사": company_view(report, debt_state(report, t.memo.get("economy_raw"))),
           "우리 시설": facility_view(s.buildings, net, t.memo.get("economy_raw")),
           "가치 상위 회사": top_view(ranking, world, s.company_id),
           "조사한 남의 시설 실적(최근 30일)": measure_view(measures),
           "1차 생산 시세 계산(추정 수익률 상위)": economics_view(econ),
           "의료 시장(하루)": medical_view(_read(t, "medical", "get_medical_market")),
           "노동 시장": labor_view(_read(t, "labor", "get_labor_market")),
           "코드가 짓고 돌릴 수 있는 후보": [Spec(*x).key for x in t.pb.invest_specs] + sorted(econ),
           "코드가 아직 못 하는 것": CANNOT,
           "빚 상한(땅 · 건물 평가 대비)": t.pb.max_debt_ratio,
           "지난 전략": {**t.log.strategy_meta(), **(t.log.strategy() or {})},
           "내가 남긴 교훈": t.log.lessons(),
           "투자 예상과 실적": invest_results(t.log.plans(), s, finance, t.log.decisions()),
           "최근 결정": t.log.recent(10)}
    try:
        out, used = writer.write(STRATEGY_TASK, ctx, STRATEGY_SCHEMA, system=STRATEGY_SYSTEM)
    except Exception as e:
        t.log.write("note", text=f"전략 점검을 못 했다 — 지난 전략을 그대로 쓴다({type(e).__name__})")
        return
    t.usage = t.usage + (used or Usage())
    t.log.write("strategy", day=s.day_index, author="하이쿠(전략 점검)", strategy=keep_strategy(out or {}, t.pb))


def _read(t: _Tick, key: str, tool: str, args: dict | None = None):
    """이번 실행에서 한 번 읽는 공개 자료(행동력 안 듦). 못 읽으면 None 을 기억해 다시 부르지 않는다."""
    if key not in t.memo:
        try:
            t.memo[key] = t.client.call(tool, args or {})
        except (ServerUnavailable, ToolError) as e:
            t.log.write("note", text=f"{tool} 을 못 읽었다 — {e}")
            t.memo[key] = None
    return t.memo[key]


def _top(t: _Tick, s: Snapshot) -> tuple[dict | None, dict | None]:
    """가치 상위 회사(나 빼고)와 그 회사들의 땅 · 건물."""
    ranking = _read(t, "ranking", "get_ranking", {"top": t.pb.scout_top + 1, "events": 0})
    if not ranking:
        return None, None
    ids = [c["id"] for c in ranking.get("ranking") or [] if c.get("id") != s.company_id][:t.pb.scout_top]
    return ranking, _read(t, "top_world", "get_world", {"withLand": True, "companyIds": ids})


def _scout(t: _Tick, status: dict, s: Snapshot, net: dict, horizon: int, measures: list[dict]) -> int:
    """상위 회사가 가진 종류 · 규모 가운데 실측이 없는 것이 있으면 조사할지 하이쿠에게 묻는다. 쓴 행동력을 돌려준다.
    우리가 지을 수 있는 종류에 한하지 않는다 — 무엇으로 돈을 버는지 알아야 전략을 고친다."""
    if t.memo.get("scout_empty"):
        return 0
    ranking, world = _top(t, s)
    known = sorted({b.get("type") for b in (world or {}).get("buildings") or [] if b.get("type")})
    prefer = wanted_types(t.log.strategy(), known)
    opts = scout_options(ranking, world, s.company_id, prefer, measures, s.day_index, t.pb) if ranking and world else []
    if not opts:
        t.memo["scout_empty"] = True
        t.log.write("note", text="조사할 상위 회사 시설이 없다(상위 회사의 종류 · 규모를 모두 실측했다)")
        return 0
    situation = {**t.situation(status, s, net, horizon),
                 "실측이 없는 종류 · 규모": sorted({f"{o.data['종류']} {o.data['규모']}" for o in opts}),
                 "전략이 먼저 보려는 종류": prefer,
                 "하루 조사 상한": t.pb.scout_max}
    d = t.choose("시장 조사", situation, opts, "any")
    spent = 0
    for o in opts:
        if o.id not in d.chosen or spent >= t.pb.scout_max * AP_SCOUT or s.ap_left - spent < AP_SCOUT:
            continue
        res = t.do(o.action)
        m = measure_from(res, s.day_index)
        if m:
            t.log.write("measure", **m)
        if res is not None:
            spent += AP_SCOUT
    return spent


def _invest_context(t: _Tick, s: Snapshot, net: dict, excluded: dict) -> dict:
    labor = (_read(t, "labor", "get_labor_market") or {}).get("jobs") or {}
    ranking, world = _top(t, s)
    counts = {c.get("id"): c.get("buildings") for c in (world or {}).get("companies") or []}
    top = [{"순위": c.get("rank"), "회사": c.get("name"), "가치": c.get("value"), "빚": c.get("loans"),
            "시설 수": counts.get(c.get("id"))}
           for c in ((ranking or {}).get("ranking") or [])[:6] if c.get("id") != s.company_id]
    mine: dict[str, dict] = {}
    for b in s.buildings:
        k = b.type + (f"/{b.format}" if b.format else "") + f" {b.size}"
        row = mine.setdefault(k, {"수": 0, "30일 순이익 합(가동 초기 포함)": 0})
        row["수"] += 1
        row["30일 순이익 합(가동 초기 포함)"] += round(net.get((b.x, b.y), 0))
    return {
        "계산": "월 수익률 = 실측 월 순이익 ÷ 건설비. 실측은 우리 시설(가동 초기 제외)의 최근 30일 순이익과 다른 회사 "
                "시설을 조사(survey_facility)한 최근 30일 순이익이다. 땅값은 따로 들지만 산 값 그대로 가치에 남는다",
        "후보에서 뺀 것(코드의 안전 한도)": excluded,
        "코드가 아직 짓고 돌릴 수 없는 종류": CANNOT,
        "의료 인력 시장": {name: {"시장 월급": (labor.get(job) or {}).get("wage"),
                              "채우지 못한 자리": (labor.get(job) or {}).get("unfilled"),
                              "실업률(%)": (labor.get(job) or {}).get("unemployment")}
                       for job, name in (("doctor", "의사"), ("specialist", "전문의"), ("nurse", "간호사")) if job in labor},
        "가치 상위 회사의 시설": top,
        "우리 시설 구성": mine,
    }


def _production(t: _Tick, s: Snapshot, measures: list[dict]) -> tuple[list[Spec], dict[str, dict]]:
    """1차 생산 후보와 시세 계산 — 규칙 · 카탈로그 · 시세 · 노동 시장을 이번 실행에서 한 번씩 읽는다(행동력 없음)."""
    if not t.pb.production_types:
        return [], {}
    rules, labor = _read(t, "rules", "get_rules"), _read(t, "labor", "get_labor_market")
    market = _read(t, "market", "get_market", {"days": 30})
    if "catalog" not in t.memo:
        _read(t, "catalog", "get_catalog")
    catalog = t.memo.get("catalog")
    if not (rules and labor and market and catalog):
        return [], {}
    keep = priority_keys(t.log.strategy()) + [f"{m.get('type')}:{m.get('size')}:{m.get('recipe')}" for m in measures
                                              if m.get("recipe")]
    keep += [f"{b.type}:{b.size}:{b.recipe}" for b in s.buildings if b.type in PRODUCTION and b.recipe]
    return production_specs(rules, catalog, market, labor, t.pb, keep)


def _grow(t: _Tick, status: dict, s: Snapshot, net: dict, horizon: int) -> None:
    if t.idle:
        t.log.write("check", what="확장 허가", ok=False, why=f"사 놓고 못 지은 내 땅 {len(t.idle)}칸 — 먼저 짓는다")
        return
    measures = fresh_measures(t.log.measures(), s.day_index, t.pb)
    prod, econ = _production(t, s, measures)
    specs = [Spec(*x) for x in t.pb.invest_specs] + prod
    least = min((AP_PRODUCE if sp.type in PRODUCTION else AP_INVEST) for sp in specs) if specs else AP_INVEST
    ap = s.ap_left
    if ap >= AP_SCOUT:
        ap -= _scout(t, status, s, net, horizon, measures)
        measures = fresh_measures(t.log.measures(), s.day_index, t.pb)
    if ap < least:
        t.log.write("check", what="확장 허가", ok=False,
                    why=f"행동력 {ap} < {least}(땅 매입 · 건설을 같은 날 끝내야 빈 땅 재산세가 안 붙는다)")
        return
    rules = _read(t, "rules", "get_rules")
    if not rules:
        t.log.write("check", what="확장 허가", ok=False, why="규칙(get_rules)을 못 읽어 건설비를 모른다")
        return
    medical = _read(t, "medical", "get_medical_market")
    options, excluded = invest_options(specs, rules, s, net, measures, t.pb, horizon, medical, econ, ap, t.memo.get("catalog"))
    options = options[:-1] + _loan_options(t, s, net, horizon, specs, rules, measures, medical, econ, ap, options) + options[-1:]
    if len(options) == 1:   # 관망만
        t.log.write("check", what="확장 허가", ok=False, why=f"투자할 수 있는 후보가 없다 — {excluded}")
        return
    t.log.write("check", what="확장 허가", ok=True,
                why=f"투자처 후보 {len(options) - 1}개 — 현금 {s.cash:,.0f}, 행동력 {ap}")
    situation = {**t.situation(status, s, net, horizon), "투자 비교": _invest_context(t, s, net, excluded)}
    d = t.choose("투자처", situation, options, "one")
    if d.source.startswith("rule:"):
        t.log.write("note", text=f"투자처는 하이쿠 판단 없이 정하지 않는다 — {d.source}")
        return
    pick = next(o for o in options if o.id == d.chosen[0])
    if pick.action is None:
        return
    loan = pick.data.get("대출")
    if loan:   # 「대출 뒤 짓기」 — 빌리고 곧바로 그 후보를 짓는다. 한 실행에 한 번만
        if t.do(Action("take_loan", {"kind": "secured", "amount": loan["금액"]}, 0, 0)) is None:
            return
        t.memo["borrowed"] = True
        t.memo.pop("report", None)
        if not t.dry_run:
            status, s = t.settle()
    a = pick.action.args
    spec = Spec(a["type"], a.get("kind", ""), a["size"], a.get("recipe", ""))
    plan = Plan(spec, pick.data.get("종류", spec.key), pick.action.cost, pick.data.get("월 순이익 추정"),
                t.pb.min_shop_distance if spec.type == "shop" else t.pb.min_clinic_distance, pick.data.get("입지", ""))
    if spec.type in PRODUCTION:
        _produce(t, status, s, net, horizon, plan)
    else:
        _expand(t, status, s, net, horizon, plan)


def _loan_options(t: _Tick, s: Snapshot, net: dict, horizon: int, specs: list[Spec], rules: dict,
                  measures: list[dict], medical, econ: dict, ap: int, options: list[Option]) -> list[Option]:
    """돈이 모자라 못 짓는 실측 좋은 후보를 「담보 대출 뒤 짓기」로 — 전략의 빚 목표가 있고 이번 실행에 아직 안 빌렸을 때만.
    금액은 모자란 만큼만, 한도 안에서(strategy.loan_for). 투자처 결정에서 하이쿠가 고르면 빌리고 바로 그 후보를 짓는다."""
    target = float((t.log.strategy() or {}).get("빚 목표 비율") or 0)
    if target <= 0 or t.memo.get("borrowed"):
        return []
    have = {o.id for o in options}
    richer = replace(s, cash=s.cash + t.pb.loan_step)
    more, _ = invest_options(specs, rules, richer, net, measures, t.pb, horizon, medical, econ, ap, t.memo.get("catalog"))
    blocked = [o for o in more if o.action is not None and o.id not in have and o.data.get("근거 종류") == "실측"]
    if not blocked:   # 못 짓는 실측 후보가 없으면 빚 이야기를 꺼내지 않는다(회사 보고도 안 읽는다)
        return []
    debt = debt_state(_read(t, "report", "get_company_report"), t.memo.get("economy_raw"))
    if not debt:
        return []
    out = []
    for o in blocked:
        amount = loan_for(debt, target, o, s.cash, t.pb)
        if amount:
            out.append(with_loan(o, amount, debt))
    return out


def _produce(t: _Tick, status: dict, s: Snapshot, net: dict, horizon: int, plan: Plan) -> None:
    """1차 생산 — 관문 근처 블록을 지도(get_block, 행동력 없음)에서 보고 땅을 골라 사면, 같은 날 짓고 생산품을 정한다."""
    if "overview" not in t.memo:
        t.memo["overview"] = t.client.call("get_map_overview")
    overview = t.memo["overview"]
    blocks = {}
    for b in blocks_near_gates(overview, t.pb.land_blocks_n):
        got = _read(t, f"block:{b}", "get_block", {"block": b})
        if got:
            blocks[b] = got
    cells = land_options(blocks, overview, plan.spec, plan.name, plan.cost, plan.est_month, t.pb)
    refused = {f"buy:{x},{y}" for x, y in t.log.refused_land()}
    cells = [o for o in cells if o.id not in t.memo["skip"] and o.id not in refused]
    if not any(o.action for o in cells):
        t.log.write("note", text=f"{plan.name}을 지을 땅 후보가 관문 근처 {len(blocks)}블록에 없다(값 · 태그)")
        return
    situation = {**t.situation(status, s, net, horizon),
                 "지을 것": {"종류": plan.name, "건설비": plan.cost, "월 순이익 추정": plan.est_month, "입지": plan.hint}}
    d = t.choose("매입 칸", situation, cells, "one")
    cell = next(o for o in cells if o.id == d.chosen[0])
    if cell.action is None:
        return
    x, y = cell.action.args["x"], cell.action.args["y"]
    # 계획은 사기 전에 — 매입 결과를 모르는데 실제로 팔렸으면 다음 정산이 계획 없는 땅에 기본 상점을 지을 수 있다(검토)
    t.log.write("plan", x=x, y=y, spec=plan.spec.key, type=plan.spec.type, format=plan.spec.kind, size=plan.spec.size,
                recipe=plan.spec.recipe, cost=plan.cost, day=s.day_index, est_month=plan.est_month)
    t.memo["skip"].add(cell.id)   # 샀든 거절됐든 이번 실행에선 다시 내지 않는다(블록 지도는 실행 내내 캐시)
    if t.do(cell.action) is None:
        last = t.log.session[-1] if t.log.session else {}
        err = str(last.get("error") or "")
        if not t.dry_run and last.get("kind") == "action" and "살 수 없" in err:   # 바다 · 도로 등 — 돈 · 값 거절은 아니다
            t.log.write("refused", x=x, y=y, reason=err[:200])
        return
    t.settle()


def _expand(t: _Tick, status: dict, s: Snapshot, net: dict, horizon: int, plan: Plan | None = None) -> None:
    if "overview" not in t.memo:
        t.memo["overview"] = t.client.call("get_map_overview")
    same = [b for b in s.buildings if b.type == (plan.spec.type if plan else "shop")]
    shops_xy = [(b.x, b.y) for b in same]
    blocks = block_options(t.memo["overview"], shops_xy, t.pb, skip=t.memo["skip"], plan=plan)
    if len(blocks) == 1:  # HOLD 만
        t.log.write("note", text="조사할 블록 후보가 없다(모두 내 같은 종류 시설 근처이거나 이미 봤다)")
        return
    base = t.situation(status, s, net, horizon)
    if plan:
        base["지을 것"] = {"종류": plan.name, "건설비": plan.cost, "월 순이익 실측": plan.est_month,
                         **({"입지": plan.hint} if plan.hint else {})}
    d = t.choose("확장 블록", base, blocks, "one")
    pick = next(o for o in blocks if o.id == d.chosen[0])
    if pick.action is None:
        return
    survey = t.do(pick.action)
    if not isinstance(survey, dict):
        return
    block = pick.action.args["block"]
    cells = cell_options(survey, shops_xy, t.pb, plan=plan)
    if len(cells) == 1:  # HOLD 만 — 물을 것이 없다
        t.log.write("note", text=f"{block} 블록에 살 만한 칸이 없다(값 · 거리) — 다음엔 건너뛴다")
        t.memo["skip"].add(block)
        return
    situation = {**base, "조사한 블록": block,
                 "블록 주민": (survey.get("demographics") or {}).get("residents"),
                 "잘 팔리는 품목군": survey.get("topGroups")}
    d = t.choose("매입 칸", situation, cells, "one")
    cell = next(o for o in cells if o.id == d.chosen[0])
    if cell.action is None:
        t.memo["skip"].add(block)
        return
    if t.do(cell.action) is None:
        return
    if plan:
        x, y = cell.action.args["x"], cell.action.args["y"]
        t.log.write("plan", x=x, y=y, spec=plan.spec.key, type=plan.spec.type, format=plan.spec.kind,
                    size=plan.spec.size, cost=plan.cost, day=s.day_index, est_month=plan.est_month)
    t.settle()   # 산 땅에 바로 짓고 설정한다 — 놀리면 재산세만 낸다


# ---- 반복 ------------------------------------------------------------------------
def run(client, decider: Decider | None, pb: Playbook, log: DecisionLog, *, until: float, dry_run: bool = False,
        once: bool = False, clock: Callable[[], float] = time.monotonic,
        horizon_fn: Callable[[], int | None] = lambda: None, sleep: Callable[[float], None] = time.sleep) -> int:
    total, ticks, code = Usage(), 0, 0
    memo: dict = {}
    writer = decider if hasattr(decider, "write") else None
    try:
        while True:
            if not dry_run:   # 가이드: 주인 응대가 먼저다(메시지 · 보고서 요청). 실패해도 운영은 계속
                try:
                    total = total + serve_owner(client, writer, log)
                except AuthError:
                    pass       # 아래 틱이 인증 실패를 기록하고 멈춘다
                except Exception as e:
                    log.write("error", where="owner", error=f"{type(e).__name__}: {str(e)[:300]}")
            try:
                total = total + tick(client, decider, pb, log, horizon_days=horizon_fn(), dry_run=dry_run, memo=memo)
                ticks += 1
            except AuthError as e:
                log.write("error", where="tick", error=str(e))
                code = 2
                break
            except Exception as e:  # 한 날의 실패로 멈추지 않는다 — 다음 날 다시 읽는다
                log.write("error", where="tick", error=f"{type(e).__name__}: {str(e)[:300]}")
                ticks += 1
            if once or clock() >= until:
                break
            try:
                if not _wait_next_day(client, until, clock, log, sleep):
                    break
            except AuthError as e:
                log.write("error", where="wait_for_next_day", error=str(e))
                code = 2
                break
            except _WaitGaveUp as e:
                log.write("error", where="wait_for_next_day", error=str(e))
                code = 1
                break
    finally:
        if total.failed:  # 조용히 규칙으로만 돌지 않게 — 작업 화면에 경고, 전부 실패면 실패 코드(메일)
            print(f"::warning::하이쿠 결정 {total.asked}번 중 {total.failed}번 실패 — 그만큼 규칙 기본값으로 운영", flush=True)
            if total.failed == total.asked and code == 0:
                code = 1
        if not dry_run and code != 2:
            _report_to_owner(client, log)
        cost = total.input_tokens * PRICE_IN + total.output_tokens * PRICE_OUT
        log.write("end", ticks=ticks, llm_calls=total.calls, llm_asked=total.asked, llm_failed=total.failed,
                  input_tokens=total.input_tokens, output_tokens=total.output_tokens, cost_usd=cost, exit_code=code)
        _step_summary(ticks, total, cost, code)
    return code


def _report_to_owner(client, log: DecisionLog) -> None:
    """가이드: 무엇을 왜 했는지 주인에게 보고한다. 실제로 한 행동이 있을 때만, 실패해도 운영 결과는 그대로."""
    rep = run_report(log.session, strategy=log.strategy())
    if rep is None:
        return
    try:
        res = client.call("submit_report", rep, mutating=True)
        log.write("report", title=rep["title"], id=(res or {}).get("reportId") if isinstance(res, dict) else None)
    except Exception as e:
        log.write("error", where="submit_report", error=f"{type(e).__name__}: {str(e)[:300]}")


class _WaitGaveUp(Exception):
    pass


def _wait_next_day(client, until: float, clock: Callable[[], float], log: DecisionLog,
                   sleep: Callable[[float], None] = time.sleep) -> bool:
    """다음 날로 넘어가면 True, 시간이 다 되면 False. 실패하거나 아직이면 쉬었다가 다시 —
    쉬지 않으면 즉시 실패하는 도구를 초당 수천 번 두드리며 기록을 쏟는다(최종 검토 C1)."""
    errors, last = 0, None
    while True:
        try:
            r = client.call("wait_for_next_day")
            if isinstance(r, dict) and r.get("advanced"):
                return True
            errors = 0
        except AuthError:
            raise
        except Exception as e:
            errors += 1
            text = f"{type(e).__name__}: {str(e)[:200]}"
            if text != last:   # 같은 오류는 한 번만 적는다
                log.write("error", where="wait_for_next_day", error=text)
                last = text
            if errors >= WAIT_MAX_ERRORS:
                raise _WaitGaveUp(f"다음 날 대기가 연속 {errors}번 실패 — 이번 실행을 끝낸다(다음 예약 실행이 다시 시작)")
        left = until - clock()
        if left <= 0:
            return False
        sleep(min(WAIT_RETRY_SECONDS, left))


def _step_summary(ticks: int, total: Usage, cost: float, code: int) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        f.write("| 틱 | 하이쿠 호출 | 입력 토큰 | 출력 토큰 | 추정 비용 | 종료 코드 |\n|---|---|---|---|---|---|\n"
                f"| {ticks} | {total.calls} | {total.input_tokens:,} | {total.output_tokens:,} | ${cost:.4f} | {code} |\n")
