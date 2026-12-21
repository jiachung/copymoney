"""Google Sheets 동기화 (Apps Script Web App 엔드포인트에 POST).

- 미전송 (synced_at IS NULL) 행만 전송 후 synced_at 업데이트
- signals, performance 각각 batching (500행 단위)
- 환경변수 SHEETS_WEBHOOK_URL 없으면 조용히 스킵
"""

import logging
import sqlite3
from datetime import datetime
from typing import List

import requests

logger = logging.getLogger(__name__)

BATCH_SIZE = 500
TIMEOUT_SEC = 30

SIGNAL_FIELDS = [
    "run_at", "code", "name", "current_price", "signal_strength",
    "weekly_signal", "weekly_5d",
    "daily_signal", "daily_5d", "daily_20d", "price_vs_5d",
    "vwap_30min", "price_vs_vwap",
    "resistance", "support", "resistance_dist", "support_dist",
    "stop_loss", "risk_pct",
]

PERF_FIELDS = [
    "code", "signal_date", "entry_price", "signal_strength",
    "horizon_days", "exit_date", "exit_price", "return_pct", "computed_at",
]

# 숫자로 변환되면 안 되는 텍스트 필드 (코드/날짜) — Sheets 에 보낼 때 "'" prefix 로 강제 텍스트
TEXT_FIELDS = {"code", "signal_date", "exit_date"}


def _coerce_value(field: str, value):
    """숫자 변환 방지가 필요한 필드는 "'" prefix 로 강제 텍스트화."""
    if value is None:
        return ""
    if field in TEXT_FIELDS:
        return "'" + str(value)
    return value


def _ensure_synced_column(conn: sqlite3.Connection, table: str):
    """synced_at 컬럼 없으면 추가 (idempotent)."""
    cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    if "synced_at" not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN synced_at TEXT")
        conn.commit()
        logger.info(f"[sheets] {table}.synced_at 컬럼 추가")


def _post_batch(webhook_url: str, sheet_name: str, rows: List[list]) -> int:
    """한 배치 전송. 실패 시 예외."""
    resp = requests.post(
        webhook_url,
        json={"sheet": sheet_name, "rows": rows},
        timeout=TIMEOUT_SEC,
    )
    resp.raise_for_status()
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Sheets 응답 실패: {result}")
    return result.get("appended", len(rows))


def _sync_table(conn: sqlite3.Connection, webhook_url: str,
                sheet_name: str, pk: str, fields: List[str]) -> int:
    _ensure_synced_column(conn, sheet_name)
    cur = conn.execute(
        f"SELECT {pk}, {', '.join(fields)} FROM {sheet_name} "
        f"WHERE synced_at IS NULL ORDER BY {pk}"
    )
    all_rows = cur.fetchall()
    if not all_rows:
        logger.info(f"[sheets] {sheet_name}: 신규 행 없음")
        return 0

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    total_sent = 0
    for i in range(0, len(all_rows), BATCH_SIZE):
        batch = all_rows[i:i + BATCH_SIZE]
        ids = [r[0] for r in batch]
        payload_rows = [
            [_coerce_value(fields[j], r[j + 1]) for j in range(len(fields))]
            for r in batch
        ]
        try:
            n = _post_batch(webhook_url, sheet_name, payload_rows)
            total_sent += n
        except Exception as e:
            logger.error(f"[sheets] {sheet_name} 배치 전송 실패: {e}")
            raise
        # 성공한 배치만 synced 마킹
        conn.executemany(
            f"UPDATE {sheet_name} SET synced_at = ? WHERE {pk} = ?",
            [(now, i_) for i_ in ids],
        )
        conn.commit()

    logger.info(f"[sheets] {sheet_name} {total_sent}건 동기화 완료")
    return total_sent


def sync_all(db_path: str, webhook_url: str) -> dict:
    """signals + performance 둘 다 동기화."""
    if not webhook_url:
        return {"skipped": "webhook URL 없음"}

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return {
            "signals": _sync_table(conn, webhook_url, "signals", "id", SIGNAL_FIELDS),
            "performance": _sync_table(conn, webhook_url, "performance", "rowid", PERF_FIELDS),
        }
    finally:
        conn.close()


