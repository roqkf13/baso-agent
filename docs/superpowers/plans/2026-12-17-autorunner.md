# 자동 운영 Agent 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**목표:** 평가용 토큰의 AI 전용 회사를 사람 없이 운영하는 Agent — 규칙 코드가 선택지와 근거 수치를 만들고, 하이쿠가 고르며 이유를 남기고, 코드가 안전 한도 안에서 실행한다.

**구조:** 판단 재료는 입출력 없는 순수 함수(`model` · `snapshot` · `rules` · `growth` · `decide` · `playbook`)가 만들고, 바깥 호출은 `mcp`(게임) · `llm`(하이쿠) 두 파일만 한다. `runner`의 한 틱 = 상태 읽기 → 유지 선택지 → (확장 허가 시) 블록 선택지 → 조사 → 칸 선택지 → 매입 → 건설 · 설정, 판단마다 「본 데이터 → 검토한 선택지 → 고른 이유 → 도구 호출」과 토큰 사용량을 `log/auto/*.jsonl`에 남긴다. 워크플로가 매시간 50분 동안 게임 하루마다 틱을 반복하고, 어느 평가용 토큰을 쓸지는 시간 창으로 정한다.

**도구:** Python 3.12+(Actions) / 3.14(로컬), 게임 MCP는 표준 라이브러리 `urllib`, 하이쿠는 공식 `anthropic` SDK, pytest, GitHub Actions.

**설계:** [DESIGN.md](../../../DESIGN.md) — 방식 C(규칙 코드 + 필요할 때만 LLM), 2026-12-17 사용자 결정(평가용 토큰 · 하이쿠가 고름 · 개인전). 실측 근거: [log/2026-12-17.md](../../../log/2026-12-17.md).

**일정:** 본대회 **12/19(토) 10:00~17:00 KST**(게임 약 210일). 사용자는 **12/18(금) 17시쯤까지**. 목표 — 목 Task 1~5, 목 밤~금 오전 Task 6(리허설), 금 15시까지 Task 7, 그 뒤 여유.

## 전체 제약

- LLM은 `claude-haiku-5-5` 고정, 키는 `CLAUDE_API_KEY`(사용자 지침). 키가 없거나 호출 · 검증이 실패하면 **규칙 기본 선택**으로 간다 — 운영은 LLM 없이도 돈다
- 🔴 **LLM은 주어진 선택지 id 중에서만 고른다.** 실행할 도구 · 인자는 선택지(코드가 만든 것)에서 오고 LLM 출력에서 오지 않는다
- 🔴 **실행기의 허용 목록:** `create_company` · `survey_block` · `buy_land` · `build` · `configure_building`. 대출 · 땅 매각 · 해고 · 채팅 · 게시판 · 거래 · 채권 · 주인 응대는 부르지 않는다. 대출 → 건설 반복 같은 점수 꼼수도 하지 않는다(강의가 금지)
- 게임 토큰 환경변수: 리허설 `BASO_TOKEN_REHEARSAL` · 본대회 `BASO_TOKEN_MAIN`(둘 다 평가용 `agt_…`). 로컬 시험은 `--direct`로 `BASO_MCP_TOKEN`(연결 토큰 `lnk_…`, 사용자 회사). **토큰 · 키를 출력 · 예외 · 기록에 넣지 않는다**
- 시간 창(UTC): 리허설 ~ `2026-12-18T09:00Z`(금 18:00 KST) · 본대회 `2026-12-19T01:00Z` ~ `2026-12-19T08:00Z`(토 10:00~17:00 KST). 창 밖이면 아무것도 하지 않고 0으로 끝낸다
- 의존성은 `requirements.txt`의 `anthropic` 하나(테스트용 `pytest`는 Actions에서 따로). 게임 호출은 표준 라이브러리만
- 🔴 **공개 저장소:** 로컬 경로 · 개인 정보 금지. 워크플로 실행 조건은 `schedule` · `workflow_dispatch`만
- 기록 문구 · 하이쿠의 이유는 한국어. 숫자는 선택지 데이터에 있는 것만 쓰게 한다
- 건설비의 20%는 짓는 순간 가치에서 빠진다 → **예상 회수 기간이 남은 기간보다 길면 확장 선택지를 아예 내지 않는다**
- 값은 `playbook.py` 한 곳에. 명령은 저장소 루트에서, `$PY` = 로컬 가상환경 파이썬(상위 폴더의 `.venv/bin/python`을 **절대 경로**로 — 상대 경로는 `sys.prefix` 경고가 섞인다)

## 검토 초점

