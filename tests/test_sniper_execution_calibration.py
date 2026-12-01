from scripts.sniper_execution_calibration import build_report, curve_quote


def test_curve_quote_reports_size_dependent_impact_and_fees():
    row = {
        "virtual_sol_reserves_raw": 100_000_000_000,
        "virtual_token_reserves_raw": 1_000_000_000_000_000,
        "fee_bps": 100,
        "creator_fee_bps": 50,
    }
    small = curve_quote(row, 0.25, 100)
    large = curve_quote(row, 5.0, 100)
    assert small is not None and large is not None
    assert large["buy_curve_impact_pct"] > small["buy_curve_impact_pct"]
    assert large["creator_fee_bps"] == 50
    assert large["immediate_round_trip_loss_pct"] < 0


def test_report_preserves_launches_without_first30_tape_and_latency():
    launches = [{"mint": "A", "quote_mint": "SOL"}, {"mint": "B", "quote_mint": "SOL"}]
    tape = [{
        "mint": "A", "t_plus": 30, "side": "buy", "quote_mint": "SOL",
        "signature": "sig", "virtual_sol_reserves_raw": 10_000_000_000,
        "virtual_token_reserves_raw": 100_000_000_000,
    }]
    transactions = [
        {"observed_at_epoch": 10.0, "feed_latency_seconds": 0.1},
        {"observed_at_epoch": 10.5, "feed_latency_seconds": 0.2},
    ]
    report = build_report(launches, tape, transactions, [
        {"status": "connected", "gap_seconds": 2.0},
        {"status": "disconnected"},
    ], sol_usd=100)
    assert report["launch_count"] == 2
    assert report["first30"]["launches_with_tape_reaching_30s"] == 1
    assert report["first30"]["launches_without_observed_trade_to_30s"] == 1
    assert report["latency"]["feed_latency_p90_seconds"] == 0.19
    assert report["latency"]["reconnect_gap_total_seconds"] == 2.0
