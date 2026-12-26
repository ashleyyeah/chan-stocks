"""Alpaca Market Data v2 REST adapter."""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pandas as pd

from chan_stocks.data.base import (
    LiveBar,
    MarketDataProvider,
    StoredTimeframe,
    normalize_ohlcv_df,
)


class AlpacaDataProvider(MarketDataProvider):
    """Fetches historical 1Day/1Hour bars and live snapshot bar from Alpaca v2 API."""

    name = "alpaca"

    def __init__(
        self,
        api_key: str,
        secret_key: str,
        base_url: str = "https://data.alpaca.markets",
        feed: str = "iex",
        timeout: float = 30.0,
    ) -> None:
        if not api_key or not secret_key:
            raise ValueError("Alpaca API key and secret key are required.")
        self.base_url = base_url.rstrip("/")
        self.feed = feed
        self.timeout = timeout
        self._headers = {
            "APCA-API-KEY-ID": api_key,
            "APCA-API-SECRET-KEY": secret_key,
        }

    def fetch_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        start_utc = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
        params: dict[str, str | int] = {
            "timeframe": timeframe,
            "start": start_utc.isoformat().replace("+00:00", "Z"),
            "limit": 10000,
            "adjustment": "split",
            "feed": self.feed,
        }
        if end is not None:
            end_utc = end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc)
            params["end"] = end_utc.isoformat().replace("+00:00", "Z")

        url = f"{self.base_url}/v2/stocks/{symbol.upper()}/bars"
        rows: list[dict] = []

        with httpx.Client(headers=self._headers, timeout=self.timeout) as client:
            next_token: str | None = None
            while True:
                req_params = dict(params)
                if next_token:
                    req_params["page_token"] = next_token
                resp = client.get(url, params=req_params)
                resp.raise_for_status()
                payload = resp.json()
                bars = payload.get("bars") or []
                rows.extend(bars)
                next_token = payload.get("next_page_token")
                if not next_token:
                    break

        if not rows:
            return normalize_ohlcv_df(pd.DataFrame())

        df = pd.DataFrame(
            {
                "open": [b["o"] for b in rows],
                "high": [b["h"] for b in rows],
                "low": [b["l"] for b in rows],
                "close": [b["c"] for b in rows],
                "volume": [b["v"] for b in rows],
            },
            index=pd.to_datetime([b["t"] for b in rows], utc=True),
        )
        return normalize_ohlcv_df(df)

    def fetch_live_bar(self, symbol: str) -> LiveBar | None:
        url = f"{self.base_url}/v2/stocks/{symbol.upper()}/snapshot"
        with httpx.Client(headers=self._headers, timeout=self.timeout) as client:
            resp = client.get(url, params={"feed": self.feed})
            if resp.status_code != 200:
                return None
            payload = resp.json()

        daily = payload.get("dailyBar")
        if not daily:
            return None
        latest_trade = payload.get("latestTrade") or {}
        close_price = float(latest_trade.get("p") or daily["c"])
        ts_raw = latest_trade.get("t") or daily["t"]
        return LiveBar(
            timestamp=pd.Timestamp(ts_raw, tz="UTC") if pd.Timestamp(ts_raw).tzinfo is None else pd.Timestamp(ts_raw).tz_convert("UTC"),
            open=float(daily["o"]),
            high=max(float(daily["h"]), close_price),
            low=min(float(daily["l"]), close_price),
            close=close_price,
            volume=float(daily["v"]),
        )