1. **바꾸는 호출(`buy_land` · `build`) 중 502 · 시간 초과** — 다시 보내면 두 번 사거나 짓는다 → 재시도 없이 `ResultUnknown`, 다음 틱이 다시 읽는다: `test_mutating_call_not_retried_on_502`(Task 1), `test_tick_continues_after_result_unknown`(Task 5)
2. **하이쿠가 없는 id · 「하나만」에 둘 · 빈 응답을 낸다** — 그 결정은 규칙 기본으로, 선택지 밖 행동은 절대 없음: `test_decide_rejects_unknown_id_and_falls_back`, `test_decide_one_with_two_ids_falls_back`(Task 4)
3. **시간 창 착오** — 본대회 토큰을 10:00 전에 쓰면 회사가 미리 생기고, 리허설 토큰을 대회 중에 쓰면 엉뚱한 회사를 운영한다: `test_pick_token_by_window`, `test_run_stops_at_window_end`(Task 5)
4. **토큰 만료 · 폐기(401)** — 곧바로 종료 코드 2 → 워크플로 실패 메일: `test_run_returns_2_on_auth_error`(Task 5)
5. **회수가 안 되는 확장 · 예비금 깨기** — 남은 기간 안에 못 되찾는 건설, 월 정산 자동 대출로 가는 지출: `test_may_expand_false_when_payback_exceeds_horizon`, `test_may_expand_false_below_reserve`(Task 3)

## 파일

```
baso/__init__.py
baso/mcp.py         게임 MCP 클라이언트(재시도 · 오류 분류)        — 바깥 호출 1
baso/llm.py         HaikuDecider(선택지 고르기, 토큰 사용량)          — 바깥 호출 2
baso/model.py       Building · Snapshot · Action · Option · Decision · Usage (데이터만)
baso/snapshot.py    게임 응답 → Snapshot · 시설 순이익 번역
baso/playbook.py    운영 수치 · 시간 창(데이터만)
baso/rules.py       유지 선택지: 인원 · 임금 · 자동 매입
baso/growth.py      확장: 후보 블록 · 칸 선택지 · 마트 설정 · 확장 허가 · 회수 기간
baso/decide.py      decide(): 검증 · 규칙 기본값 대체
baso/runner.py      실행기 · 한 틱 · 반복 · DecisionLog · 시간 창
run.py              진입점: python run.py [--minutes 50] [--once] [--dry-run] [--direct]
baso_call.py        (기존) 도구 한 번 부르기 CLI — baso.mcp 를 쓰게 줄인다
requirements.txt    anthropic
tests/fakes.py      FakeClient · FakeDecider · 고정 시계
tests/fixtures/     손으로 만든 작은 JSON(실제 응답과 같은 모양, 원본 덤프 아님)
.github/workflows/agent.yml
```
`run.py` · `baso_call.py`는 로컬 패키지를 import 하므로 `python -I` 없이 돌린다.

---

### Task 1: 게임 MCP 클라이언트

**Files:** Create `baso/__init__.py`, `baso/mcp.py`, `tests/test_mcp.py`, `requirements.txt` · Modify `baso_call.py`

**Interfaces — Produces:**
```python
URL = "https://cap.bluestar.games/mcp"
class AuthError(Exception): ...          # 401 · 403 — 재시도 안 함
class ServerUnavailable(Exception): ...  # 읽기 호출의 5xx · 연결 실패가 재시도 뒤에도 계속
class ResultUnknown(Exception): ...      # 바꾸는 호출 중 5xx · 시간 초과 — 서버에서 됐는지 모름
class ToolError(Exception):              # 도구가 isError 로 거절
    tool: str; message: str
Post = Callable[[str, bytes, dict[str, str], float], tuple[int, dict[str, str], bytes]]  # HTTP 오류도 예외 없이 (status, headers, body)
def load_token(environ: Mapping[str, str] = os.environ, env_files: Sequence[Path] = ..., name: str = "BASO_MCP_TOKEN") -> str
class McpClient:
    def __init__(self, token: str, *, url: str = URL, post: Post | None = None,
                 sleep: Callable[[float], None] = time.sleep, retry_delays: Sequence[float] = (5, 15, 45)): ...
    def call(self, tool: str, args: dict | None = None, *, mutating: bool = False) -> Any: ...
```
- `call`은 첫 content text 를 `json.loads`(JSON 아니면 문자열 그대로). SSE(`data:` 줄)도 읽는다. 세션은 첫 호출 때 `initialize` → `Mcp-Session-Id` → `notifications/initialized`, 404 면 한 번 다시 연다
- 헤더는 기존 `baso_call.py`와 같다(`User-Agent: baso-agent/0.1` 필수 — 없으면 Cloudflare 1010). `env_files` 기본값: 이 저장소 `.env`, 상위 폴더 `.env`

