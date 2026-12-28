"""Unit tests for HybridDataProvider and build_data_provider wiring."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from chan_stocks.config import EnvSettings
from chan_stocks.data import (
    AlpacaDataProvider,
    HybridDataProvider,
    YFinanceDataProvider,
    build_data_provider,
)
from chan_stocks.data.base import LiveBar


def make_df() -> pd.DataFrame:
    idx = pd.DatetimeIndex(
        ["2024-01-02", "2024-01-03"], tz="UTC", name="timestamp"
    )
    return pd.DataFrame(
        {
            "open": [1.0, 2.0],
            "high": [3.0, 4.0],
            "low": [0.5, 1.5],
            "close": [2.5, 3.5],
            "volume": [100.0, 200.0],
        },
        index=idx,
    )


class FakeProvider:
    """Configurable stub MarketDataProvider; no network calls."""

    name = "fake"

    def __init__(
        self,
        bars=None,
        raise_on_bars: Exception | None = None,
        live_bar=None,
        raise_on_live: Exception | None = None,
    ) -> None:
        self._bars = bars if bars is not None else make_df()
        self._raise_on_bars = raise_on_bars
        self._live_bar = live_bar
        self._raise_on_live = raise_on_live
        self.calls: list[tuple] = []

    def fetch_bars(self, symbol, timeframe, start, end=None):
        self.calls.append(("bars", symbol, timeframe, start, end))
        if self._raise_on_bars is not None:
            raise self._raise_on_bars
        return self._bars

    def fetch_live_bar(self, symbol):
        self.calls.append(("live", symbol))
        if self._raise_on_live is not None:
            raise self._raise_on_live
        return self._live_bar


def make_live_bar() -> LiveBar:
    return LiveBar(
        timestamp=pd.Timestamp("2024-01-03 15:00", tz="UTC"),
        open=1.0,
        high=2.0,
        low=0.5,
        close=1.5,
        volume=10.0,
    )


START = datetime(2024, 1, 1, tzinfo=timezone.utc)


class TestFetchBarsDaily:
    def test_1day_routes_to_yfinance_first(self):
        yf = FakeProvider()
        alpaca = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Day", START)

        assert len(df) == 2
        assert yf.calls[0][1:3] == ("AAPL", "1Day")
        assert alpaca.calls == []

    def test_1day_falls_back_to_alpaca_on_error(self):
        yf = FakeProvider(raise_on_bars=RuntimeError("boom"))
        alpaca = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Day", START)

        assert len(df) == 2
        assert alpaca.calls[0][1:3] == ("AAPL", "1Day")

    def test_1day_falls_back_to_alpaca_on_empty(self):
        yf = FakeProvider(bars=pd.DataFrame())
        alpaca = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Day", START)

        assert len(df) == 2
        assert len(alpaca.calls) == 1

    def test_1day_returns_empty_when_both_fail(self):
        yf = FakeProvider(raise_on_bars=RuntimeError("boom"))
        alpaca = FakeProvider(raise_on_bars=RuntimeError("down"))
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Day", START)

        assert isinstance(df, pd.DataFrame)
        assert df.empty
        assert list(df.columns) == ["open", "high", "low", "close", "volume"]


class TestFetchBarsHourly:
    def test_1hour_routes_to_alpaca_first(self):
        yf = FakeProvider()
        alpaca = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Hour", START)

        assert len(df) == 2
        assert alpaca.calls[0][1:3] == ("AAPL", "1Hour")
        assert yf.calls == []

    def test_1hour_falls_back_to_yfinance_on_error(self):
        alpaca = FakeProvider(raise_on_bars=RuntimeError("boom"))
        yf = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("^GSPC", "1Hour", START)

        assert len(df) == 2
        assert yf.calls[0][1:3] == ("^GSPC", "1Hour")

    def test_1hour_falls_back_to_yfinance_on_empty(self):
        alpaca = FakeProvider(bars=pd.DataFrame())
        yf = FakeProvider()
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("^GSPC", "1Hour", START)

        assert len(df) == 2
        assert len(yf.calls) == 1

    def test_1hour_returns_empty_when_both_fail(self):
        alpaca = FakeProvider(raise_on_bars=RuntimeError("boom"))
        yf = FakeProvider(bars=pd.DataFrame())
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        df = provider.fetch_bars("AAPL", "1Hour", START)

        assert df.empty


class TestFetchLiveBar:
    def test_live_routes_to_alpaca_first(self):
        bar = make_live_bar()
        alpaca = FakeProvider(live_bar=bar)
        yf = FakeProvider(live_bar=None)
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        result = provider.fetch_live_bar("AAPL")

        assert result is bar
        assert alpaca.calls == [("live", "AAPL")]
        assert yf.calls == []

    def test_live_falls_back_to_yfinance_on_none(self):
        bar = make_live_bar()
        alpaca = FakeProvider(live_bar=None)
        yf = FakeProvider(live_bar=bar)
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        result = provider.fetch_live_bar("AAPL")

        assert result is bar
        assert yf.calls == [("live", "AAPL")]

    def test_live_falls_back_to_yfinance_on_error(self):
        bar = make_live_bar()
        alpaca = FakeProvider(raise_on_live=RuntimeError("boom"))
        yf = FakeProvider(live_bar=bar)
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        assert provider.fetch_live_bar("AAPL") is bar

    def test_live_returns_none_when_both_fail(self):
        alpaca = FakeProvider(raise_on_live=RuntimeError("boom"))
        yf = FakeProvider(raise_on_live=RuntimeError("down"))
        provider = HybridDataProvider(alpaca=alpaca, yfinance=yf)

        assert provider.fetch_live_bar("AAPL") is None


class TestBuildDataProvider:
    def test_auto_with_keys_returns_hybrid(self):
        env = EnvSettings(
            data_provider="auto", alpaca_api_key="key", alpaca_secret_key="secret"
        )
        provider = build_data_provider(env)

        assert isinstance(provider, HybridDataProvider)
        assert isinstance(provider.alpaca, AlpacaDataProvider)
        assert isinstance(provider.yfinance, YFinanceDataProvider)
        assert provider.name == "hybrid"

    def test_auto_without_keys_returns_yfinance(self):
        env = EnvSettings(data_provider="auto", alpaca_api_key="", alpaca_secret_key="")
        assert isinstance(build_data_provider(env), YFinanceDataProvider)

    def test_auto_with_only_api_key_returns_yfinance(self):
        env = EnvSettings(data_provider="auto", alpaca_api_key="key", alpaca_secret_key="")
        assert isinstance(build_data_provider(env), YFinanceDataProvider)

    def test_hybrid_explicit_returns_hybrid(self):
        env = EnvSettings(
            data_provider="hybrid", alpaca_api_key="key", alpaca_secret_key="secret"
        )
        assert isinstance(build_data_provider(env), HybridDataProvider)

    def test_alpaca_explicit_returns_alpaca(self):
        env = EnvSettings(
            data_provider="alpaca", alpaca_api_key="key", alpaca_secret_key="secret"
        )
        assert isinstance(build_data_provider(env), AlpacaDataProvider)

    def test_yfinance_explicit_returns_yfinance(self):
        env = EnvSettings(data_provider="yfinance")
        assert isinstance(build_data_provider(env), YFinanceDataProvider)