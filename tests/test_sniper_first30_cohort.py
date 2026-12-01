from scripts.sniper_first30_cohort import build_first30_cohort


def test_first30_cohort_keeps_every_launch_and_limits_tape_to_first_30_seconds():
    launches = [
        {"mint": "A", "creator": "creator-a", "symbol": "AAA", "slot": 1},
        {"mint": "B", "creator": "creator-b", "symbol": "BBB", "slot": 2},
    ]
    tape = [
        {"mint": "A", "t_plus": 1, "side": "buy", "trader": "wallet-1",
         "price_sol": 1.0, "sol_amount_raw": 1_000_000_000, "slot": 1},
        {"mint": "A", "t_plus": 29, "side": "sell", "trader": "wallet-2",
         "price_sol": 1.2, "sol_amount_raw": 500_000_000, "slot": 2},
        {"mint": "A", "t_plus": 31, "side": "buy", "trader": "wallet-late",
         "price_sol": 9.0, "sol_amount_raw": 9_000_000_000, "slot": 3},
    ]

    report = build_first30_cohort(launches, tape)

    assert report["launch_count"] == 2
    assert report["coins_with_first30_events"] == 1
    assert report["coins_with_no_trade_events_in_first30"] == 1
    assert report["coins_without_trade_at_or_after_30s"] == 2
    assert report["coins_without_trade_evidence_to_30s"] == 2
    assert report["coins_with_tape_trade_at_or_after_30s"] == 0
    coin_a = next(x for x in report["coins"] if x["mint"] == "A")
    coin_b = next(x for x in report["coins"] if x["mint"] == "B")
    assert coin_a["first30_event_count"] == 2
    assert coin_a["first30_unique_buyers"] == 1
    assert coin_a["first30_unique_sellers"] == 1
    assert abs(coin_a["first30_return"] - 0.2) < 1e-9
    assert coin_b["first30_event_count"] == 0
    assert "wallet-1" in {x["wallet"] for x in report["wallet_cohorts"]}


def test_first30_cohort_marks_trade_evidence_at_30_seconds():
    report = build_first30_cohort(
        [{"mint": "A", "creator": "creator-a"}],
        [{"mint": "A", "t_plus": 30, "side": "buy", "trader": "wallet-1",
          "price_sol": 2.0, "sol_amount_raw": 100_000_000}],
    )
    assert report["coins_with_tape_trade_at_or_after_30s"] == 1
    assert report["coins_without_trade_at_or_after_30s"] == 0
    assert report["coins_with_no_trade_events_in_first30"] == 0
    assert report["coins"][0]["first30_tape_reached_30s"] is True