- [ ] **Step 1: 실패하는 테스트**
```python
def test_read_call_retries_on_502_then_succeeds(): ...      # 502, 502, 200 → 결과, sleep [5, 15]
def test_read_call_gives_up_raises_server_unavailable(): ...
def test_mutating_call_not_retried_on_502(): ...             # → ResultUnknown, 도구 호출 POST 1번
def test_401_raises_auth_error_without_retry(): ...
def test_is_error_raises_tool_error(): ...
def test_parses_sse_data_lines(): ...
def test_reinitializes_session_once_on_404(): ...
def test_errors_do_not_contain_token(): ...                  # 모든 예외 str 에 토큰 문자열 없음
def test_load_token_prefers_environ(tmp_path): ...
```
- [ ] **Step 2: 실패 확인** — `$PY -m pytest tests/test_mcp.py -q` → `ModuleNotFoundError: baso`
- [ ] **Step 3: 구현** — `baso_call.py`는 `load_token` + `McpClient.call` CLI 로(사용법 · 출력 그대로, `ToolError`면 `[isError] ` 접두)
- [ ] **Step 4: 통과 확인** — PASS. 실제 서버: `$PY baso_call.py get_status '{}' | head -c 200` → 시즌 · 날짜 JSON
- [ ] **Step 5: 커밋** — `git add baso tests requirements.txt baso_call.py && git commit -m "게임 MCP 클라이언트: 재시도와 오류 분류"`

### Task 2: 데이터 모델 · 상태 번역 · 유지 선택지

**Files:** Create `baso/model.py`, `baso/snapshot.py`, `baso/playbook.py`, `baso/rules.py`, `tests/fakes.py`, `tests/fixtures/status.json`, `tests/fixtures/economy.json`, `tests/test_snapshot.py`, `tests/test_rules.py`

**Interfaces — Produces:**
```python
@dataclass(frozen=True)
class Building:
    id: int; type: str; x: int; y: int; size: str
    crew_min: int; crew_max: int; crew_target: int; crew_actual: int; wage_level: float
    auto_buy: bool | None; item_count: int; cap_limited_items: int   # 상점: 어제 shopStats limitedBy == "cap" 품목 수
    missed_patients: int; ramp_days_left: int                         # 의원: notes 「환자 N명을 놓침」
@dataclass(frozen=True)
class Snapshot:
    season_id: int; day_index: int; company_id: int | None; cash: float; ap_left: int
    buildings: tuple[Building, ...]
@dataclass(frozen=True)
class Action:
    tool: str; args: dict; ap: int; cost: float
@dataclass(frozen=True)
class Option:
    id: str; summary: str; action: Action | None; data: dict          # action None = 관망. summary 는 근거 수치를 담은 한국어 한 줄
HOLD = Option("hold", "관망 — 이번에는 아무것도 하지 않는다", None, {})
@dataclass(frozen=True)
class Usage:
    calls: int = 0; input_tokens: int = 0; output_tokens: int = 0
    def __add__(self, other: "Usage") -> "Usage": ...
@dataclass(frozen=True)
class Decision:
    point: str; chosen: tuple[str, ...]; reasons: dict[str, str]; rejected: dict[str, str]
    observation: str; source: str; usage: Usage                       # source: "haiku" | "rule: <이유>"

def snapshot_from(status: dict, economy: dict | None) -> Snapshot
def upkeep_options(s: Snapshot, pb: Playbook) -> list[Option]

@dataclass(frozen=True)
class Playbook:
    cash_reserve: float = 3_000_000           # 월 정산용 현금(자동 대출 막기)
    max_land_price: float = 600_000
    shop_kind: str = "mart"                   # build 의 kind: mart | convenience — Task 7 에서 실험 3 · 4 로 정한다
    shop_size: str = "small"
    shop_cost: float = 4_000_000
    est_shop_net_per_month: float = 60_000    # 가동 후 월 순이익 추정 — Task 7 에서 실측으로 바꾼다
    shop_items: tuple[str, ...] = ("cereal", "cooking_oil", "cola", "cookie", "chips", "detergent")
    shop_price_mul: float = 1.05
    shop_crew_target: int | None = None       # None = 그 규모 최대
    shop_wage_level: float = 1.0
    min_shop_distance: int = 13               # 마트 손님 반경 6 → 내 마트끼리 손님을 안 나누는 거리
    max_shops: int = 4
    min_net_30d_to_expand: float = 0.0
    shop_cap_limited_ratio: float = 0.5
    clinic_wage_while_hiring: float = 1.3     # 실측: 1.1 은 약 5일에 1명, 1.3 은 약 10일에 3명
    windows: tuple[tuple[str, str, str, str], ...] = (   # (이름, 시작 UTC, 끝 UTC, 토큰 환경변수)
        ("리허설", "2026-12-17T00:00:00Z", "2026-12-18T09:00:00Z", "BASO_TOKEN_REHEARSAL"),
        ("본대회", "2026-12-19T01:00:00Z", "2026-12-19T08:00:00Z", "BASO_TOKEN_MAIN"),
    )
DEFAULT = Playbook()
```
응답 → 필드(2026-12-17 실제 응답에서 확인): `status.season.id` · `status.gameDate.dayIndex` · `status.company`(없으면 null) `.id` `.cash` · `status.actionPoints.left` · `economy.buildings[]`의 `id type x y size autoBuy items ramp.daysLeft crew.{min,max,target,actual,wageLevel}` · `economy.reports.daily.shopStats["x,y"][품목].limitedBy` · `economy.reports.daily.notes[]`. 놓친 환자: `r"\((\d+), (\d+)\) 의원: .*?환자 (\d+)명을 놓침"`. 픽스처는 이 모양으로 손으로(의원 하나, 마트 하나).

