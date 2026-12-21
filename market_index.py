"""코스닥 지수 regime 판단.

지수 흐름에 따라 매수 정책을 조정하기 위한 모듈.

Regime:
  🟢 강세 (bull):  지수 > 20MA + 20MA 상향  → 평상시 매수
  🟡 혼조 (neutral): 지수 ≈ 20MA (±1%) 또는 20MA 횡보 → 신중 (🏆만)
  🔴 약세 (bear):  지수 < 20MA (-1% 이상) 또는 20MA 하향  → 매수 중단
"""

import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# KIS 지수 조회 TR_ID (일별)
TR_INDEX_DAILY = "FHKUP03500100"
INDEX_KOSDAQ = "1001"
INDEX_KOSPI = "0001"


def get_index_closes(api, index_code: str = INDEX_KOSDAQ, n: int = 30) -> List[float]:
    """지수 종가 n개 반환 (오래된 순)."""
    from datetime import datetime, timedelta
    fetch_days = n * 2 + 20  # 거래일 기준 넉넉히
    end_dt = datetime.now().strftime("%Y%m%d")
    start_dt = (datetime.now() - timedelta(days=fetch_days)).strftime("%Y%m%d")

    path = "/uapi/domestic-stock/v1/quotations/inquire-index-daily-price"
    params = {
        "fid_cond_mrkt_div_code": "U",
        "fid_input_iscd": index_code,
        "fid_input_date_1": start_dt,
        "fid_input_date_2": end_dt,
        "fid_period_div_code": "D",
        "fid_org_adj_prc": "0",
    }
    try:
        result = api._get(path, TR_INDEX_DAILY, params)
    except Exception as e:
        logger.warning(f"[market_index] 지수 조회 실패: {e}")
        return []

    rows = result.get("output2") or []
    closes = []
    for row in rows:
        try:
            closes.append(float(row.get("bstp_nmix_prpr", 0)))
        except (TypeError, ValueError):
            pass
    closes.reverse()  # 오래된 순
    return closes[-n:]


def _sma(xs: List[float], period: int) -> Optional[float]:
    if len(xs) < period:
        return None
    return sum(xs[-period:]) / period


def classify_regime(closes: List[float], name: str = "지수") -> Dict:
    """
    종가 리스트로 regime 판단.

    Returns:
        {
            "code": "bull" | "neutral" | "bear",
            "label": "🟢 강세" | "🟡 혼조" | "🔴 약세",
            "comment": str,              # Telegram 발송용 짧은 코멘트
            "current": float | None,     # 현재가
            "sma_20": float | None,
            "sma_5": float | None,
            "gap_vs_20ma": float | None, # (current - sma20) / sma20 * 100
            "trend_20ma": float | None,  # 20MA 모멘텀 (오늘 - 5일전) / 5일전 * 100
            "allow_buy": bool,
            "min_grade": int,            # 매수 최소 티어 (3=🥇이상, 4=🏆만, 99=금지)
        }
    """
    if not closes or len(closes) < 25:
        return {
            "code": "unknown", "label": "❓ 데이터 부족",
            "comment": "지수 데이터 부족으로 판단 불가 — 평상시로 처리.",
            "current": None, "sma_20": None, "sma_5": None,
            "gap_vs_20ma": None, "trend_20ma": None,
            "allow_buy": True, "min_grade": 3,
        }

    current = closes[-1]
    sma_20 = _sma(closes, 20)
    sma_5 = _sma(closes, 5)
    gap = (current - sma_20) / sma_20 * 100
    # 20MA 모멘텀 (오늘 20MA vs 5거래일 전 20MA)
    sma_20_now = _sma(closes[-20:], 20)
    sma_20_past = _sma(closes[-25:-5], 20)
    trend = (sma_20_now - sma_20_past) / sma_20_past * 100 if sma_20_past else 0.0

    # 분류 — 5단계 (bull / overheated / neutral / correction / bear)
    # 매트릭스 (2026-12-21, X2 — 과열 regime 추가):
    #   🔴 bear       (gap ≤ -10% 또는 모멘텀 ≤ -5%)   → 🏆만 (심각 폭락장)
    #   🟠 correction (gap -5~-1% 또는 모멘텀 -3~-1%)  → 🏆만 (조정장)
    #   🟡 neutral    (방향 불명 — 애매)                 → 🥇 이상 (반등 초기 포착)
    #   🟢 bull       (gap +1~+4% + 모멘텀 상향)       → 🥇 이상 (평상시)
    #   🔥 overheated (gap ≥ +4% + 모멘텀 상향)        → 🏆만 (과열 피크, 조정 임박) ★
    if gap <= -10.0 or trend <= -5.0:
        code = "bear"
        label = "🔴 약세"
        comment = (f"{name} {current:,.1f} ({gap:+.2f}% vs 20MA, 20MA {trend:+.2f}%). "
                   f"⚠️ 심각한 폭락장. 🏆 Best 4/4 만 매수 허용, 보유 포지션 손절 검토.")
        allow_buy = True
        min_grade = 4  # 🏆만
    elif gap <= -1.0 or trend <= -1.0:
        code = "correction"
        label = "🟠 조정"
        comment = (f"{name} {current:,.1f} ({gap:+.2f}% vs 20MA, 20MA {trend:+.2f}%). "
                   f"하락 중이지만 매수 기회 있음. 🏆 Best 4/4 만 매수 (안전).")
        allow_buy = True
        min_grade = 4  # 🏆만
    elif gap >= 4.0 and trend > 0:
        code = "overheated"
        label = "🔥 과열"
        comment = (f"{name} {current:,.1f} ({gap:+.2f}% vs 20MA — 과열 피크). "
                   f"조정 임박 가능성. 🏆 Best 4/4 만 매수 (과열 추격 자제).")
        allow_buy = True
        min_grade = 4  # 🏆만
    elif gap >= 1.0 and trend > 0:
        code = "bull"
        label = "🟢 강세"
        comment = (f"{name} {current:,.1f} (+{gap:.2f}% vs 20MA), 20MA 상향 중. "
                   f"평상시 매수 OK.")
        allow_buy = True
        min_grade = 3
    else:
        code = "neutral"
        label = "🟡 혼조"
        comment = (f"{name} {current:,.1f} ({gap:+.2f}% vs 20MA, 20MA {trend:+.2f}%). "
                   f"방향성 애매 — 반등 초기일 수도. 🥇 이상 매수 허용 (완화).")
        allow_buy = True
        min_grade = 3  # 🥇 이상

    return {
        "code": code, "label": label, "comment": comment,
        "current": current, "sma_20": sma_20, "sma_5": sma_5,
        "gap_vs_20ma": gap, "trend_20ma": trend,
        "allow_buy": allow_buy, "min_grade": min_grade,
    }


