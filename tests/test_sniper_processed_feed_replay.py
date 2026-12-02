import json

from scripts.sniper_processed_feed_replay import replay


def _write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


def test_processed_feed_replay_uses_receive_time_and_excludes_stale_transactions(tmp_path):
    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    summaries = [
        {
            "signature": "fresh",
            "mint": "M1",
            "slot": 10,
            "timestamp": 1000,
            "t_plus": 2,
            "feed_received_at_epoch": 1000.5,
            "feed_latency_seconds": 0.5,
            "observation_sequence": 1,
            "buyer_count": 1,
            "buyer_wallets": ["buyer"],
            "first_buyer_wallet": "buyer",
            "buy_sol": 0.1,
            "sell_sol": 0.0,
            "net_buy_sol": 0.1,
            "creator_buy": False,
            "creator_sell": False,
            "first_event_price_sol": 1e-8,
            "final_price_sol": 1e-8,
        },
        {
            "signature": "stale",
            "mint": "M2",
            "slot": 11,
            "timestamp": 990,
            "t_plus": 2,
            "feed_received_at_epoch": 1001.0,
            "feed_latency_seconds": 11.0,
            "observation_sequence": 2,
            "buyer_count": 1,
            "buyer_wallets": ["buyer2"],
            "first_buyer_wallet": "buyer2",
            "buy_sol": 0.1,
            "sell_sol": 0.0,
            "net_buy_sol": 0.1,
            "creator_buy": False,
            "creator_sell": False,
            "first_event_price_sol": 1e-8,
            "final_price_sol": 1e-8,
        },
    ]
    _write_jsonl(data / "sniper_transactions_sniper.jsonl", summaries)
    _write_jsonl(
        data / "sniper_canonical_events_sniper.jsonl",
        [
            {
                "signature": signature,
                "event_index": 0,
                "event_type": "create",
                "payload": {"mint": mint, "timestamp": timestamp},
            }
            for signature, mint, timestamp in (
                ("fresh", "M1", 1000),
                ("stale", "M2", 990),
            )
        ],
    )

    result = replay(str(data), str(report))

    assert result["candidate_transactions"] == 1
    assert result["replayed_transactions"] == 1
    assert result["skipped"]["stale_or_future_processed_feed"] == 1
    assert (report / "four_lane_processed_feed_replay.json").is_file()
    assert set(result["lanes"]) == {"A", "B", "C", "D"}