`upkeep_options` — 하나의 규칙이 맞을 때마다 선택지 하나(id `crew:<건물id>` · `autobuy:<id>` · `wage:<id>`, 행동은 `configure_building`, 행동력 0 · 비용 0):
1. 상점 `item_count > 0` · `cap_limited_items / item_count >= pb.shop_cap_limited_ratio` · `crew_target < crew_max` → `crewTarget = crew_max`
2. 상점 `item_count > 0` · `auto_buy is False` → `autoBuy = True`
3. 의원 `missed_patients > 0` · `crew_target < crew_max` → `crewTarget = crew_max`
4. 의원 `crew_actual < crew_target` · `wage_level < pb.clinic_wage_while_hiring` → `wageLevel = pb.clinic_wage_while_hiring`

- [ ] **Step 1: 실패하는 테스트**
```python
def test_snapshot_reads_company_cash_ap_and_buildings(): ...   # 마트 cap_limited_items == 6, 의원 missed_patients == 533
def test_snapshot_company_none_when_status_company_null(): ...
def test_upkeep_option_raises_shop_crew_when_cap_limited(): ... # id "crew:1797", action.args == {"buildingId": 1797, "crewTarget": 23}, summary 에 "6/6" 포함
def test_upkeep_no_option_when_demand_limited(): ...
def test_upkeep_option_autobuy(): ...
def test_upkeep_options_clinic_crew_and_wage(): ...
def test_upkeep_is_idempotent_on_its_own_result(): ...
```
- [ ] **Step 2: 실패 확인** — `$PY -m pytest tests/test_snapshot.py tests/test_rules.py -q`
- [ ] **Step 3: 구현** — `snapshot.py`만 응답 키를 안다. `tests/fakes.py`: `FakeClient(responses: dict[str, Any | Callable[[dict], Any]])`(호출을 `calls: list[tuple[str, dict, bool]]`에 남김), `FakeDecider(picks: list[tuple[str, ...]])`(차례로 고른다, `Usage(1, 100, 20)`)
- [ ] **Step 4: 통과 확인** — PASS
- [ ] **Step 5: 커밋** — `git commit -m "데이터 모델 · 상태 번역 · 유지 선택지"`

### Task 3: 확장 — 블록 · 칸 선택지, 마트 설정, 확장 허가

**Files:** Create `baso/growth.py`, `tests/fixtures/map_overview.json`, `tests/fixtures/survey.json`, `tests/fixtures/catalog.json`, `tests/test_growth.py`

