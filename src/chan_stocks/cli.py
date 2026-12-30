"""Command-line interface for the Chan-Stocks morning report pipeline."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from chan_stocks.backtest import run_walk_forward_backtest
from chan_stocks.config import load_app_config, load_env_settings
from chan_stocks.data import MarketDataStore, build_data_provider
from chan_stocks.mcp_server import run_mcp_server
from chan_stocks.models import AssetClass
from chan_stocks.pipeline import analyze_ticker, run_morning_report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chan-stocks",
        description="AI-assisted technical analysis & Chan Theory Morning Report pipeline.",
    )
    parser.add_argument(
        "--config",
        default=None,
        metavar="PATH",
        help="Path to a YAML config file (default: config.yaml / config.example.yaml if present).",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- run: full morning report ---
    run_parser = subparsers.add_parser(
        "run",
        help="Run the full morning report for the configured watchlist.",
    )
    run_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip SQLite data sync; analyze cached bars only.",
    )
    run_parser.add_argument(
        "--no-live",
        action="store_true",
        help="Disable the in-memory live (unfinished) bar overlay.",
    )
    run_parser.add_argument(
        "--charts",
        choices=["alerts_only", "all", "none"],
        default=None,
        help="Override chart generation policy (default: config value).",
    )
    run_parser.add_argument(
        "--llm",
        choices=["auto", "openai", "anthropic", "gemini", "template"],
        default=None,
        help="Override the LLM provider used for report synthesis.",
    )
    run_parser.add_argument(
        "--print",
        action="store_true",
        help="Print the Markdown report to stdout.",
    )

    # --- serve: FastAPI backend ---
    serve_parser = subparsers.add_parser(
        "serve",
        help="Start the FastAPI backend server (REST API for the UI).",
    )
    serve_parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Bind host (default: 127.0.0.1).",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Bind port (default: 8000).",
    )
    serve_parser.add_argument(
        "--reload",
        action="store_true",
        help="Enable auto-reload for development.",
    )

    # --- mcp: local MCP server ---
    mcp_parser = subparsers.add_parser(
        "mcp",
        help="Start the local MCP server exposing analysis tools.",
    )
    mcp_parser.add_argument(
        "--transport",
        choices=["stdio", "sse", "streamable-http"],
        default="stdio",
        help="MCP transport (default: stdio).",
    )

    # --- sync: refresh SQLite caches ---
    sync_parser = subparsers.add_parser(
        "sync",
        help="Sync 1Day/1Hour bars for watchlist symbols into SQLite.",
    )
    sync_parser.add_argument(
        "--symbols",
        nargs="+",
        metavar="SYMBOL",
        default=None,
        help="Symbols to sync (default: all watchlist symbols).",
    )

    # --- backtest: walk-forward historical backtest ---
    backtest_parser = subparsers.add_parser(
        "backtest",
        help="Run the zero-lookahead walk-forward backtest for one symbol.",
    )
    backtest_parser.add_argument("symbol", metavar="SYMBOL", help="Ticker symbol to backtest.")
    backtest_parser.add_argument(
        "--step",
        type=int,
        default=5,
        help="Walk-forward evaluation step in bars (default: 5).",
    )
    backtest_parser.add_argument(
        "--warmup",
        type=int,
        default=260,
        help="Warmup bars skipped before the first evaluation point (default: 260).",
    )
    backtest_parser.add_argument(
        "--sgov-yield",
        type=float,
        default=0.04,
        dest="sgov_yield",
        help="Annual SGOV cash yield used for the defensive sleeve (default: 0.04).",
    )
    backtest_parser.add_argument(
        "--start",
        default=None,
        metavar="YYYY-MM-DD",
        dest="start",
        help="Optional window start date (Day 0); earlier bars stay as warmup context.",
    )
    backtest_parser.add_argument(
        "--end",
        default=None,
        metavar="YYYY-MM-DD",
        dest="end",
        help="Optional window end date; later bars are never seen (default: latest bar).",
    )
    backtest_parser.add_argument(
        "--initial",
        type=float,
        default=100_000,
        dest="initial_capital",
        help="Initial capital in dollars (default: 100000).",
    )
    backtest_parser.add_argument(
        "--dca",
        type=float,
        default=0.0,
        dest="contribution_amount",
        help="Paycheck contribution amount in dollars per period (default: 0 = lump sum).",
    )
    backtest_parser.add_argument(
        "--freq",
        choices=["none", "weekly", "biweekly", "monthly"],
        default="none",
        help="Contribution frequency for paycheck DCA mode (default: none).",
    )
    backtest_parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print the full BacktestReport as JSON.",
    )

    # --- send-scheduled-reports: per-user scheduled email job ---
    sched_parser = subparsers.add_parser(
        "send-scheduled-reports",
        help="Generate and email Morning Reports for every enabled user subscription.",
    )
    sched_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip SQLite data sync; analyze cached bars only.",
    )
    sched_parser.add_argument(
        "--dry-run",
        action="store_true",
        dest="dry_run",
        help="Generate and save reports but do not send any emails.",
    )

    # --- create-invite: admin registration invite code ---
    invite_parser = subparsers.add_parser(
        "create-invite",
        help="Create a self-registration invite code and print it.",
    )
    invite_parser.add_argument(
        "--max-uses",
        type=int,
        default=1,
        dest="max_uses",
        help="Number of registrations the invite allows (default: 1).",
    )
    invite_parser.add_argument(
        "--days",
        type=int,
        default=7,
        help="Days until the invite expires (default: 7).",
    )

    # --- analyze: single ticker ---
    analyze_parser = subparsers.add_parser(
        "analyze",
        help="Analyze a single symbol and print a summary or JSON.",
    )
    analyze_parser.add_argument("symbol", metavar="SYMBOL", help="Ticker symbol to analyze.")
    analyze_parser.add_argument(
        "--asset-class",
        choices=["core_etf", "individual_stock", "cash_etf"],
        default=None,
        help="Asset class override (default: watchlist entry, else individual_stock).",
    )
    analyze_parser.add_argument(
        "--no-sync",
        action="store_true",
        help="Skip SQLite data sync for this symbol.",
    )
    analyze_parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print the full analysis as JSON.",
    )
    analyze_parser.add_argument(
        "--chart",
        action="store_true",
        help="Force chart PNG generation for this symbol.",
    )

    return parser


def _cmd_run(args: argparse.Namespace, config_path: str | None) -> int:
    config = load_app_config(config_path)
    env = load_env_settings()

    if args.no_live:
        config.data.include_live_bar = False
    if args.charts is not None:
        config.reporting.generate_charts_for = args.charts
    if args.llm is not None:
        env = env.model_copy(update={"llm_provider": args.llm})

    result = run_morning_report(config, env, sync=not args.no_sync)

    if args.print:
        print(result["markdown"])
    print(f"Report saved to: {result['report_path']}")
    print(f"HTML report:     {result['html_path']}")
    print(f"JSON snapshot:   {result['json_path']}")
    print(f"Report provider: {result['provider_used']}")
    return 0


def _cmd_sync(args: argparse.Namespace, config_path: str | None) -> int:
    config = load_app_config(config_path)
    env = load_env_settings()

    store = MarketDataStore(config.data.db_path)
    provider = build_data_provider(env)

    if args.symbols:
        symbols = [s.upper() for s in args.symbols]
    else:
        symbols = [item.symbol for item in config.watchlist]

    for symbol in symbols:
        counts = store.sync_symbol(
            symbol,
            provider,
            daily_history_years=config.data.daily_history_years,
            hourly_history_days=config.data.hourly_history_days,
        )
        print(
            f"{symbol}: {counts.get('1Day', 0)} daily bars, "
            f"{counts.get('1Hour', 0)} hourly bars upserted"
        )
    return 0


def _cmd_backtest(args: argparse.Namespace, config_path: str | None) -> int:
    config = load_app_config(config_path)

    symbol = args.symbol.upper()
    store = MarketDataStore(config.data.db_path)
    daily_df = store.load_bars(symbol, "1Day")
    if daily_df.empty:
        print(
            f"Error: no cached 1Day bars for {symbol}. Run `chan-stocks sync --symbols {symbol}` first.",
            file=sys.stderr,
        )
        return 1

    report = run_walk_forward_backtest(
        daily_df,
        symbol,
        step_days=args.step,
        warmup_bars=args.warmup,
        sgov_annual_yield=args.sgov_yield,
        initial_capital=args.initial_capital,
        contribution_amount=args.contribution_amount,
        contribution_freq=args.freq,
        start_date=args.start,
        end_date=args.end,
    )

    if args.as_json:
        print(report.model_dump_json(indent=2))
        return 0

    dca_active = report.contribution_amount > 0 and report.contribution_freq != "none"

    print(f"\n=== Walk-forward backtest: {report.symbol} ({report.start_date} -> {report.end_date}) ===")
    print(
        f"Bars evaluated: {report.bars_evaluated} | step: {report.step_days}d | "
        f"SGOV yield: {report.sgov_annual_yield:.2%}"
    )
    if dca_active:
        print(
            f"Paycheck DCA: ${report.contribution_amount:,.2f} {report.contribution_freq} "
            f"on top of ${report.initial_capital:,.2f} initial capital"
        )

    header = ["Variant", "Return", "CAGR", "MaxDD", "Sharpe", "TimeInMkt", "DefExits", "Whipsaws"]
    if dca_active:
        header += ["Contrib", "Ending", "XIRR"]
    rows = []
    for r in report.results:
        row = [
            r.variant.name,
            f"{r.total_return_pct:+.2f}%",
            f"{r.cagr_pct:+.2f}%",
            f"{r.max_drawdown_pct:.2f}%",
            f"{r.sharpe_ratio:.2f}",
            f"{r.time_in_market_pct:.1f}%",
            str(r.defensive_switches),
            str(r.whipsaw_exits),
        ]
        if dca_active:
            row += [
                f"${r.total_contributed:,.0f}",
                f"${r.ending_value:,.0f}",
                f"{r.xirr_pct:+.2f}%",
            ]
        rows.append(row)
    widths = [
        max(len(header[i]), *(len(row[i]) for row in rows)) if rows else len(header[i])
        for i in range(len(header))
    ]
    line = "  ".join(h.ljust(widths[i]) for i, h in enumerate(header))
    print(line)
    print("  ".join("-" * w for w in widths))
    for row in rows:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))
    return 0


def _cmd_analyze(args: argparse.Namespace, config_path: str | None) -> int:
    config = load_app_config(config_path)
    env = load_env_settings()

    symbol = args.symbol.upper()

    if args.asset_class is not None:
        asset_class: AssetClass = args.asset_class
    else:
        watchlist_entry = next(
            (item for item in config.watchlist if item.symbol.upper() == symbol),
            None,
        )
        asset_class = watchlist_entry.asset_class if watchlist_entry else "individual_stock"

    store = MarketDataStore(config.data.db_path)
    provider = build_data_provider(env)

    if not args.no_sync:
        counts = store.sync_symbol(
            symbol,
            provider,
            daily_history_years=config.data.daily_history_years,
            hourly_history_days=config.data.hourly_history_days,
        )
        print(
            f"Synced {symbol}: {counts.get('1Day', 0)} daily bars, "
            f"{counts.get('1Hour', 0)} hourly bars upserted"
        )

    analysis = analyze_ticker(
        symbol,
        asset_class,
        store,
        provider,
        config,
        generate_chart=True if args.chart else None,
    )

    if args.as_json:
        print(analysis.model_dump_json(indent=2))
        return 0

    # Concise human-readable summary.
    print(f"\n=== {analysis.symbol} [{analysis.asset_class}] as of {analysis.as_of} ===")
    if analysis.has_live_bar:
        print("(live in-memory bar applied)")
    daily = analysis.daily_indicators
    weekly = analysis.weekly_indicators
    print(
        f"Close: {daily.close:.2f} | Weekly close: {weekly.close:.2f} | "
        f"RSI(14): {daily.rsi_14 if daily.rsi_14 is not None else 'n/a'}"
    )
    print(f"Weekly trend: {analysis.weekly_chan.trend_state} | Daily trend: {analysis.daily_chan.trend_state}")
    print(f"Interval nesting: {analysis.interval_nesting.summary}")
    if analysis.weekly_chan.latest_signal:
        sig = analysis.weekly_chan.latest_signal
        print(f"Weekly latest signal: {sig.label} @ {sig.timestamp} ({sig.price:.2f})")
    if analysis.daily_chan.latest_signal:
        sig = analysis.daily_chan.latest_signal
        print(f"Daily latest signal: {sig.label} @ {sig.timestamp} ({sig.price:.2f})")
    pivots = analysis.pivots
    pivot_parts = [
        f"invalidation={pivots.invalidation_level}",
        f"breakdown={pivots.breakdown_level}",
        f"expansion={pivots.zhongshu_expansion_level}",
        f"daily_poc={pivots.daily_poc}",
    ]
    print(f"Pivots: {', '.join(pivot_parts)}")
    directive = analysis.directive
    print(f"Radar status: {directive.radar_status} ({directive.macro_regime})")
    print(f"Strategy action: {directive.strategy_action}")
    if analysis.chart_path:
        print(f"Chart: {analysis.chart_path}")
    return 0


def _cmd_send_scheduled_reports(args: argparse.Namespace, config_path: str | None) -> int:
    """Generate + email Morning Reports for all enabled per-user subscriptions.

    Each subscription is rendered with its owner's saved settings and ChartList,
    persisted to the tenant report store, and emailed to ``sub.recipient_email``
    with a 1-click unsubscribe link appended to the body.
    """
    from chan_stocks.api.server import _apply_settings_to_config
    from chan_stocks.config import WatchlistItem
    from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
    from chan_stocks.db.repository import AppRepository
    from chan_stocks.reporting import send_email_report

    config = load_app_config(config_path)
    env = load_env_settings()

    engine = create_db_engine(env.database_url)
    init_db(engine)
    repo = AppRepository(create_session_factory(engine))

    subscriptions = repo.list_active_subscriptions()
    if not subscriptions:
        print("No active email subscriptions; nothing to send.")
        return 0

    sent = 0
    for sub in subscriptions:
        user = repo.get_user_by_id(sub.user_id)
        if user is None or not user.is_active:
            print(f"Skipping subscription {sub.id}: user missing or inactive.", file=sys.stderr)
            continue

        # Per-tenant analysis config: the owner's saved Chan/portfolio settings...
        report_config = _apply_settings_to_config(config, repo, sub.user_id)
        # ...and their ChartList symbols (asset classes preserved when known).
        chartlist = next(
            (c for c in repo.list_chartlists(sub.user_id) if c.name == sub.chartlist_name),
            None,
        )
        if chartlist is not None:
            asset_class_by_symbol = {
                item.symbol.upper(): item.asset_class for item in config.watchlist
            }
            report_config.watchlist = [
                WatchlistItem(
                    symbol=sym,
                    asset_class=asset_class_by_symbol.get(sym.upper(), "individual_stock"),
                )
                for sym in chartlist.symbols
            ]
        else:
            print(
                f"ChartList {sub.chartlist_name!r} not found for user "
                f"{sub.user_id}; falling back to the default watchlist.",
                file=sys.stderr,
            )

        report_env = env.model_copy(
            update={"llm_provider": "auto" if sub.llm_mode == "auto" else "template"}
        )
        result = run_morning_report(report_config, report_env, sync=not args.no_sync)
        payload = result["payload"]
        report_date = (payload.as_of or payload.generated_at)[:10]

        html_file = Path(result["html_path"])
        html_text = html_file.read_text(encoding="utf-8") if html_file.is_file() else ""
        repo.save_report(
            sub.user_id,
            report_date=report_date,
            chartlist_name=sub.chartlist_name,
            provider_used=result["provider_used"],
            markdown=result["markdown"],
            html=html_text,
            payload=payload.model_dump(),
        )

        # 1-click unsubscribe link (public token endpoint on the API).
        unsubscribe_url = (
            f"{env.frontend_base_url.rstrip('/')}/api/subscriptions/unsubscribe/"
            f"{sub.unsubscribe_token}"
        )
        markdown = (
            result["markdown"]
            + f"\n\n---\n\n[Unsubscribe from these morning reports]({unsubscribe_url})\n"
        )
        html_body = html_text
        if html_body:
            link = f'<p><a href="{unsubscribe_url}">Unsubscribe from these morning reports</a></p>'
            if "</body>" in html_body:
                html_body = html_body.replace("</body>", f"{link}</body>", 1)
            else:
                html_body += link

        if args.dry_run:
            print(
                f"[dry-run] Would email {sub.recipient_email}: "
                f"{sub.chartlist_name} report ({result['provider_used']})"
            )
            continue

        email_env = env.model_copy(update={"smtp_to": sub.recipient_email})
        ok = send_email_report(
            f"Chan-Stocks Morning Report {report_date}",
            markdown,
            email_env,
            html_body=html_body or None,
        )
        if ok:
            sent += 1
        print(f"{'Sent' if ok else 'FAILED'} report for {sub.recipient_email} ({sub.chartlist_name})")

    if args.dry_run:
        print(f"Dry run complete: {len(subscriptions)} subscription(s) processed, no emails sent.")
    else:
        print(f"Sent {sent} of {len(subscriptions)} scheduled report email(s).")
    return 0


def _cmd_create_invite(args: argparse.Namespace) -> int:
    """Create an invite code directly in the application database (admin bootstrap)."""
    from chan_stocks.db.engine import create_db_engine, create_session_factory, init_db
    from chan_stocks.db.repository import AppRepository

    env = load_env_settings()
    engine = create_db_engine(env.database_url)
    init_db(engine)
    repo = AppRepository(create_session_factory(engine))

    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=args.days)
        if args.days is not None
        else None
    )
    invite = repo.create_invite(None, max_uses=args.max_uses, expires_at=expires_at)
    print(invite.code)
    return 0


def _cmd_serve(args: argparse.Namespace, config_path: str | None) -> int:
    import uvicorn

    from chan_stocks.api import create_app

    if args.reload:
        # Import-string form so the reloader can watch the source tree.
        uvicorn.run(
            "chan_stocks.api.server:app",
            host=args.host,
            port=args.port,
            reload=True,
            reload_dirs=[str(Path(__file__).resolve().parent)],
        )
    else:
        config = load_app_config(config_path)
        env = load_env_settings()
        uvicorn.run(create_app(config, env), host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point (chan-stocks = chan_stocks.cli:main)."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "run":
            return _cmd_run(args, args.config)
        if args.command == "sync":
            return _cmd_sync(args, args.config)
        if args.command == "analyze":
            return _cmd_analyze(args, args.config)
        if args.command == "backtest":
            return _cmd_backtest(args, args.config)
        if args.command == "serve":
            return _cmd_serve(args, args.config)
        if args.command == "create-invite":
            return _cmd_create_invite(args)
        if args.command == "send-scheduled-reports":
            return _cmd_send_scheduled_reports(args, args.config)
        if args.command == "mcp":
            run_mcp_server(config_path=args.config, transport=args.transport)
            return 0
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI boundary: report cleanly, non-zero exit
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())