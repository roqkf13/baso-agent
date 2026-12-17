"""자동 운영 실행: python run.py [--minutes 50] [--once] [--dry-run] [--direct]

- 기본: 지금 시각이 플레이북의 시간 창(리허설 · 본대회) 안이면 그 창의 평가용 토큰(환경변수)으로 돈다. 창 밖이면 아무것도 안 하고 끝.
- --direct: 연결 토큰(BASO_MCP_TOKEN, 사용자 회사)으로 창과 무관하게 — 시험용. --dry-run 과 같이 쓴다.
- --dry-run: 게임을 바꾸는 도구는 부르지 않고 기록만(하이쿠 판단은 한다).
- 하이쿠 키: CLAUDE_API_KEY(환경변수 → .env). 없으면 규칙 기본값으로 고른다.
"""
import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from baso.llm import MODEL, make_decider
from baso.mcp import McpClient, load_token
from baso.playbook import DEFAULT
from baso.runner import REAL_SECONDS_PER_GAME_DAY, DecisionLog, pick_window, run


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--minutes", type=float, default=50)
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--direct", action="store_true")
    a = ap.parse_args(argv)
    pb = DEFAULT
    now = datetime.now(timezone.utc)
    if a.direct:
        token, window, until = load_token(), "직접(연결 토큰)", time.monotonic() + a.minutes * 60
        scope = "직접"
        horizon_fn = lambda: None   # 시즌 남은 일수(status.season.fullDaysLeft)
    else:
        w = pick_window(now, pb)
        if w is None:
            print(f"운영 시간 아님({now:%Y-%m-%d %H:%M} UTC) — 아무것도 하지 않는다")
            return 0
        name, env, end = w
        try:
            token = load_token(name=env)
        except SystemExit:
            print(f"토큰 없음({env}) — 아무것도 하지 않는다")
            return 0
        window, scope = f"{name}(~{end:%m-%d %H:%M} UTC)", name
        until = time.monotonic() + min(a.minutes * 60, (end - now).total_seconds())
        horizon_fn = lambda: max(0, int((end - datetime.now(timezone.utc)).total_seconds() // REAL_SECONDS_PER_GAME_DAY))
    try:
        key = load_token(name="CLAUDE_API_KEY")
    except SystemExit:
        key = ""
    decider = make_decider({"CLAUDE_API_KEY": key})
    log = DecisionLog(Path(__file__).resolve().parent, scope=scope)   # 창마다 회사가 다르다 — 기억을 섞지 않는다
    log.write("start", window=window, dry_run=a.dry_run, once=a.once, minutes=a.minutes,
              decider=MODEL if decider else "규칙(하이쿠 키 없음)", shop=f"{pb.shop_kind} {pb.shop_size}")
    return run(McpClient(token), decider, pb, log, until=until, dry_run=a.dry_run, once=a.once, horizon_fn=horizon_fn)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