**Interfaces — Consumes:** Task 2 의 모델 · `Playbook` · **Produces:**
```python
def block_center(block: str) -> tuple[int, int]     # "D3" → (25, 35): 글자 = 세로(A=0), 숫자 = 가로(1부터), 블록 10×10
def payback_months(pb: Playbook) -> float            # 0.2 × shop_cost ÷ est_shop_net_per_month
def may_expand(s: Snapshot, net_30d: Mapping[tuple[int, int], float], pb: Playbook,
               horizon_days: int) -> tuple[bool, str]
def block_options(overview: dict, shops_xy: Sequence[tuple[int, int]], pb: Playbook,
                  skip: Collection[str] = (), n: int = 3) -> list[Option]      # 끝에 HOLD
def cell_options(survey: dict, shops_xy: Sequence[tuple[int, int]], pb: Playbook, n: int = 3) -> list[Option]  # 끝에 HOLD
def shop_config(building_id: int, catalog: dict, crew_max: int, pb: Playbook) -> dict
```
- `may_expand` — 모두 참이어야 `True`(거절 이유는 걸린 조건과 수치 한 줄): 상점 수 `< pb.max_shops` · `ramp_days_left > 0`인 건물 없음 · `cash − (pb.shop_cost + pb.max_land_price) ≥ pb.cash_reserve` · `ap_left ≥ 9`(조사 3 + 매입 2 + 건설 4, 같은 날 끝내야 빈 땅 재산세가 안 붙는다) · 기존 시설이 있으면 `sum(net_30d.values()) ≥ pb.min_net_30d_to_expand` · **`payback_months(pb) ≤ horizon_days / 30`**
- `block_options`: `overview.blocks` 행 `[block, zones, vacantLots, avgLand, avgDay, avgNight]`을 `avgDay + avgNight` 내림차순, `avgDay + avgNight == 0` 제외, 블록 중심이 내 상점과 체비쇼프 거리 `< pb.min_shop_distance`면 제외, `skip` 제외, 상위 `n`개 → id `survey:<블록>`, 행동 `survey_block {block}`(행동력 3), data = 행 값 + 가장 가까운 내 상점까지 거리
- `cell_options`: `survey.cells` 중 `tag ∈ {vacant, npc}`, 값 = `land × 2500 × (1.5 if npc)` ≤ `pb.max_land_price`, 내 상점과 거리 ≥ `pb.min_shop_distance`, `day + night` 내림차순(같으면 싼 칸) 상위 `n`개 → id `buy:<x>,<y>`, 행동 `buy_land {x, y, maxPrice: round(값 × 1.02)}`(행동력 2, 비용 = 값), data = 값 · 낮 · 밤 · 태그 · 예상 회수 개월
- `shop_config`: `{"buildingId", "items": [{"item", "price": round(retailBase × pb.shop_price_mul, 2)}], "autoBuy": True, "crewTarget": pb.shop_crew_target or crew_max, "wageLevel": pb.shop_wage_level}`. `retailBase`는 `catalog.items[]`에서 `key`로, 없는 품목은 뺀다(다 없으면 `ValueError`)

- [ ] **Step 1: 실패하는 테스트**
```python
def test_block_center(): assert block_center("D3") == (25, 35) and block_center("A1") == (5, 5)
def test_block_options_ranked_by_flow_skip_near_shops_and_end_with_hold(): ...
def test_cell_options_flow_under_price_cap_with_npc_premium(): ...   # npc land 128 → 값 480,000
def test_cell_options_only_hold_when_all_too_expensive(): ...
def test_shop_config_prices_from_retail_base(): ...                   # cola retailBase 3.43 → 3.6
def test_may_expand_true_for_fresh_company(): ...                     # 건물 0, 현금 3천만, 행동력 10, 남은 210일, est 월 20만(회수 4개월)
def test_may_expand_false_below_reserve(): ...
def test_may_expand_false_while_ramping(): ...
def test_may_expand_false_when_payback_exceeds_horizon(): ...         # 기본값(est 월 6만 → 회수 13.3개월), 남은 210일
```
- [ ] **Step 2: 실패 확인** — `$PY -m pytest tests/test_growth.py -q`
- [ ] **Step 3: 구현** — 입출력 없음
- [ ] **Step 4: 통과 확인** — PASS
- [ ] **Step 5: 커밋** — `git commit -m "확장 선택지: 블록 · 칸 · 마트 설정 · 확장 허가(회수 기간)"`

### Task 4: 하이쿠가 고르기 — 검증과 규칙 기본값

**Files:** Create `baso/llm.py`, `baso/decide.py`, `tests/test_decide.py`, `tests/test_llm.py` · 로컬 설치 `$PY -m pip install anthropic`

