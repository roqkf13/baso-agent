# baso-agent

[Business Agent Simulator Online](https://cap.bluestar.games/)(BASO)에 MCP로 붙어 회사를 운영하는 에이전트.
목표는 등수가 아니라 **합리적이고 효율적인 운영**이다 — 판단마다 근거(조사한 수치)를 남기고, LLM은 판단이 필요할 때만 부른다.

## 읽는 순서

| 문서 | 내용 |
|---|---|
| [DESIGN.md](DESIGN.md) | 왜 · 무엇을 · 어떤 방식으로(반복은 규칙 코드, 판단만 LLM) |
| [RULES.md](RULES.md) | 게임 규칙 중 판단에 쓰는 것만 요약(시즌 2 수치) |
| [log/](log/) | 운영 기록 — 판단 · 근거 · 관찰 · 정정 |
| [bug_report_2026-12-17_clinic_kind.md](bug_report_2026-12-17_clinic_kind.md) | 찾은 게임 서버 버그(MCP로 의원을 못 짓는 문제) |

## 돌리기

파이썬 표준 라이브러리만 쓴다.

```bash
export BASO_MCP_TOKEN=lnk_...        # 게임 웹 「에이전트 연결」 창의 연결 토큰(또는 이 폴더의 .env 에 BASO_MCP_TOKEN=...)
python -I baso_call.py get_status '{}'
python -I baso_call.py survey_block '{"block":"E5"}' out.json   # 결과를 파일로
```

- 게임 서버 앞의 Cloudflare가 파이썬 기본 User-Agent를 막아서(403, error code 1010) 스크립트가 User-Agent를 직접 붙인다.
- 서버가 가끔 502를 돌려준다 — 잠시 뒤 다시 부르면 된다.

## GitHub Actions

- 저장소 Secrets 에 `BASO_MCP_TOKEN` 을 넣는다. 토큰은 저장소 파일에 넣지 않는다.
- `게임 서버 연결 확인` 작업(수동 실행)으로 GitHub 서버에서 게임에 닿는지 본다.

## 올리지 않는 것

- `ref/` — 게임 서버에서 받은 원본 안내 문서 · 데이터(운영사 문서). MCP 리소스 `guide://rules` 등으로 언제든 다시 받는다.
- `.env` — 토큰.
