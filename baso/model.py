"""판단에 쓰는 데이터 — 게임 응답 모양을 모른다(번역은 snapshot.py)."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ItemStat:
    """상점 진열 품목 하나: 지금 가격과 어제 보고서(수요 · 처리 한도 · 판매 · 무엇에 막혔나)."""
    item: str
    price: float
    demand: int
    cap: int
    sold: int
    limited_by: str             # "cap" | "demand" | "stock" | "" (보고서 없음)


@dataclass(frozen=True)
class Building:
    id: int
    type: str
    x: int
    y: int
    size: str
    crew_min: int
    crew_max: int
    crew_target: int
    crew_actual: int
    wage_level: float
    auto_buy: bool | None
    item_count: int
    cap_limited_items: int      # 상점: 어제 처리 한도(cap)에 막힌 품목 수
    missed_patients: int        # 의원: 어제 놓친 환자 수
    ramp_days_left: int
    items: tuple[ItemStat, ...] = ()
    format: str = ""            # 상점 형식(mart · convenience …), 모르면 빈칸
    wage_per_head: float = 0.0  # 직원 1명 월 임금
    recipe: str = ""            # 농장 · 목장 · 과수원 · 공장이 만드는 것, 없으면 빈칸
    auto_sell: bool | None = None   # 산출을 시장에 자동으로 파는지(모르면 None)


@dataclass(frozen=True)
class Snapshot:
    season_id: int
    day_index: int
    company_id: int | None
    cash: float
    ap_left: int
    buildings: tuple[Building, ...] = ()

    def shops(self) -> list[Building]:
        return [b for b in self.buildings if b.type == "shop"]


@dataclass(frozen=True)
class Action:
    tool: str
    args: dict
    ap: int = 0
    cost: float = 0


@dataclass(frozen=True)
class Option:
    id: str
    summary: str                # 근거 수치를 담은 한국어 한 줄
    action: Action | None       # None = 관망
    data: dict = field(default_factory=dict)


HOLD = Option("hold", "관망 — 이번에는 아무것도 하지 않는다", None, {})

# 기록의 게임 일이 오늘보다 이만큼 넘게 뒤면 지난 시즌 기록이다 — 시즌이 다시 시작되면 게임 일이 0 부터 센다(2026-12-19).
# 하루 이틀 앞선 기록(스냅숏이 늦게 읽힌 경우)은 같은 시즌으로 본다.
NEW_SEASON_GAP_DAYS = 30


@dataclass(frozen=True)
class Spec:
    """지을 시설 한 가지: 종류(build 의 type) · 형식(상점의 kind, 없으면 빈칸) · 규모 · 생산품(농장 · 목장 · 과수원의 recipe).
    recipe 는 build 인자가 아니다 — 지은 뒤 configure_building 으로 정한다."""
    type: str
    kind: str
    size: str
    recipe: str = ""

    @property
    def key(self) -> str:
        return ":".join(p for p in (self.type, self.kind, self.size, self.recipe) if p)

    def build_args(self, x: int, y: int) -> dict:
        return {"x": x, "y": y, "type": self.type, **({"kind": self.kind} if self.kind else {}), "size": self.size}


@dataclass(frozen=True)
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    asked: int = 0              # 하이쿠에게 물은 결정 수
    failed: int = 0             # 그중 하이쿠가 실패해(오류 · 거절 · 잘못된 답) 규칙 기본값으로 간 수

    def __add__(self, other: "Usage") -> "Usage":
        return Usage(self.calls + other.calls, self.input_tokens + other.input_tokens,
                     self.output_tokens + other.output_tokens, self.asked + other.asked, self.failed + other.failed)


@dataclass(frozen=True)
class Decision:
    point: str
    chosen: tuple[str, ...]
    reasons: dict
    rejected: dict
    observation: str
    source: str                 # "haiku" | "rule: <이유>"
    usage: Usage = Usage()