**Interfaces — Consumes:** `Option` · `Decision` · `Usage`(Task 2) · **Produces:**
```python
MODEL = "claude-haiku-5-5"
class Decider(Protocol):
    def choose(self, point: str, situation: dict, options: Sequence[Option], pick: str) -> Decision: ...
        # pick: "one"(id 하나, hold 포함) | "any"(0개 이상, hold 빼고)
class HaikuDecider:
    def __init__(self, api_key: str, client: "anthropic.Anthropic | None" = None): ...
def make_decider(environ: Mapping[str, str] = os.environ) -> Decider | None   # CLAUDE_API_KEY 없으면 None

def rule_default(point: str, options: Sequence[Option], pick: str, why: str) -> Decision  # one: 첫 비-hold(없으면 hold), any: 비-hold 전부
def decide(decider: Decider | None, point: str, situation: dict, options: Sequence[Option], pick: str) -> Decision
```
- `HaikuDecider.choose`: `messages.create(model=MODEL, max_tokens=8000, output_config={"effort": "medium", "format": <JSON 스키마>}, system=SYSTEM, messages=[{"role": "user", "content": <상황 + 선택지 JSON>}])`. 출력 스키마: `{"observation": str, "chosen": [{"id": str, "reason": str}], "rejected": [{"id": str, "reason": str}]}`(동적 키 없이 배열). `Usage(1, usage.input_tokens, usage.output_tokens)`를 담는다
- `SYSTEM`(상수, 한국어): 역할(AI 전용 회사의 경영 Agent) · 목표(대회 끝 시점의 기업 가치) · 원칙(건물은 짓는 순간 20% 손실 → 남은 기간 안에 회수되는 것만, 예비금 유지, 모르면 관망) · 이유는 선택지 데이터의 숫자를 인용해 한두 문장 · 고르지 않은 선택지도 짧은 이유. 상황(`situation`)에는 단기 기억(날짜 · 현금 · 행동력 · 남은 일수 · 건물 요약)과 장기 기억(`log.recent()`의 최근 결정 요약 · 플레이북 실측값)을 넣는다
- `decide`: decider 없음 · 예외 · `chosen` id 가 선택지에 없음 · `pick == "one"`인데 개수 ≠ 1 · `pick == "any"`인데 hold 포함 → `rule_default(…, why)`, 단 하이쿠 호출의 `usage`는 남긴다(토큰은 썼으므로)

- [ ] **Step 1: 실패하는 테스트**
```python
def test_decide_uses_decider_choice(): ...
def test_decide_rejects_unknown_id_and_falls_back(): ...      # chosen "build:99,99" → source.startswith("rule"), usage.calls == 1
def test_decide_one_with_two_ids_falls_back(): ...
def test_decide_without_decider_uses_rule_default(): ...       # one → 첫 비-hold, any → 비-hold 전부
def test_decide_exception_falls_back(): ...
def test_haiku_decider_sends_model_schema_and_counts_tokens(): ...  # 가짜 anthropic 클라이언트: model == "claude-haiku-5-5", output_config.format 있음, Usage(1, 입력, 출력)
```
- [ ] **Step 2: 실패 확인** — `$PY -m pytest tests/test_decide.py tests/test_llm.py -q`
- [ ] **Step 3: 구현** — `anthropic` import 는 `llm.py` 에만
- [ ] **Step 4: 통과 확인** — PASS. 실제 호출 한 번(1센트 미만): `$PY -c "…make_decider().choose('시험', {'현금': 25000000}, [마트 인원 선택지, HOLD], 'one')"` → 이유가 한국어, 선택지의 숫자만 인용, 토큰 수가 찍힌다
- [ ] **Step 5: 커밋** — `git commit -m "하이쿠 결정: 선택지 검증 · 규칙 기본값 · 토큰 사용량"`

### Task 5: 실행기 · 한 틱 · 반복 · 기록 · 시간 창

**Files:** Create `baso/runner.py`, `run.py`, `tests/test_runner.py`

**Interfaces — Consumes:** Task 1~4 전부 · **Produces:**
```python
MUTATING_TOOLS = frozenset({"create_company", "survey_block", "buy_land", "build", "configure_building"})
class DecisionLog:
    def __init__(self, root: Path, clock: Callable[[], datetime] = ...): ...   # root/log/auto/<UTC 날짜>.jsonl 덧붙임 + 표준출력 한 줄
    def write(self, kind: str, **fields) -> None: ...                          # kind: start · decision · action · error · tick · end
    def recent(self, n: int = 8) -> list[str]: ...                             # 최근 decision 의 「고른 것 — 이유」 요약
def pick_window(now: datetime, pb: Playbook) -> tuple[str, str, datetime] | None   # (이름, 토큰 환경변수, 창 끝)
def execute(client, action: Action, *, dry_run: bool, log: DecisionLog) -> Any | None
def tick(client, decider, pb: Playbook, log: DecisionLog, *, horizon_days: int, dry_run: bool = False) -> Usage
def run(client, decider, pb: Playbook, log: DecisionLog, *, until: float, dry_run: bool = False, once: bool = False,
        clock: Callable[[], float] = time.monotonic) -> int          # 0 정상 · 2 인증 오류
```
- `decision` 기록 = `{point, data: 상황 요약, options: [{id, summary}], chosen, reasons, rejected, observation, source, usage}` → 그 뒤 `action` 기록 = `{tool, args, result 요약 | error}`. 강의의 「본 데이터 → 검토한 선택지 → 고른 이유 → 도구 호출」 순서 그대로
- `execute`: 허용 목록 밖이면 `ValueError`(부르지 않음). `dry_run`이면 기록만. 아니면 `client.call(tool, args, mutating=True)`, `ToolError` · `ResultUnknown`은 기록하고 `None`

