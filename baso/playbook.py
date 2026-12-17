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
    # 투자처 — 하이쿠가 이 후보 가운데 업종 · 규모를 고른다(비우면 위의 상점 한 가지만 짓는 옛 흐름).
    # 코드가 짓고 돌릴 수 있는 종류만 둔다: 상점(품목 · 값 설정), 비급여 의료(인원 · 임금 설정). 의원(급여)은 MCP build 가 막혀 뺐다.
    invest_specs: tuple[tuple[str, str, str], ...] = (
        ("shop", "convenience", "small"), ("shop", "mart", "small"),
        ("beauty_clinic", "", "small"), ("beauty_clinic", "", "medium"), ("beauty_clinic", "", "large"),
        ("plastic_surgery", "", "small"), ("plastic_surgery", "", "medium"), ("plastic_surgery", "", "large"),
    )
    invest_max_cash_share: float = 0.5       # 한 번 투자(건설비 + 땅 상한)는 예비금을 뺀 현금의 이 비율까지
    measure_max_age_days: int = 90           # 다른 회사 시설 조사 결과를 실측으로 쓰는 기간(게임 일)
    measure_min_days: int = 20               # 기록이 이보다 짧은 조사 결과는 실측으로 치지 않는다
    scout_top: int = 10                      # 조사할 시설을 찾는 가치 상위 회사 수
    scout_options_n: int = 4                 # 시장 조사 선택지 수
    scout_max: int = 2                       # 하루에 조사하는 시설 수(행동력 2씩)
    min_clinic_distance: int = 10            # 내 같은 종류 의료 시설끼리 거리(한 블록)
    max_understaffed_medical: int = 1        # 같은 종류 의료 시설이 이만큼 최소 인원 미달이면 그 종류는 더 짓지 않는다
                                             # (가동 초기 약 90게임일 내내 막으면 현금이 논다 — 막을 이유는 의사를 못 구하는 것, 2026-12-17)
    review_every_days: int = 7               # 되돌아보기(교훈 다시 쓰기) 간격(게임 일) — 실행 하나(약 14분 ≈ 7일)에 한 번쯤
    history_days: int = 8                    # 유지 선택지 · 되돌아보기에 날마다 보여 주는 시설별 최근 날 수
    history_span_days: int = 30              # 직원 목표를 바꾼 날 · 방향 바뀜을 세는 기간 — 오르내림 주기가 열흘 안팎(2026-12-17)
    max_lessons: int = 8                     # 하이쿠가 남기는 교훈 수 상한
    windows: tuple[tuple[str, str, str, str], ...] = (   # (이름, 시작 UTC, 끝 UTC, 토큰 환경변수)
        ("리허설", "2026-12-17T00:00:00Z", "2026-12-18T09:00:00Z", "BASO_TOKEN_REHEARSAL"),
        ("본대회", "2026-12-19T01:00:00Z", "2026-12-19T08:00:00Z", "BASO_TOKEN_MAIN"),
    )


DEFAULT = Playbook()
