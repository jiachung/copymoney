"""copymoney의 signals.db 리더 + 티어 등급 계산.

grade 로직은 copymoney/stock_screener.py의 _grade_signal과 동일.
"""

import re
import sqlite3
from datetime import date
from typing import Any

_WEEKLY_GAP_RE = re.compile(r'봉_5선위_(-?\d+\.?\d*)%')


def _grade(s: dict) -> int:
    """🏆 Best 4/4 = 4, 🥇 3/4 = 3, 그 이하는 2/1/0."""
    score = 0
    if s.get("signal_strength") == 4:
        score += 1
    pv5 = s.get("price_vs_5d")
    if pv5 is not None and 2 <= pv5 < 5:
        score += 1
    pvw = s.get("price_vs_vwap")
    if pvw is not None and 1 <= pvw < 3:
        score += 1
    rp = s.get("risk_pct")
    if rp is not None and 3 <= rp < 5:
        score += 1
    return score


def parse_weekly_gap(weekly_signal: str | None) -> float | None:
    """'봉_5선위_35.8%' → 35.8. 파싱 실패시 None."""
    if not weekly_signal:
        return None
    m = _WEEKLY_GAP_RE.search(weekly_signal)
    return float(m.group(1)) if m else None


def load_candidates(db_path: str, today: str | None = None,
                    min_grade: int = 3,
                    max_weekly_gap_pct: float | None = None,
                    min_resistance_dist_pct: float | None = None,
                    ) -> list[dict[str, Any]]:
    """오늘 신호 중 grade >= min_grade만 반환. 티어 → 강도 순 정렬.

    today: YYYY-MM-DD (None이면 로컬 오늘).
    각 종목은 당일 가장 최신 run_at 신호 하나만 선택 (여러 번 재발사된 경우).
    max_weekly_gap_pct: 주봉 5선 이격도 상한 (%). 초과하면 제외.
    min_resistance_dist_pct: 저항선까지 최소 거리 (%). 미만이면 제외
                             (상승 여력 없이 저항선 근접 매수 방지).
    둘 다 None 이면 체크 안 함.
    """
    if today is None:
        today = date.today().isoformat()

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT * FROM signals "
        "WHERE substr(run_at, 1, 10) = ? "
        "ORDER BY id",
        (today,),
    ).fetchall()
    con.close()

    # 종목별 최신 신호 하나만 (같은 날 재발사 처리)
    latest: dict[str, dict] = {}
    for r in rows:
        s = dict(r)
        latest[s["code"]] = s  # ORDER BY id → 뒤가 최신

    graded = []
    for s in latest.values():
        s["grade"] = _grade(s)
        s["weekly_gap_pct"] = parse_weekly_gap(s.get("weekly_signal"))
        graded.append(s)

    def _ok(s: dict) -> bool:
        if s["grade"] < min_grade:
            return False
        if max_weekly_gap_pct is not None:
            w = s["weekly_gap_pct"]
            if w is not None and w > max_weekly_gap_pct:
                return False
        if min_resistance_dist_pct is not None:
            rd = s.get("resistance_dist")
            if rd is not None and rd < min_resistance_dist_pct:
                return False
        # 2026-12-03: 골든크로스 "임박" 신호는 매수 대상 X (알림/관찰만)
        if "임박" in (s.get("daily_signal") or ""):
            return False
        return True

    passed = [s for s in graded if _ok(s)]
    passed.sort(key=lambda s: (s["grade"], s.get("signal_strength") or 0), reverse=True)
    return passed