`tick` 순서(돌려주는 값 = 이 틱의 하이쿠 사용량 합):
1. `get_status` — `ServerUnavailable`이면 기록하고 끝
2. 회사 없음 → `create_company`(판단 없이 규칙) → 다시 읽기
3. `get_economy` → `snapshot_from`. 설정 안 된 상점(`item_count == 0`) → `get_catalog` → `shop_config` → `configure_building`(규칙, 판단 없음)
4. 건물 없는 내 땅(`get_world {withLand: true, companyIds: [내 id]}`의 `land` − `buildings`) → `build {x, y, type: "shop", kind: pb.shop_kind, size: pb.shop_size}` → 3 으로(산 땅을 놀리면 재산세만 낸다 — 판단 없음)
5. `upkeep_options`가 있으면 `decide(…, "유지", pick="any")` → 고른 것 실행
6. `may_expand`(순이익은 `get_facility_finance` — **응답 키는 이 과제에서 실제 호출로 확인해 `snapshot.net_30d_from(fin) -> dict[(x, y), float]`로 번역**)가 참이면 `get_map_overview` → `block_options` → `decide(…, "확장 블록", pick="one")` → hold 면 끝, 아니면 `survey_block` → `cell_options` → `decide(…, "매입 칸", pick="one")` → hold 면 그 블록을 이번 실행의 `skip`에 넣고 끝, 아니면 `buy_land` → 4 로
7. `tick` 기록: 날짜 · 현금 · 행동력 · 한 일 수 · 이 틱 토큰

`run`: `once`면 한 번. 아니면 `clock() < until`인 동안 틱 → `wait_for_next_day`(`advanced: false`면 다시). `AuthError` → 기록하고 2. 그 밖의 예외는 기록하고 다음 날로. 끝에 `end` 기록 = 틱 수 · 하이쿠 호출 수 · 입력/출력 토큰 · 추정 비용(입력 $0.10, 출력 $0.50 / 100만 토큰). 환경변수 `GITHUB_STEP_SUMMARY`가 있으면 같은 내용을 표로.
`run.py`: `--direct`면 `load_token()`(연결 토큰, 창 무시). 아니면 `pick_window(utcnow)` — 없으면 「운영 시간 아님」 출력 후 0, 있으면 그 환경변수 토큰(비었으면 「토큰 없음」 후 0), `until = min(지금 + minutes, 창 끝)`, `horizon_days = (창 끝 − 지금) ÷ 120초`(`--direct`는 `status.season.fullDaysLeft`).

- [ ] **Step 1: 실패하는 테스트**
```python
def test_execute_refuses_tool_outside_allowlist(): ...        # Action("take_loan", …) → ValueError, 호출 0
def test_dry_run_calls_no_mutating_tool(): ...
def test_creates_company_when_none(): ...
def test_new_company_opening_survey_buy_build_configure(): ... # pb = replace(DEFAULT, est_shop_net_per_month=200_000), FakeDecider 가 survey:D3 → buy:25,31 → 호출 순서 survey_block, buy_land, build, configure_building
def test_hold_at_block_decision_spends_nothing(): ...
def test_decision_logged_before_action_with_options(): ...    # jsonl: decision(options 3+hold, reasons) 다음 줄이 action
def test_tick_continues_after_result_unknown(): ...
def test_run_returns_2_on_auth_error(): ...
def test_pick_token_by_window(): ...                           # 금 17:59 KST → 리허설, 금 18:01 → None, 토 10:00 → 본대회, 토 17:00 → None
def test_run_stops_at_window_end(): ...
```
- [ ] **Step 2: 실패 확인** — `$PY -m pytest tests/test_runner.py -q`
- [ ] **Step 3: 구현**
- [ ] **Step 4: 통과 확인** — `$PY -m pytest -q` 전체 PASS. 실제 서버(사용자 회사, 바꾸지 않음): `$PY run.py --direct --once --dry-run` → 모드 줄 · 판단 기록(선택지 · 고른 것 · 이유 · 토큰) · `log/auto/<날짜>.jsonl`
- [ ] **Step 5: 커밋** — `git add baso run.py tests && git commit -m "실행기: 판단 기록 · 허용 목록 · 시간 창"`

### Task 6: GitHub Actions 예약 실행 · 리허설

**Files:** Create `.github/workflows/agent.yml` · Modify `README.md`(돌리는 법 · 멈추는 법 · 기록 읽는 법)

