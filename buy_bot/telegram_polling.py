"""Telegram 봇에서 매도 명령 수신 → orders.db 반영.

사용자가 밖에 있을 때 텔레그램으로 매도 기록 가능.

명령 포맷:
  /sold <code> <price> [shares]     — 코드 + 가격 + (옵션) 수량
  /sold 068270 216000               — 전량 매도 (수량 자동)
  /sold 068270 216000 51            — 51주 매도 (일부분)
  /sold 셀트리온 216000              — 종목명으로도 가능 (DB에서 code 찾음)

매 buy_bot 실행 시작 시 호출. offset 저장으로 중복 처리 방지.
"""

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

logger = logging.getLogger(__name__)
OFFSET_FILE_NAME = "telegram_offset.json"


def _offset_path(orders_db: Path) -> Path:
    return orders_db.parent / OFFSET_FILE_NAME


def _load_offset(orders_db: Path) -> int:
    f = _offset_path(orders_db)
    if not f.exists():
        return 0
    try:
        return int(json.loads(f.read_text()).get("offset", 0))
    except Exception:
        return 0


def _save_offset(orders_db: Path, offset: int) -> None:
    f = _offset_path(orders_db)
    f.write_text(json.dumps({"offset": offset}))


def _find_code(orders_db: Path, code_or_name: str) -> Optional[tuple[str, str]]:
    """6자리 숫자면 코드, 아니면 orders.db 에서 name LIKE 매칭."""
    if code_or_name.isdigit() and len(code_or_name) == 6:
        con = sqlite3.connect(orders_db)
        row = con.execute(
            "SELECT code, name FROM orders WHERE code = ? LIMIT 1", (code_or_name,)
        ).fetchone()
        con.close()
        return (row[0], row[1]) if row else (code_or_name, code_or_name)

    con = sqlite3.connect(orders_db)
    row = con.execute(
        "SELECT code, name FROM orders WHERE name LIKE ? AND sold_at IS NULL "
        "AND status = 'SUBMITTED' ORDER BY submitted_at LIMIT 1",
        (f"%{code_or_name}%",)
    ).fetchone()
    con.close()
    return (row[0], row[1]) if row else None


def _parse_sold_command(text: str) -> Optional[dict]:
    """'/sold 068270 216000 51' → {code, price, shares}.
    실패 시 None."""
    parts = text.strip().split()
    if len(parts) < 3:
        return None
    cmd = parts[0].lower()
    if cmd not in ("/sold", "/sell", "매도"):
        return None
    try:
        price = int(parts[2].replace(",", ""))
        shares = int(parts[3].replace(",", "")) if len(parts) >= 4 else None
    except ValueError:
        return None
    return {"code_or_name": parts[1], "price": price, "shares": shares}


def _apply_sell(orders_db: Path, code: str, price: int,
                shares: Optional[int], note: str) -> Optional[dict]:
    """orders.db 의 미매도 포지션에 매도 적용. 성공 시 결과 dict 반환."""
    con = sqlite3.connect(orders_db)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute(
            "SELECT id, name, order_price, order_shares FROM orders "
            "WHERE code = ? AND status = 'SUBMITTED' AND sold_at IS NULL "
            "ORDER BY submitted_at LIMIT 1", (code,)
        ).fetchone()
        if not row:
            return None
        entry = row["order_price"]
        held = row["order_shares"]
        sold_shares = shares if shares else held
        if sold_shares > held:
            sold_shares = held
        sold_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        con.execute(
            "UPDATE orders SET sold_at = ?, sold_price = ?, sold_shares = ?, "
            "       sold_reason = ? WHERE id = ?",
            (sold_at, price, sold_shares, note[:200], row["id"])
        )
        con.commit()
        return {
            "name": row["name"], "code": code, "entry": entry,
            "shares": sold_shares, "price": price,
            "pnl": (price - entry) * sold_shares,
            "ret_pct": (price - entry) / entry * 100,
            "sold_at": sold_at,
        }
    finally:
        con.close()


def _reply(bot_token: str, chat_id: str, text: str) -> None:
    try:
        requests.post(
            f"https://api.telegram.org/bot{bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"},
            timeout=10,
        )
    except Exception as e:
        logger.warning(f"[tg-poll] reply 실패: {e}")


def poll_sell_commands(bot_token: str, chat_id: str, orders_db: Path) -> int:
    """getUpdates 로 새 메시지 수신 → /sold 명령 처리.
    Returns: 처리된 매도 건수."""
    if not bot_token:
        return 0

    offset = _load_offset(orders_db)
    try:
        r = requests.get(
            f"https://api.telegram.org/bot{bot_token}/getUpdates",
            params={"offset": offset + 1 if offset else 0, "timeout": 5,
                    "allowed_updates": json.dumps(["message"])},
            timeout=15,
        )
        updates = r.json().get("result", [])
    except Exception as e:
        logger.warning(f"[tg-poll] getUpdates 실패: {e}")
        return 0

    processed = 0
    last_id = offset
    for u in updates:
        uid = u.get("update_id", 0)
        if uid > last_id:
            last_id = uid
        msg = u.get("message") or {}
        if str(msg.get("chat", {}).get("id")) != str(chat_id):
            continue  # 다른 채팅 무시
        text = msg.get("text", "")
        parsed = _parse_sold_command(text)
        if not parsed:
            continue

        resolved = _find_code(orders_db, parsed["code_or_name"])
        if not resolved:
            _reply(bot_token, chat_id,
                   f"❌ 종목 '{parsed['code_or_name']}' 못 찾음.\n"
                   f"보유 중인 종목인지 확인하세요.")
            continue

        code, name = resolved
        result = _apply_sell(orders_db, code, parsed["price"],
                             parsed["shares"], f"텔레그램 {text[:100]}")
        if not result:
            # 이미 매도 완료된 포지션이면 중복 명령(offset 유실로 인한 재처리 포함)
            # 이므로 조용히 skip. "매칭 안됨" 알림 노이즈 방지.
            con = sqlite3.connect(orders_db)
            already_sold = con.execute(
                "SELECT 1 FROM orders WHERE code = ? AND sold_at IS NOT NULL LIMIT 1",
                (code,)
            ).fetchone()
            con.close()
            if already_sold:
                logger.info(f"[tg-poll] 중복 /sold 무시 (이미 매도됨): {code}")
                continue
            _reply(bot_token, chat_id,
                   f"❌ {name}({code}) 매칭 안됨 (이미 매도됐거나 미보유)")
            continue

        processed += 1
        msg = (f"✅ <b>매도 기록 완료</b>\n"
               f"📌 {result['name']} ({result['code']})\n"
               f"  매수 {result['entry']:,}원 → 매도 {result['price']:,}원\n"
               f"  수량 {result['shares']}주\n"
               f"  손익 <b>{result['pnl']:+,}원</b> ({result['ret_pct']:+.2f}%)\n"
               f"  시각 {result['sold_at']}")
        _reply(bot_token, chat_id, msg)
        logger.info(f"[tg-poll] 매도 반영: {name} @ {result['price']} ({result['ret_pct']:+.2f}%)")

    if last_id > offset:
        _save_offset(orders_db, last_id)
    return processed
