from scripts.sniper_report import four_lane_summary, format_rate


def test_four_lane_summary_uses_authoritative_wallet_fills():
    status = {
        "four_lane_observer_at_shutdown": {
            "sequence": 12,
            "applied_transactions": 10,
            "duplicate_transactions": 1,
            "conflicts": 0,
            "stale_transaction_skips": 3,
            "lanes": {
                "A": {
                    "closed_trades": 2,
                    "realized_pnl": 0.25,
                    "fills": [
                        {"side": "buy", "status": "filled"},
                        {"side": "sell", "status": "filled", "pnl_quote": 0.5},
                        {"side": "buy", "status": "filled"},
                        {"side": "sell", "status": "filled", "pnl_quote": -0.25},
                    ],
                }
            },
        }
    }
    result = four_lane_summary(status)
    assert result["sequence"] == 12
    assert result["applied_transactions"] == 10
    assert result["stale_transaction_skips"] == 3
    assert result["lanes"]["A"]["closed_trades"] == 2
    assert result["lanes"]["A"]["wins"] == 1
    assert result["lanes"]["A"]["losses"] == 1
    assert result["lanes"]["A"]["net_pnl_sol"] == 0.25
    assert result["lanes"]["A"]["profit_factor"] == 2.0
    assert result["lanes"]["B"]["closed_trades"] == 0


def test_four_lane_summary_handles_missing_status_and_empty_lanes():
    result = four_lane_summary({})
    assert set(result["lanes"]) == set("ABCD")
    assert result["lanes"]["A"]["win_rate"] is None
    assert result["lanes"]["A"]["net_pnl_sol"] == 0.0
    assert format_rate(None) == "n/a"