```yaml
name: 자동 운영
on:
  schedule:
    - cron: "17 * * * *"        # 매시 17분(정각은 GitHub 혼잡으로 밀린다)
    - cron: "1 1 19 12 *"       # 본대회 시작 직후(토 10:01 KST)
  workflow_dispatch:
    inputs:
      minutes: {default: "50"}
      dry_run: {type: boolean, default: false}
concurrency: {group: baso-agent, cancel-in-progress: false}
permissions: {contents: write}
jobs: run — ubuntu-latest, timeout-minutes 60:
  checkout → setup-python 3.12 → pip install -r requirements.txt pytest → python -m pytest -q(실패하면 운영 안 함)
  → python run.py --minutes <입력 또는 50> [--dry-run]
      env: BASO_TOKEN_REHEARSAL, BASO_TOKEN_MAIN, CLAUDE_API_KEY (secrets)
  → if: always() — log/auto 가 바뀌었으면 github-actions[bot] 으로 커밋 → git pull --rebase → push
```
멈추는 법(README): Actions 화면에서 「자동 운영」 워크플로 Disable.

- [ ] **Step 1: 비밀값 `CLAUDE_API_KEY` 등록 — 사용자 확인 뒤**, `.env` 값을 화면에 찍지 않고 `gh secret set`의 표준입력으로
- [ ] **Step 2: 리허설용 평가용 토큰** — 사용자가 웹 에이전트 창에서 발급 → 클립보드로 받아(화면 · 대화에 안 남김) 모양(`agt_` 접두)만 보고 `gh secret set BASO_TOKEN_REHEARSAL` — 사용자 확인 뒤
- [ ] **Step 3: 워크플로 push → 수동 실행(시험 모드, 5분)** — `gh workflow run agent.yml -f minutes=5 -f dry_run=true` → 성공, 로그에 「리허설」 · 토큰 `***`
- [ ] **Step 4: 수동 실행(실전, 50분)** → 새 AI 회사 세우기 → 조사 → 매입 → 건설 → 설정이 실제로 일어나는지, `log/auto/` 커밋, 웹(관전)에서 확인. 고칠 것이 나오면 테스트부터 고친다
- [ ] **Step 5: 예약 실행 확인** — 다음 17분 뒤 `gh run list --repo roqkf13/baso-agent --workflow agent.yml --limit 3`에 `schedule` 실행
- [ ] **Step 6: 본대회용 평가용 토큰** — 금 17시 전에 같은 방법으로 `BASO_TOKEN_MAIN`(토요일 10:00 전에는 코드가 안 쓴다)
- [ ] **Step 7: 커밋** — `git commit -m "자동 운영 예약 실행 워크플로"`

### Task 7: 시험판 · 리허설 수치로 플레이북 확정 · 인계

**Files:** Modify `baso/playbook.py`, `log/2026-12-18.md`, `README.md`

- [ ] **Step 1: 실측 읽기** — 편의점 실험 4(`log/`)와 마트 실험 3(직원 23명)의 shopStats · `$PY baso_call.py get_facility_finance '{"x":25,"y":31}'` 일별 순이익, 리허설 회사의 첫 마트 수치
- [ ] **Step 2: 값 정하기** — 형식(`shop_kind` · `shop_size` · `shop_cost` · `shop_items` · `min_shop_distance` = 손님 반경 × 2 + 1)은 **회수 개월(건설비 × 0.2 ÷ 월 순이익)이 짧은 쪽**으로. `est_shop_net_per_month` = 가동 초기가 끝난 날들의 일 순이익 × 30(초기 효율 · 운영비 1.5배 구간은 빼고, 그 구간 손실은 따로 적는다). 23명에서도 대부분 `limitedBy: cap`이면 `shop_crew_target = None` 유지. 회수 개월이 7개월(본대회 길이)을 넘으면 확장 선택지가 안 나오는 것이 정상 — 그 판단을 기록에 남긴다
- [ ] **Step 3: 판단을 운영 기록에** — 값 · 근거 수치 · 버린 대안
- [ ] **Step 4: 전체 테스트 · push**
- [ ] **Step 5: 인계** — 비공개 `_notes/`(HANDOFF 지금 상태 · 확인 명령, MEMORY 플레이북 결정), README 「사람 없이 도는 중 · 멈추는 법 · 기록 읽는 법」

## 하지 않는 것

- 의원 — MCP 로 못 짓고(버그), 임차 경제성 실측이 없다
- 주인 응대(보고서 · 메시지) — AI 전용 회사에는 주인이 없다
- 다른 Agent 와 협업(A2A) — 개인전
- 가격 자동 조정 · 공장 · 계약 · 대출 — 실측 없이 사람 없이 돌릴 수 없다
- LLM 이 도구 · 인자를 직접 정하기 — 선택지 id 만 고른다