# 더 보수적인 쪽을 overall 로 채택. 숫자 클수록 보수적.
# overheated 는 bull 보다 조심스러움 (과열), 하지만 correction/bear 보다는 덜 심각.
_SEVERITY = {"bull": 0, "overheated": 1, "neutral": 2, "correction": 3, "bear": 4, "unknown": 0}


def get_market_regime(api) -> Dict:
    """코스피 + 코스닥 둘 다 조회해서 더 보수적인 쪽을 overall regime 으로.

    Returns:
        {
            ...regime 필드들 (더 나쁜 쪽 복사)...
            "kospi": {regime dict},
            "kosdaq": {regime dict},
        }
    """
    kospi_closes = get_index_closes(api, INDEX_KOSPI, n=30)
    kosdaq_closes = get_index_closes(api, INDEX_KOSDAQ, n=30)
    kospi = classify_regime(kospi_closes, "코스피")
    kosdaq = classify_regime(kosdaq_closes, "코스닥")

    # 더 심각한 쪽 선택 (severity 큰 쪽)
    if _SEVERITY.get(kospi["code"], 0) >= _SEVERITY.get(kosdaq["code"], 0):
        worse = kospi
        worse_name = "코스피"
    else:
        worse = kosdaq
        worse_name = "코스닥"

    # overall regime 은 더 나쁜 쪽을 기준으로, 코멘트에 두 지수 상태 모두 표시
    overall = dict(worse)
    # min_grade 는 양쪽 중 더 엄격한 값 (max) 채택 — 과열 보호 로직
    # 예: 코스피 neutral(min_grade=3) + 코스닥 overheated(min_grade=4) → 과열 쪽 min_grade=4 사용
    overall["min_grade"] = max(kospi.get("min_grade", 0), kosdaq.get("min_grade", 0))
    overall["allow_buy"] = kospi.get("allow_buy", True) and kosdaq.get("allow_buy", True)
    overall["comment"] = (
        f"코스피 {kospi['label']} ({kospi.get('gap_vs_20ma', 0):+.1f}% vs 20MA) / "
        f"코스닥 {kosdaq['label']} ({kosdaq.get('gap_vs_20ma', 0):+.1f}% vs 20MA)\n"
        f"→ 보수적 기준({worse_name}): {worse['comment']}"
    )
    overall["kospi"] = kospi
    overall["kosdaq"] = kosdaq
    overall["worse_name"] = worse_name
    return overall
