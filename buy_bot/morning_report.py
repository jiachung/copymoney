"""매일 아침 보유 현황 요약 (10:00 run 시작 시).

포맷:
📊 보유 현황 (YYYY-MM-DD HH:MM)
📉 지수: 🔥 과열 (코스피 +X.X% / 코스닥 +X.X%)
💡 가이드: ...
━━━━━━━━━━
종목 | 수익률 | 현재가 (매수가) | 저항/손절까지 거리
...
━━━━━━━━━━
📈 미실현 평가손익 | 예수금 | 총자산
"""

import logging
from datetime import datetime
from pathlib import Path

from buy_bot.kis_client import get_current_price_info

logger = logging.getLogger(__name__)

# 가이드 (regime별)
GUIDE = {
    "bear":       "🚨 폭락장 - 신규 매수 중단, 보유 손절선 근접 종목 수동 매도 검토",
    "correction": "⚠️ 조정 중 - 🏆만 신규 매수, 수익권 분할 매도 권장",
    "neutral":    "⚡ 방향 불명 - 🥇 이상 신규 매수 가능, 매도는 신중히",
    "bull":       "✅ 강세장 - 신규 매수 OK, 수익권 홀드 선호",
    "overheated": "🔥 과열 피크 - 🏆만 매수 (추격 자제), 수익권 분할 매도 적극",
    "unknown":    "ℹ️ 지수 정보 부족",
}


def _get_live_price(code: str) -> int:
    """현재가 반환. 실패 시 0."""
    try:
        info = get_current_price_info(code)
        return int(info["current"])
    except Exception:
        return 0


def build_morning_report(positions: list[dict], regime: dict | None,
                         cash: float | None = None) -> str:
    """보유 현황 리포트 생성. HTML (Telegram parse_mode='HTML')."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"📊 <b>보유 현황</b> ({now})"]

    # 지수 상태
    if regime:
        lines.append(f"📉 지수: {regime.get('overall_label', '?')} "
                     f"(코스피 {regime.get('kospi_gap', 0):+.1f}% / "
                     f"코스닥 {regime.get('kosdaq_gap', 0):+.1f}%)")
        guide = GUIDE.get(regime.get("overall_code", "unknown"), "")
        lines.append(f"💡 {guide}")
    lines.append("━" * 15)

    # 보유 종목
    if not positions:
        lines.append("<i>보유 종목 없음</i>")
    else:
        total_cost = 0; total_eval = 0
        for pos in positions:
            code = pos["code"]
            entry = pos["entry"]
            shares = pos["shares"]
            cur = _get_live_price(code)
            if not cur:
                lines.append(f"  <b>{pos['name']}</b> ({code}) - 조회실패")
                continue
            cost = entry * shares
            val = cur * shares
            pnl = val - cost
            ret = pnl / cost * 100
            total_cost += cost; total_eval += val

            # 손절선 (entry * 0.93) 까지 거리
            stop = int(entry * 0.93)
            stop_gap = (cur - stop) / cur * 100  # 양수: 손절선까지 여유
            stop_marker = "⚠️" if stop_gap < 2 else ""

            buy_date = pos.get("submitted_at", "")[:10] if pos.get("submitted_at") else ""

            ret_mark = "🚀" if ret > 10 else "📈" if ret > 0 else "📉"
            stop_text = f" {stop_marker} 손절선까지 -{stop_gap:.1f}%" if stop_marker else ""
            lines.append(
                f"{ret_mark} <b>{pos['name']}</b> ({code}) <b>{ret:+.1f}%</b>\n"
                f"   {cur:,}원 (매수 {entry:,}, {buy_date}){stop_text}"
            )

        lines.append("━" * 15)
        if total_cost > 0:
            tpnl = total_eval - total_cost
            tret = tpnl / total_cost * 100
            lines.append(f"📈 보유 평가손익: <b>{tpnl:+,}원 ({tret:+.2f}%)</b>")
        if cash is not None:
            lines.append(f"💵 예수금: {cash:,.0f}원")

    return "\n".join(lines)


def send_morning_report_if_needed(notify_fn, regime: dict | None,
                                  positions: list[dict], cash: float | None,
                                  state_file: Path) -> bool:
    """오늘 처음 실행하는 10:00 run 에서만 발송. state_file에 "YYYY-MM-DD" 기록.
    Returns: 실제 발송 여부."""
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        if state_file.exists():
            last_sent = state_file.read_text().strip()
            if last_sent == today:
                return False  # 오늘 이미 보냄
    except Exception:
        pass

    try:
        msg = build_morning_report(positions, regime, cash)
        notify_fn(msg)
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(today)
        logger.info("[morning] 아침 보유 현황 리포트 발송 완료")
        return True
    except Exception as e:
        logger.warning(f"[morning] 리포트 발송 실패: {e}")
        return False
