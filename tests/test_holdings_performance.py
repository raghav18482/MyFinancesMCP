"""``get_holdings_performance``: ranking, partial failures, retry, and staying off the event loop.

Run directly (``python tests/test_holdings_performance.py``) or under pytest.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from _security_harness import run_all  # noqa: E402

import mcp_server  # noqa: E402
from services import broker_service  # noqa: E402


def _holding(symbol, token, exchange="NSE"):
    return {"tradingsymbol": symbol, "symboltoken": token, "exchange": exchange, "quantity": 5}


def _candles(*closes):
    return {"status": True, "data": [[f"2026-01-{i + 1:02d}T00:00:00+05:30", c, c, c, c, 100]
                                     for i, c in enumerate(closes)]}


class _Broker:
    """Replies per token; a list is consumed one reply per call, exceptions are raised."""

    def __init__(self, holdings, replies=None):
        self.holdings, self.replies = holdings, replies or {}
        self.requests, self.threads = [], set()

    def get_holdings(self):
        return self.holdings

    def get_candle_data(self, params):
        self.requests.append(params)
        self.threads.add(threading.get_ident())
        reply = self.replies[params["symboltoken"]].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _call(broker, **args):
    """Run the registered tool against ``broker`` without real waits."""
    saved = mcp_server._require_client, broker_service._CANDLE_DELAY_SEC, broker_service._RATE_LIMIT_RETRY_DELAY_SEC
    mcp_server._require_client = lambda ctx=None: broker
    broker_service._CANDLE_DELAY_SEC = broker_service._RATE_LIMIT_RETRY_DELAY_SEC = 0
    try:
        content, _ = asyncio.run(mcp_server.mcp.call_tool("get_holdings_performance", args))
        return content[0].text
    finally:
        (mcp_server._require_client, broker_service._CANDLE_DELAY_SEC,
         broker_service._RATE_LIMIT_RETRY_DELAY_SEC) = saved


def test_ranks_worst_first_and_reports_failures():
    limited = Exception("Access denied because of exceeding access rate")
    broker = _Broker(
        {"status": True, "data": [_holding("UP-EQ", "1"), _holding("DOWN", "2", "BSE"),
                                  _holding("NEW-EQ", "3"), _holding("GONE-EQ", "4")]},
        {"1": [limited, _candles(100, 105, 110)], "2": [_candles(200, 150)],
         "3": [_candles(50)], "4": [{"status": False, "message": "Invalid token"}]},
    )
    text = _call(broker, days=30)
    assert text.index("DOWN") < text.index("UP-EQ") < text.index("No result for:"), text
    assert "-25.00%" in text and "+10.00%" in text, text
    assert "NEW-EQ: not enough price history" in text and "GONE-EQ: Invalid token" in text, text
    assert [r["symboltoken"] for r in broker.requests] == ["1", "1", "2", "3", "4"]
    assert broker.requests[2]["exchange"] == "BSE"
    assert threading.get_ident() not in broker.threads, "broker calls ran on the event loop"
    print("ok  holdings rank worst first, a rate limit is retried, failures are listed, loop stays free")


def test_empty_portfolio_and_broker_error_read_differently():
    assert _call(_Broker({"status": True, "data": []})) == "No holdings found in your portfolio."
    assert _call(_Broker({"status": False, "message": "Session expired"})) == "API Error: Session expired"
    print("ok  an empty portfolio is not confused with a broker error")


if __name__ == "__main__":
    run_all(dict(globals()))
