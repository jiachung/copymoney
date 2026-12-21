"""분할 매도 제안 — +X% 돌파 시 N% 매도 권장 Telegram 발송.

자동 매도 X. 포지션당 1회만 발송 (orders.split_sell_suggested_at 로 중복 방지).
사용자는 Telegram /sold CODE 가격 수량 로 수동 반영.
"""

import logging
from datetime import datetime

from buy_bot.kis_client import get_current_price_info
from buy_bot.storage import active_positions, mark_split_sell_suggested

logger = logging.getLogger(__name__)


def check_and_notify(cfg, notify_fn) -> int:
    """보유 포지션 순회 → 수익률 ≥ 임계값 & 아직 미제안 포지션에 Telegram 발송.
    Returns: 발송 건수."""
    if not cfg.BOT_SPLIT_SELL_ENABLED:
        return 0

    positions = active_positions(cfg.ORDERS_DB_PATH)
    if not positions:
        return 0

    threshold = cfg.BOT_SPLIT_SELL_PCT
    ratio = cfg.BOT_SPLIT_SELL_RATIO
    sent = 0

    for pos in positions:
        if pos.get("split_sell_suggested_at"):
            continue  # 이미 제안함

        code = pos["code"]; name = pos["name"]
        entry = pos["entry"]; shares = pos["shares"]
        try:
            info = get_current_price_info(code)
            cur = float(info["current"])
        except Exception as e:
            logger.warning(f"[split-sell] {code} 현재가 조회 실패: {e}")
            continue

        ret_pct = (cur - entry) / entry * 100
        if ret_pct < threshold:
            continue

        sell_shares = max(1, round(shares * ratio))
        remain_shares = shares - sell_shares
        pnl_if_sold = int((cur - entry) * sell_shares)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        msg = (
            f"💰 <b>[분할 매도 제안]</b> {now}\n\n"
            f"📌 <b>{name}</b> ({code})\n"
            f"  현재 {cur:,.0f}원 <b>({ret_pct:+.1f}%)</b>\n"
            f"  매수가 {entry:,}원 × {shares}주\n"
            f"  [규칙] +{threshold:.0f}% 돌파 → {int(ratio*100)}% 매도 권장\n\n"
            f"✂️ <b>{sell_shares}주 매도</b> (잔여 {remain_shares}주)\n"
            f"  예상 실현손익: <b>{pnl_if_sold:+,}원</b>\n\n"
            f"반영: <code>/sold {code} {int(cur)} {sell_shares}</code>"
        )
        try:
            notify_fn(msg)
            mark_split_sell_suggested(cfg.ORDERS_DB_PATH, pos["id"], now)
            sent += 1
            logger.info(f"[split-sell] 제안 발송: {code} {name} {ret_pct:+.1f}%")
        except Exception as e:
            logger.warning(f"[split-sell] {code} 발송 실패: {e}")

    return sent
