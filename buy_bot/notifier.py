"""buy_bot 전용 텔레그램 알림 — [매수봇] prefix."""

import requests

from buy_bot.config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID


_PREFIX = "[매수봇]"


def _send(message: str, html: bool = False) -> None:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print(f"[Telegram 미설정] {message}")
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message}
        if html:
            payload["parse_mode"] = "HTML"
        requests.post(url, json=payload, timeout=10)
    except Exception as e:
        print(f"[Telegram 전송 실패] {e}\n메시지: {message}")


def notify(message: str) -> None:
    _send(f"{_PREFIX} {message}")


def notify_html(message: str) -> None:
    """HTML parse_mode 로 전송 (<b>, <code> 등 렌더링). 메시지에 raw < > & 있으면
    Telegram 파서 에러 — 순수 HTML 포맷 메시지에만 사용."""
    _send(f"{_PREFIX} {message}", html=True)
