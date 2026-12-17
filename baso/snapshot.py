"""게임 응답 → Snapshot 번역. 응답의 키 이름은 이 파일만 안다."""
from __future__ import annotations

import re

from baso.model import Building, ItemStat, Snapshot

_MISSED = re.compile(r"\((\d+), (\d+)\) 의원: .*?환자 (\d+)명을 놓침")


def _daily(economy: dict) -> dict:
    return ((economy.get("reports") or {}).get("daily") or {})


def snapshot_from(status: dict, economy: dict | None) -> Snapshot:
    company = status.get("company")
    daily = _daily(economy or {})
    stats = daily.get("shopStats") or {}
    missed: dict[tuple[int, int], int] = {}
    for note in daily.get("notes") or []:
        m = _MISSED.search(note)
        if m:
            missed[(int(m[1]), int(m[2]))] = int(m[3])
    buildings = []
    for b in (economy or {}).get("buildings") or []:
        crew = b.get("crew") or {}
        xy = (b["x"], b["y"])
        shop = stats.get(f"{b['x']},{b['y']}") or {}
        buildings.append(Building(
            id=b["id"], type=b["type"], x=b["x"], y=b["y"], size=b.get("size", ""),
            crew_min=crew.get("min", 0), crew_max=crew.get("max", 0), crew_target=crew.get("target", 0),
            crew_actual=crew.get("actual", 0), wage_level=float(crew.get("wageLevel", 1)),
            auto_buy=b.get("autoBuy"), item_count=len(b.get("items") or []),
            cap_limited_items=sum(1 for st in shop.values() if st.get("limitedBy") == "cap"),
            missed_patients=missed.get(xy, 0),
            ramp_days_left=int((b.get("ramp") or {}).get("daysLeft") or 0),
            items=tuple(
                ItemStat(i["item"], float(i.get("price") or 0), int((shop.get(i["item"]) or {}).get("demand") or 0),
                         int((shop.get(i["item"]) or {}).get("cap") or 0), int((shop.get(i["item"]) or {}).get("sold") or 0),
                         (shop.get(i["item"]) or {}).get("limitedBy") or "")
                for i in b.get("items") or []),
            format=b.get("format") or "",
            wage_per_head=float((b.get("crew") or {}).get("wagePerHead") or 0),
            recipe=b.get("recipe") or "", auto_sell=b.get("autoSell"),
        ))
    return Snapshot(
        season_id=status["season"]["id"],
        day_index=status["gameDate"]["dayIndex"],
        company_id=company["id"] if company else None,
        cash=float(company["cash"]) if company else 0,
        ap_left=int(status.get("actionPoints", {}).get("left", 0)) if company else 0,
        buildings=tuple(buildings),
    )


def net_30d_from(finance: dict) -> dict[tuple[int, int], float]:
    """get_facility_finance {period: 30d} → {(x, y): 최근 30일 순이익}."""
    return {(f["x"], f["y"]): float(f.get("periodProfit") or 0) for f in (finance or {}).get("facilities") or []}
