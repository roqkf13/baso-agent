"""운영 수치 · 시간 창 — 데이터만. 시즌 · 실측에 따라 여기만 고친다."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Playbook:
    cash_reserve: float = 3_000_000           # 월 정산용 현금(모자라면 자동 대출 → 연체)
    max_land_price: float = 600_000
    # 형식 · 수치는 시험판 실험 3~7(log/2026-12-17.md)에서: 값을 맞춘 편의점이 하루 +$620~710(가동 초기 중),
    # 회수(건설비 20% ÷ 월 순이익) 약 3개월. 소형 마트는 같은 방법으로 약 9개월이라 본대회(약 7개월)에 못 되찾는다.
    shop_kind: str = "convenience"            # build 의 kind
    shop_size: str = "small"
    shop_cost: float = 300_000
    est_shop_net_per_month: float = 18_000    # 편의점 실측 하루 +$621~709(가동 초기 효율 0.7) × 30, 보수적으로
    shop_items: tuple[str, ...] = ("cola", "cookie", "detergent", "coffee_beans")   # 편의점 최대 4품목, 실험 7 의 조합
    shop_price_mul: float = 1.4               # 새 가게 첫 값(소매 기준가 대비) — 실험 6: 1.4배에서도 수요가 처리량의 2배
    price_step_up: float = 0.05               # 처리 한도에 막히고 수요가 넉넉하면 하루 +5%
    price_step_down: float = 0.03             # 수요에 막히고 처리 능력이 남으면 하루 −3%
    price_band: float = 0.15                  # 수요가 처리 한도의 ±15% 안이면 그대로
    price_min_mul: float = 1.0                # 기준가 아래로는 내리지 않는다(게임 안내: 이익이 큰 값은 보통 기준가보다 위)
    price_max_mul: float = 1.8
    crew_cut_below: float = 0.7               # 처리 한도에 막힌 품목이 없고 수요 < 처리 한도 × 이 값이면 직원 줄이기 선택지
    crew_fill_target: float = 0.85            # 줄일 때 목표: 수요가 처리 한도의 이 비율이 되는 인원(처리량은 인원에 비례)
    shop_crew_target: int | None = None       # None = 그 규모 최대
    shop_wage_level: float = 1.0
    min_shop_distance: int = 7                # 편의점 손님 반경 3 × 2 + 1 — 내 가게끼리 손님을 안 나누는 거리
    max_shops: int = 12
    ask_again_days: int = 5                   # 하이쿠가 거절한 같은 질문은 이 게임 일수 동안 다시 묻지 않는다(토큰)
    min_net_30d_to_expand: float = 0.0
    shop_cap_limited_ratio: float = 0.5       # 품목의 절반 이상이 처리 한도에 막히면 인원을 최대로
    clinic_wage_while_hiring: float = 1.3     # 실측: 1.1 은 약 5일에 1명, 1.3 은 약 10일에 3명
    clinic_wage_settled: float = 1.0          # 다 채운 뒤 되돌릴 임금 — 하이쿠가 인건비와 이직 위험을 보고 고른다
    # 투자처 — 하이쿠가 이 후보 가운데 업종 · 규모를 고른다(비우면 위의 상점 한 가지만 짓는 옛 흐름).
    # 코드가 짓고 돌릴 수 있는 종류만 둔다: 상점(품목 · 값 설정), 비급여 의료(인원 · 임금 설정). 의원(급여)은 MCP build 가 막혀 뺐다.
    # 2026-12-17 21시: 의료(미용 · 성형)를 뺐다 — 도시 수요를 이미 플레이어가 거의 다 받는다(미용 1,722명 중 1,415,
    # 성형 90명 중 81). 운영 전략(1차 생산 중심)을 코드에 넣는 동안 현금을 새 의료 시설에 묶지 않는다.
    invest_specs: tuple[tuple[str, str, str], ...] = (
        ("shop", "convenience", "small"), ("shop", "mart", "small"),
    )
    # 1차 생산(설계 docs/superpowers/specs/2026-12-17-operating-strategy-design.md) — 하이쿠가 품목 · 종류를 고른다.
    # 설비 라인을 따로 사야 하는 품목(온실 · 돼지 · 소 · 양식)은 코드가 라인 설치를 몰라 뺀다(produce.free_recipes).
    production_types: tuple[str, ...] = ("farm", "orchard", "ranch")
    production_sizes: tuple[str, ...] = ("large",)   # 상위 회사가 짓는 규모 · 인원 실측(30명)이 있는 규모
    production_crew: tuple[tuple[str, int], ...] = (("large", 30), ("medium", 12), ("small", 3))   # 대형: 남의 농장 · 목장 조사 실측(252일).
    # 중형 · 소형은 어림(조사: 중형 과수원 8 · 중형 농장 21, 소형 목장 · 농장 3) — 하이쿠가 전략 · 실측으로 그 규모를 가리킬 때만 쓴다
    production_top_n: int = 6                # 투자 후보로 보일 1차 생산 품목 수(시세 추정 수익률 순) — 후보가 많으면 하이쿠 입력만 커진다
    production_wage_level: float = 1.0       # 1차 산업은 실업률 2.5% · 미충원 0 — 웃돈 없이 채용된다
    max_same_recipe: int = 3                 # 같은 품목 시설 상한 — NPC 가 받아 주는 양에 상한이 있고 많이 팔수록 값이 눌린다
    max_rural_land_price: float = 300_000    # 1차 생산 땅값 상한(관문 근처 교외 · 농지는 $4만 안팎)
    land_slack: float = 2.0                  # 땅 후보 값은 시즌 시작 값 — 그 뒤 오른 몫을 이만큼 봐준다(그보다 비싸면 서버가 안 판다)
    land_blocks_n: int = 4                   # 땅 후보를 찾는 관문 근처 블록 수(get_block 은 행동력이 안 든다)
    invest_max_cash_share: float = 0.6       # 한 번 투자(건설비 + 땅 상한)는 예비금을 뺀 현금의 이 비율까지
    measure_max_age_days: int = 90           # 다른 회사 시설 조사 결과를 실측으로 쓰는 기간(게임 일)
    measure_min_days: int = 20               # 기록이 이보다 짧은 조사 결과는 실측으로 치지 않는다
    scout_top: int = 10                      # 조사할 시설을 찾는 가치 상위 회사 수
    scout_options_n: int = 4                 # 시장 조사 선택지 수
    scout_max: int = 2                       # 하루에 조사하는 시설 수(행동력 2씩)
    min_clinic_distance: int = 10            # 내 같은 종류 의료 시설끼리 거리(한 블록)
    max_understaffed_medical: int = 1        # 같은 종류 의료 시설이 이만큼 최소 인원 미달이면 그 종류는 더 짓지 않는다
                                             # (가동 초기 약 90게임일 내내 막으면 현금이 논다 — 막을 이유는 의사를 못 구하는 것, 2026-12-17)
    review_every_days: int = 7               # 되돌아보기(교훈 다시 쓰기) 간격(게임 일) — 실행 두 번(약 16분)에 한 번쯤
    history_days: int = 8                    # 유지 선택지 · 되돌아보기에 날마다 보여 주는 시설별 최근 날 수
    history_span_days: int = 30              # 직원 목표를 바꾼 날 · 방향 바뀜을 세는 기간 — 오르내림 주기가 열흘 안팎(2026-12-17)
    max_lessons: int = 8                     # 하이쿠가 남기는 교훈 수 상한
    rescout_days: int = 30                   # 조사한 시설은 이 일수 안에 다시 조사하지 않는다(실적 30일이 다시 쌓일 때쯤)
    strategy_every_days: int = 20            # 전략 점검(하이쿠가 운영 전략을 다시 씀) 간격(게임 일) — 실제 약 40분
    max_debt_ratio: float = 0.5              # 빚 상한: 땅 · 건물 평가 대비(서버 담보 한도보다 작으면 이것). 전략의 빚 목표는 이 안에서
    loan_step: float = 5_000_000             # 한 번에 빌리는 상한
    min_loan: float = 500_000                # 이보다 적게는 빌리지 않는다
    loan_min_roi: float = 0.03               # 빚을 내 지을 후보의 실측 월 수익률 하한(담보 금리 연 7% 대 — 월 0.6%)
    real_until: str = "2026-12-21T00:00:00Z"   # 실제 회사는 시간 창이 아니라 시즌 끝(12-21 09:00 KST)까지 — 사람 없이도 운영이 이어진다
    windows: tuple[tuple[str, str, str, str], ...] = (   # (이름, 시작 UTC, 끝 UTC, 토큰 환경변수)
        ("리허설", "2026-12-17T00:00:00Z", "2026-12-18T09:00:00Z", "BASO_TOKEN_REHEARSAL"),
        ("본대회", "2026-12-19T01:00:00Z", "2026-12-19T08:00:00Z", "BASO_TOKEN_MAIN"),
    )


DEFAULT = Playbook()
