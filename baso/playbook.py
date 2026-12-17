"""운영 수치 · 시간 창 — 데이터만. 시즌 · 실측에 따라 여기만 고친다."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Playbook:
    cash_reserve: float = 3_000_000           # 월 정산용 현금(모자라면 자동 대출 → 연체)
    max_land_price: float = 600_000
    shop_kind: str = "mart"                   # build 의 kind: mart | convenience — 실험 3 · 4 로 정한다
    shop_size: str = "small"
    shop_cost: float = 4_000_000
    est_shop_net_per_month: float = 60_000    # 가동 후 월 순이익 추정 — 실측으로 바꾼다
    shop_items: tuple[str, ...] = ("cereal", "cooking_oil", "cola", "cookie", "chips", "detergent")
    shop_price_mul: float = 1.05              # 소매 기준가 대비
    shop_crew_target: int | None = None       # None = 그 규모 최대
    shop_wage_level: float = 1.0
    min_shop_distance: int = 13               # 마트 손님 반경 6 → 내 가게끼리 손님을 안 나누는 거리
    max_shops: int = 4
    min_net_30d_to_expand: float = 0.0
    shop_cap_limited_ratio: float = 0.5       # 품목의 절반 이상이 처리 한도에 막히면 인원을 최대로
    clinic_wage_while_hiring: float = 1.3     # 실측: 1.1 은 약 5일에 1명, 1.3 은 약 10일에 3명
    windows: tuple[tuple[str, str, str, str], ...] = (   # (이름, 시작 UTC, 끝 UTC, 토큰 환경변수)
        ("리허설", "2026-12-17T00:00:00Z", "2026-12-18T09:00:00Z", "BASO_TOKEN_REHEARSAL"),
        ("본대회", "2026-12-19T01:00:00Z", "2026-12-19T08:00:00Z", "BASO_TOKEN_MAIN"),
    )


DEFAULT = Playbook()
