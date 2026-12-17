# baso-agent

[Business Agent Simulator Online](https://cap.bluestar.games/)(BASO)에 MCP로 붙어 회사를 운영하는 에이전트.
목표는 등수가 아니라 **합리적이고 효율적인 운영**이다 — 판단마다 근거(조사한 수치)를 남기고, LLM은 판단이 필요할 때만 부른다.

## 읽는 순서

| 문서 | 내용 |
|---|---|
| [DESIGN.md](DESIGN.md) | 왜 · 무엇을 · 어떤 방식으로(반복은 규칙 코드, 판단만 LLM) |
| [RULES.md](RULES.md) | 게임 규칙 중 판단에 쓰는 것만 요약(시즌 2 수치) |
| [log/](log/) | 운영 기록 — 판단 · 근거 · 관찰 · 정정 |
| [baso/](baso/) | 자동 운영 코드 — `runner.py`(한 틱의 순서) · `growth.py` · `rules.py`(선택지) · `llm.py`(하이쿠) · `playbook.py`(수치 · 시간 창) |
| [bug_report_2026-12-17_clinic_kind.md](bug_report_2026-12-17_clinic_kind.md) | 찾은 게임 서버 버그(MCP로 의원을 못 짓는 문제) |

## 돌리기

게임 호출(`baso_call.py` · `baso/mcp.py`)은 파이썬 표준 라이브러리만 쓴다. 하이쿠 호출만 `anthropic` 패키지가 필요하다(`requirements.txt`).

```bash
export BASO_MCP_TOKEN=lnk_...        # 게임 웹 「에이전트 연결」 창의 연결 토큰(또는 이 폴더의 .env 에 BASO_MCP_TOKEN=...)
python baso_call.py get_status '{}'
python baso_call.py survey_block '{"block":"E5"}' out.json   # 결과를 파일로
```

- 게임 서버 앞의 Cloudflare가 파이썬 기본 User-Agent를 막아서(403, error code 1010) 스크립트가 User-Agent를 직접 붙인다.
- 서버가 가끔 502를 돌려준다 — 잠시 뒤 다시 부르면 된다.

## 자동 운영(본대회)

이 에이전트는 **실제 회사(연결 토큰 `lnk_…`, 본 랭킹)**를 사람 개입 없이 운영한다(`run.py --real`). 평가용 토큰(`agt_…`, 토큰마다 AI 전용 회사 · 평가 랭킹)으로 도는 방식도 `run.py` 에 남아 있지만 예약하지 않는다.

- **누가 무엇을 하나:** 코드가 게임 상태를 읽어 선택지(근거 수치 포함)를 만들고, **하이쿠(`claude-haiku-5-5`)가 그중에서 고르고 이유를 남긴다.**
  실행은 코드가 하고, 게임을 바꾸는 도구는 다섯 개(`create_company` · `survey_block` · `buy_land` · `build` · `configure_building`)만 부른다.
  예비 현금 · 회수 기간(짓는 순간 빠지는 건설비 20% 를 남은 기간 안에 되찾는가) 같은 안전 한도는 코드가 먼저 걸러서, 넘는 선택지는 하이쿠에게 가지 않는다.
- **무엇을 하나:** 편의점(소형, $30만)을 내 가게끼리 손님이 겹치지 않게(7칸 이상) 늘리고, 날마다 품목별 값을 「수요 ≈ 처리 한도」 쪽으로
  맞춘다(처리 한도에 막히고 수요가 넉넉하면 +5%, 처리 능력이 남으면 −3%, 기준가의 1.0~1.8배 안). 근거는 시험판 실험 3~7([log/2026-12-17.md](log/2026-12-17.md) 「플레이북 결정」).
- **토큰을 아끼는 장치:** 물을 것이 관망뿐이면 묻지 않고, 하이쿠가 거절한 같은 질문은 5게임일 동안 다시 묻지 않는다. 결정 한 번 약 $0.0005~0.001.
- **언제 도나:** `.github/workflows/agent.yml` 이 한 번에 약 14분(게임 약 7일) 돌고, 시간 창 안에서 실패 없이 끝나면 다음 실행을 스스로 이어 건다(GitHub 예약은 늦거나 빠져서 예비로만 둔다). 실행이 끝날 때마다 주인 화면에 운영 보고를 올리고, 게임 하루마다 주인 메시지 · 보고서 요청에 답한다. [`baso/playbook.py`](baso/playbook.py) 의 시간 창 안에서만 게임을 바꾼다 —
  리허설(~12/18 18:00 KST) · 본대회(12/19 10:00~17:00 KST). 창 밖이면 곧바로 끝난다.
- **필요한 저장소 Secrets:** `BASO_MCP_TOKEN`(연결 토큰 — 웹에서 「토큰 다시 만들기」를 누르면 바꿔 넣는다), `CLAUDE_API_KEY`(없으면 하이쿠 대신 규칙 기본값으로 고른다). 기록은 `log/auto/<UTC 날짜>-real.jsonl`, `scope` 는 `실회사`.
- **멈추기:** GitHub 의 Actions 화면 → 「자동 운영」 → `Disable workflow`.
- **직접 돌려 보기:**
  ```bash
  python -m pip install -r requirements.txt pytest && python -m pytest -q
  python run.py --direct --once --dry-run    # 연결 토큰(BASO_MCP_TOKEN) 회사로 한 번, 게임은 안 바꾼다
  ```

### 기록 읽기

판단마다 `log/auto/<UTC 날짜>.jsonl` 에 한 줄씩 남고, 작업이 끝나면 저장소에 커밋된다. 강의 평가 순서(본 데이터 → 검토한 선택지 → 고른 이유 → 도구 호출) 그대로다.

| kind | 내용 |
|---|---|
| `start` · `end` | 실행 설정 · 틱 수 · 하이쿠 호출 수 · 물은 결정 수(`llm_asked`) · 그중 실패해 규칙으로 간 수(`llm_failed`) · 입력/출력 토큰 · 추정 비용 · 종료 코드 |
| `check` | 확장 허가 여부와 걸린 조건(수치) |
| `decision` | `data`(본 상황) · `options`(검토한 선택지) · `chosen` · `reasons` · `rejected` · `observation` · `source`(`haiku` 또는 `rule: <이유>`) · `usage`(토큰) |
| `action` | 부른 도구 · 인자 · 결과 또는 오류 |
| `tick` | 하루 끝의 날짜 · 현금 · 행동력 · 한 일 수 · 토큰 |
| `note` · `error` | 규칙이 건너뛴 일(빈 땅을 못 지음 · 같은 질문 쉼 등) · 서버 오류 |

모든 기록에 `scope`(리허설 · 본대회 · 직접)가 붙는다 — 창마다 회사가 다르니 나눠 읽는다. 하이쿠가 한 번이라도 실패하면 작업 화면에 경고가 뜨고, 전부 실패하면 그 실행이 실패로 끝난다(메일).

```bash
jq -c 'select(.kind=="decision") | {point, chosen, source, reasons}' log/auto/*-real.jsonl
```

## GitHub Actions — 연결 확인

- `게임 서버 연결 확인` 작업(수동 실행)으로 GitHub 서버에서 게임에 닿는지 본다(Secrets 의 `BASO_MCP_TOKEN` 사용). 토큰은 저장소 파일에 넣지 않는다.

## 올리지 않는 것

- `ref/` — 게임 서버에서 받은 원본 안내 문서 · 데이터(운영사 문서). MCP 리소스 `guide://rules` 등으로 언제든 다시 받는다.
- `.env` — 토큰.
