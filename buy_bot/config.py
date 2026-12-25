"""buy_bot 환경변수 로드 + 검증.

copymoney의 .env는 실전 KIS 키용. buy_bot은 KIS_PAPER_* 접두사로
모의계좌 전용 키를 격리 로드. GH Actions에선 Secrets로 주입.
"""

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).parent.parent / ".env")
except ImportError:
    pass  # GH runner에선 dotenv 없이도 Secrets로 들어옴


# ── KIS 모의계좌 (buy_bot 전용) ─────────────────────────
KIS_APP_KEY           = os.getenv("KIS_PAPER_APP_KEY")
KIS_APP_SECRET        = os.getenv("KIS_PAPER_APP_SECRET")
KIS_ACCOUNT_NO        = os.getenv("KIS_PAPER_ACCOUNT_NO")
KIS_ACCOUNT_PROD_CODE = os.getenv("KIS_PAPER_ACCOUNT_PROD_CODE", "01")
KIS_BASE_URL          = "https://openapivts.koreainvestment.com:29443"
TRADE_MODE            = "paper"  # 하드코딩 — 실전 전환 금지

# ── Telegram ─────────────────────────────────────────
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID   = os.getenv("TELEGRAM_CHAT_ID")

# ── BOT 파라미터 ────────────────────────────────
# 2026-11-27: 5종목 → 10종목 확대 (놓친 홈런 분석 결과 반영).
# 지난 한달 만석으로 못 매수한 신호 40건 중 홈런 12건 (안랩 +67%, 지니언스 +65% 등).
# 10종목 분산으로 홈런 캐치 확률 2배 ↑, 종목당 금액은 500만원.
BOT_ENABLED            = os.getenv("BOT_ENABLED", "true").lower() == "true"
BOT_CAPITAL            = int(os.getenv("BOT_CAPITAL", "50000000"))
BOT_PER_POSITION       = int(os.getenv("BOT_PER_POSITION", "5000000"))    # 종목당 500만원
BOT_MAX_POSITIONS      = int(os.getenv("BOT_MAX_POSITIONS", "10"))        # 최대 10종목
BOT_MAX_DAILY_ORDERS   = int(os.getenv("BOT_MAX_DAILY_ORDERS", "10"))     # 하루 매수 상한 (글로벌)

# 2026-12-21: regime별 세분화 상한. "꼭지 몰빵" 방지.
# 12/10 사례: 🔥 과열인데 5건 매수 → 익일 하락 → 2건 손절.
BOT_MAX_DAILY_BY_REGIME = {
    "bear": 1,         # 🔴 폭락장 — 보수적
    "correction": 2,   # 🟠 조정
    "neutral": 3,      # 🟡 혼조
    "bull": 3,         # 🟢 강세
    "overheated": 1,   # 🔥 과열 — 가장 신중 (꼭지 매수 방지)
    "unknown": 3,
}
BOT_LIMIT_PRICE_MARGIN = float(os.getenv("BOT_LIMIT_PRICE_MARGIN", "1.002"))
BOT_MIN_GRADE          = int(os.getenv("BOT_MIN_GRADE", "3"))
# 주봉 5선 이격도 상한 (%): 이보다 멀면 과열로 간주해 매수 스킵.
# 데이터 분석(2026-10-22): 20-30% 구간 승률 40% / 5일 -7.85%, HT로보틱스 35.8% 급락 사례.
# 2026-12-26 재분석: 10일 기준 10-20% 구간 홈런(+20%)율 5% 로 유의미 → 상한 유지.
BOT_MAX_WEEKLY_GAP_PCT = float(os.getenv("BOT_MAX_WEEKLY_GAP_PCT", "20.0"))

# 저항선까지 최소 거리 (%): 미만이면 상승 여력 없다고 보고 매수 스킵.
# 12/23 포스코퓨처엠 손절 (-7.3%) 케이스: 매수 시점 저항선 2.88% 였음.
BOT_MIN_RESISTANCE_DIST_PCT = float(os.getenv("BOT_MIN_RESISTANCE_DIST_PCT", "3.0"))
# 지수 regime 필터 사용 여부. 기본 ON.
# 🔴 약세 → 매수 전면 중단
# 🟡 혼조 → 🏆 Best 4/4 만 매수
# 🟢 강세 → 평상시 (BOT_MIN_GRADE 적용)
BOT_USE_REGIME_FILTER = os.getenv("BOT_USE_REGIME_FILTER", "true").lower() == "true"

# 매도 로직 (Phase 2, 2026-11-27 추가)
# 자동 손절: 평가손 이 % 이하면 시장가 전량 매도. 익절은 수동 (모바일)
BOT_SELL_ENABLED       = os.getenv("BOT_SELL_ENABLED", "true").lower() == "true"
BOT_STOP_LOSS_PCT      = float(os.getenv("BOT_STOP_LOSS_PCT", "7.0"))
# 매수 금지 시각 (HH:MM). 장 마감 전 N분부터 매수 스킵. 매도는 계속 돎.
BOT_BUY_CUTOFF_HHMM    = os.getenv("BOT_BUY_CUTOFF_HHMM", "15:00")

# 분할 매도 제안 (2026-12-22 추가, Phase 2b).
# 수익률 BOT_SPLIT_SELL_PCT % 돌파 시 BOT_SPLIT_SELL_RATIO 만큼 매도 제안 Telegram 발송.
# 자동 매도 X — 사용자 수동 매도. 포지션당 1회만 발송 (orders.split_sell_suggested_at).
BOT_SPLIT_SELL_ENABLED = os.getenv("BOT_SPLIT_SELL_ENABLED", "true").lower() == "true"
BOT_SPLIT_SELL_PCT     = float(os.getenv("BOT_SPLIT_SELL_PCT", "20.0"))
BOT_SPLIT_SELL_RATIO   = float(os.getenv("BOT_SPLIT_SELL_RATIO", "0.5"))

# ── 경로 (same-repo 접근) ────────────────────────────
REPO_ROOT          = Path(__file__).parent.parent
SIGNALS_DB_PATH    = str(REPO_ROOT / "data" / "signals.db")
ORDERS_DB_PATH     = Path(__file__).parent / "data" / "orders.db"
MANUAL_SELLS_PATH  = Path(__file__).parent / "manual_sells.txt"
MORNING_STATE_PATH = Path(__file__).parent / "data" / "morning_sent.txt"


def validate() -> None:
    """필수 env + signals.db 존재 체크. 봇 시작 시 반드시 호출."""
    missing = []
    for name, val in [
        ("KIS_PAPER_APP_KEY",    KIS_APP_KEY),
        ("KIS_PAPER_APP_SECRET", KIS_APP_SECRET),
        ("KIS_PAPER_ACCOUNT_NO", KIS_ACCOUNT_NO),
    ]:
        if not val:
            missing.append(name)
    if missing:
        raise RuntimeError(f"환경변수 미설정: {missing}")
    if not Path(SIGNALS_DB_PATH).exists():
        raise RuntimeError(f"signals.db 없음: {SIGNALS_DB_PATH}")
