"""자동 운영 실행: python run.py [--minutes 15] [--once] [--dry-run] [--direct]

- 기본: 지금 시각이 플레이북의 시간 창(리허설 · 본대회) 안이면 그 창의 평가용 토큰(환경변수)으로 돈다. 창 밖이면 아무것도 안 하고 끝.
- --real: 같은 시간 창 안에서 연결 토큰(BASO_MCP_TOKEN)의 실제 회사(본 랭킹)를 운영한다. 기록은 <날짜>-real.jsonl.
- --direct: 연결 토큰(BASO_MCP_TOKEN, 사용자 회사)으로 창과 무관하게 — 시험용. --dry-run 과 같이 쓴다.
- --dry-run: 게임을 바꾸는 도구는 부르지 않고 기록만(하이쿠 판단은 한다).
- 하이쿠 키: CLAUDE_API_KEY(환경변수 → .env). 없으면 규칙 기본값으로 고른다.
"""
import argparse
import os
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from baso.llm import MODEL, make_decider
from baso.mcp import McpClient, load_token
from baso.playbook import DEFAULT
from baso.runner import KST, REAL_SECONDS_PER_GAME_DAY, DecisionLog, pick_window, run


def resolve(a: argparse.Namespace, now: datetime, pb) -> dict | None:
    """어느 토큰(환경변수)으로, 어떤 기록 이름(scope · 파일 tag)으로, 언제까지 도는가. None 이면 운영 시간 아님."""
    if a.direct:
        return {"env": "BASO_MCP_TOKEN", "scope": "직접", "tag": None, "label": "직접(연결 토큰)", "end": None}
    if a.real:   # 실제 회사는 시즌 끝까지(창이 바뀌어도 같은 회사라 기억 · scope 도 하나). 남은 기간은 게임의 시즌 남은 일수
        end = datetime.fromisoformat(pb.real_until.replace("Z", "+00:00"))
        if now >= end:
            return None
        return {"env": "BASO_MCP_TOKEN", "scope": "실회사", "tag": "real", "horizon": "season", "end": end,
                "label": f"실회사(~{end.astimezone(KST):%m-%d %H:%M} KST 시즌 끝)"}
    w = pick_window(now, pb)
    if w is None:
        return None
    name, env, end = w
    label = f"{name}(~{end.astimezone(KST):%m-%d %H:%M} KST)"
    return {"env": env, "scope": name, "tag": None, "label": label, "end": end}


CHAIN_MIN_LEFT = timedelta(minutes=3)   # 창이 이보다 적게 남았으면 다음 실행을 걸지 않는다


def should_continue(plan: dict | None, code: int, now: datetime, dry_run: bool) -> bool:
    """워크플로가 다음 실행을 스스로 이어 걸어도 되나 — GitHub 예약(cron)은 한 번도 안 돌았다(2026-12-17).
    사람 없이 도니 실패(서버 · 하이쿠 장애, 뜻밖의 오류)도 쉬었다 잇는다(backoff_seconds). 토큰 무효(2)는 다시 걸어도 소용없어 멈춘다."""
    if not plan or plan.get("end") is None or dry_run or code == 2:
        return False
    return plan["end"] - now > CHAIN_MIN_LEFT


def backoff_seconds(code: int) -> int:
    """실패한 실행 뒤 다음 실행까지 쉬는 시간 — 장애가 이어질 때 1~2분마다 헛돌지 않게."""
    return 0 if code == 0 else 180


def set_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--minutes", type=float, default=15)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--direct", action="store_true")
    ap.add_argument("--real", action="store_true")
    a = ap.parse_args(argv)
    pb = DEFAULT
    now = datetime.now(timezone.utc)
    plan = resolve(a, now, pb)
    if plan is None:
        print(f"운영 시간 아님({now.astimezone(KST):%Y-%m-%d %H:%M} KST) — 아무것도 하지 않는다")
        return 0
    try:
        token = load_token(name=plan["env"])
    except SystemExit:
        print(f"토큰 없음({plan['env']}) — 아무것도 하지 않는다")
        return 0
    window, scope, end = plan["label"], plan["scope"], plan["end"]
    if end is None:
        until = time.monotonic() + a.minutes * 60
    else:
        until = time.monotonic() + min(a.minutes * 60, (end - now).total_seconds())
    if end is None or plan.get("horizon") == "season":
        horizon_fn = lambda: None   # 시즌 남은 일수(status.season.fullDaysLeft)
    else:
        horizon_fn = lambda: max(0, int((end - datetime.now(timezone.utc)).total_seconds() // REAL_SECONDS_PER_GAME_DAY))
    try:
        key = load_token(name="CLAUDE_API_KEY")
    except SystemExit:
        key = ""
    decider = make_decider({"CLAUDE_API_KEY": key})
    log = DecisionLog(Path(__file__).resolve().parent, scope=scope, tag=plan["tag"])   # 회사마다 기억 · 파일을 나눈다
    log.write("start", window=window, dry_run=a.dry_run, once=a.once, minutes=a.minutes,
              decider=MODEL if decider else "규칙(하이쿠 키 없음)",
              build=(f"투자처 후보 상점 {len(pb.invest_specs)}가지 + 1차 생산({', '.join(pb.production_types)}) 시세 상위"
                     if pb.invest_specs or pb.production_types else f"{pb.shop_kind} {pb.shop_size}"))
    try:
        code = run(McpClient(token), decider, pb, log, until=until, dry_run=a.dry_run, once=a.once, horizon_fn=horizon_fn)
    except Exception as e:   # 뜻밖의 오류로 죽어도 다음 실행은 이어 건다(쉬었다가) — 사람 없이 돈다
        traceback.print_exc()
        log.write("error", where="run", error=f"{type(e).__name__}: {e}"[:300])
        code = 1
    set_output("continue", "true" if should_continue(plan, code, datetime.now(timezone.utc), a.dry_run) else "false")
    set_output("backoff", str(backoff_seconds(code)))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