# ── orders 시트: 전체 replace 모드 ─────────────────────────────────────
# orders 는 매수 insert 후 sold_at/sold_price 가 UPDATE 되므로 synced_at
# 증분 패턴을 못 씀. 매번 통째로 전송해 "replace" 모드로 덮어쓴다.
# Apps Script 쪽에 mode=="replace" 처리 로직 필요 (README 참조).
ORDER_FIELDS = [
    ("submitted_at",  "매수일시"),
    ("code",          "코드"),
    ("name",          "종목명"),
    ("status",        "상태"),
    ("order_price",   "매수가"),
    ("order_shares",  "수량"),
    ("buy_cost",      "매수금액"),
    ("stop_loss",     "손절선"),
    ("resistance",    "저항선"),
    ("sold_at",       "매도일시"),
    ("sold_price",    "매도가"),
    ("sold_shares",   "매도수량"),
    ("sold_reason",   "매도사유"),
    ("return_pct",    "수익률(%)"),
    ("pnl",           "손익(원)"),
    ("holding_days",  "보유일수"),
    ("signal_run_at", "신호일시"),
    ("kis_order_no",  "KIS주문번호"),
    ("error_msg",     "에러"),
]
ORDER_TEXT_FIELDS = {"code", "submitted_at", "sold_at", "signal_run_at", "kis_order_no"}


def _enrich_order(d: dict) -> dict:
    """계산 필드(수익률, 손익, 보유일수, 매수금액) 추가."""
    entry = d.get("order_price")
    shares = d.get("order_shares")
    sold = d.get("sold_price")
    sold_sh = d.get("sold_shares") or shares

    d["buy_cost"] = (entry or 0) * (shares or 0) if entry and shares else ""

    if entry and sold:
        d["return_pct"] = round((sold - entry) / entry * 100, 2)
        d["pnl"] = (sold - entry) * (sold_sh or 0)
    else:
        d["return_pct"] = ""
        d["pnl"] = ""

    sub = (d.get("submitted_at") or "")[:10]
    end = (d.get("sold_at") or datetime.now().strftime("%Y-%m-%d"))[:10]
    try:
        sub_d = datetime.strptime(sub, "%Y-%m-%d")
        end_d = datetime.strptime(end, "%Y-%m-%d")
        d["holding_days"] = (end_d - sub_d).days
    except Exception:
        d["holding_days"] = ""
    return d


def sync_orders(orders_db_path: str, webhook_url: str) -> dict:
    """orders 테이블 전체를 Sheets 'orders' 탭에 replace 모드로 전송."""
    if not webhook_url:
        return {"skipped": "webhook URL 없음"}

    conn = sqlite3.connect(orders_db_path)
    conn.row_factory = sqlite3.Row
    try:
        raw = conn.execute("SELECT * FROM orders ORDER BY submitted_at").fetchall()
    finally:
        conn.close()

    rows = []
    for r in raw:
        d = _enrich_order(dict(r))
        row = []
        for field, _label in ORDER_FIELDS:
            v = d.get(field)
            if v is None:
                row.append("")
            elif field in ORDER_TEXT_FIELDS:
                row.append("'" + str(v))
            else:
                row.append(v)
        rows.append(row)

    # Apps Script 는 HEADERS 를 서버에서 보유 + action 파라미터로 분기.
    # 'replace' 는 헤더 아래 전체 삭제 후 rows 를 append.
    resp = requests.post(
        webhook_url,
        json={"sheet": "orders", "rows": rows, "action": "replace"},
        timeout=TIMEOUT_SEC,
    )
    resp.raise_for_status()
    result = resp.json()
    if not result.get("ok"):
        raise RuntimeError(f"Sheets 응답 실패: {result}")

    logger.info(f"[sheets] orders {len(rows)}건 replace 동기화 완료")
    return {"orders_replaced": len(rows)}
