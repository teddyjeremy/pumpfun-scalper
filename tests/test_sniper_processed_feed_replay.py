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

    result = replay(str(data), str(report), allow_recovery_fallback=True)

    assert result["candidate_transactions"] == 1
    assert result["replayed_transactions"] == 1
    assert result["replay_provenance"] == "recovery_fallback_counterfactual"
    assert result["skipped"]["stale_or_future_processed_feed"] == 1
    assert (report / "four_lane_processed_feed_replay.json").is_file()
    assert set(result["lanes"]) == {"A", "B", "C", "D"}



def test_lane_tp_sl_use_curve_liquidation_value_not_spot_mark():
    from pumpbot.four_lane_adapters import LaneBAdapter, LaneCAdapter, LaneDAdapter

    factories = (
        lambda: LaneBAdapter(
            stake=0.01, delay_ms=1, take_profit=0.20, stop_loss=0.12,
            max_hold_ms=120_000, gas_quote=0.0001,
        ),
        lambda: LaneCAdapter(
            stake=0.01, delay_ms=1, take_profit=0.20, stop_loss=0.12,
            max_hold_ms=120_000, gas_quote=0.0001,
        ),
        lambda: LaneDAdapter(
            stake=0.01, delay_ms=1, take_profit=0.20, stop_loss=0.12,
            max_hold_ms=120_000, gas_quote=0.0001,
        ),
    )
    for factory in factories:
        lane = factory()
        lane.entries["M"] = {
            "entry_price": 1e-8, "entry_ms": 0, "tokens": 1.0,
            "cost_quote": 0.01, "signature": "entry",
        }
        summary = {
            "mint": "M", "received_ms": 1000, "slot": 2,
            "final_price_sol": 1.5e-8,
            "final_virtual_sol_reserves_raw": 1_000_000_000,
            "final_virtual_token_reserves_raw": 100_000_000,
            "fee_bps": 0, "creator_fee_bps": 0,
        }

        # Spot is +50%, but the executable curve liquidation is negative.
        # No false take-profit should be submitted.
        assert lane(summary) is None

        summary["final_virtual_sol_reserves_raw"] = 400_000_000
        stop = list(lane(summary) or [])
        assert len(stop) == 1
        assert stop[0].trigger == "stop_loss_executable"

        lane.entries["M"]["order_pending"] = None
        summary["final_virtual_sol_reserves_raw"] = 2_000_000_000
        take = list(lane(summary) or [])
        assert len(take) == 1
        assert take[0].trigger == "take_profit_executable"



def test_processed_feed_replay_prefers_exact_processed_event_payloads(tmp_path):
    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    _write_jsonl(
        data / "sniper_launches_sniper.jsonl",
        [{
            "mint": "M1", "created_at": 1000, "creator": "creator",
            "symbol": "M1", "name": "Mint one", "quote_mint": "SOL",
            "create_signature": "create",
        }],
    )
    event = {
        "mint": "M1", "timestamp": 1000, "user": "buyer",
        "is_buy": True, "sol_amount": 600_000_000,
        "token_amount": 100_000_000, "virtual_sol_reserves": 100_000_000_000,
        "virtual_token_reserves": 1_000_000_000_000,
        "fee_bps": 100, "creator_fee_bps": 0,
    }
    _write_jsonl(
        data / "sniper_four_lane_dispatch_sniper.jsonl",
        [{"signature": "processed-sig", "source_mode": "processed_websocket",
          "execution_status": "applied", "dispatch_received_ms": 1000600,
          "observer_sequence": 1, "summaries_processed": 1}],
    )
    _write_jsonl(
        data / "sniper_processed_events_sniper.jsonl",
        [{
            "signature": "processed-sig", "slot": 10,
            "source_received_at_epoch": 1000.5,
            "source_received_ms": 1000500,
            "decision_received_ms": 1000600,
            "source_feed_age_seconds": 0.5,
            "processing_feed_age_seconds": 0.6,
            "eligible_mints": ["M1"],
            "events": [{"kind": "trade", "event": event}],
        }],
    )

    result = replay(str(data), str(report))

    assert result["candidate_transactions"] == 1
    assert result["replayed_transactions"] == 1
    assert result["signal_clock"] == "actual callback processing timestamp"
    assert result["event_payload_source"] == "persisted processed websocket event payloads"
    assert result["signal_diagnostics"]["lane_c_seed_confirmation"]["seed_candidates"] == 1


def test_processed_feed_replay_fails_closed_without_exact_journal(tmp_path):
    import pytest

    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    _write_jsonl(data / "sniper_transactions_sniper.jsonl", [{
        "signature": "recovered", "mint": "M", "slot": 1,
        "feed_received_at_epoch": 1000.5, "feed_latency_seconds": 0.5,
    }])
    _write_jsonl(data / "sniper_canonical_events_sniper.jsonl", [{
        "signature": "recovered", "event_index": 0, "event_type": "trade",
        "payload": {"mint": "M", "timestamp": 1000},
    }])

    with pytest.raises(FileNotFoundError, match="Exact production processed-event journal"):
        replay(str(data), str(report))



def test_processed_feed_replay_ignores_journal_rows_not_applied_by_observer(tmp_path):
    data = tmp_path / "data"
    report = tmp_path / "report"
    data.mkdir()
    (data / "sol_usd_snapshot.json").write_text(
        json.dumps({"sol_usd": 100.0}), encoding="utf-8"
    )
    _write_jsonl(data / "sniper_launches_sniper.jsonl", [{
        "mint": "M", "created_at": 1000, "creator": "creator", "quote_mint": "SOL",
    }])
    payload = {
        "mint": "M", "timestamp": 1000, "user": "buyer", "is_buy": True,
        "sol_amount": 600_000_000, "token_amount": 100_000_000,
        "virtual_sol_reserves": 100_000_000_000,
        "virtual_token_reserves": 1_000_000_000_000,
    }
    _write_jsonl(data / "sniper_processed_events_sniper.jsonl", [
        {"signature": "applied", "slot": 10, "source_received_at_epoch": 1000.5,
         "decision_received_ms": 1000600, "source_feed_age_seconds": 0.5,
         "processing_feed_age_seconds": 0.6, "eligible_mints": ["M"],
         "events": [{"kind": "trade", "event": payload}]},
        {"signature": "failed", "slot": 11, "source_received_at_epoch": 1000.7,
         "decision_received_ms": 1000800, "source_feed_age_seconds": 0.7,
         "processing_feed_age_seconds": 0.8, "eligible_mints": ["M"],
         "events": [{"kind": "trade", "event": payload}]},
    ])
    _write_jsonl(data / "sniper_four_lane_dispatch_sniper.jsonl", [{
        "signature": "applied", "source_mode": "processed_websocket",
        "execution_status": "applied", "dispatch_received_ms": 1000600,
        "observer_sequence": 4, "summaries_processed": 1,
    }, {
        "signature": "failed", "source_mode": "processed_websocket",
        "execution_status": "failed", "dispatch_received_ms": 1000800,
        "observer_sequence": 5, "summaries_processed": 1,
    }])

    from scripts.sniper_processed_feed_replay import load_processed_event_candidates
    candidates, skipped, _ = load_processed_event_candidates(str(data), 3.0)
    assert [row["signature"] for row in candidates] == ["applied"]
    assert candidates[0]["observation_sequence"] == 4
    assert skipped["processed_event_not_applied_by_observer"] == 1


def test_processed_feed_replay_rejects_applied_dispatch_without_exact_event_row(tmp_path):
    import pytest
    from scripts.sniper_processed_feed_replay import load_processed_event_candidates

    data = tmp_path / "data"
    data.mkdir()
    _write_jsonl(data / "sniper_processed_events_sniper.jsonl", [])
    _write_jsonl(data / "sniper_four_lane_dispatch_sniper.jsonl", [{
        "signature": "missing", "source_mode": "processed_websocket",
        "execution_status": "applied", "dispatch_received_ms": 1000,
    }])
    with pytest.raises(ValueError, match="no matching exact processed-event journal row"):
        load_processed_event_candidates(str(data), 3.0)


def test_processed_feed_replay_rejects_event_dispatch_clock_mismatch(tmp_path):
    import pytest
    from scripts.sniper_processed_feed_replay import load_processed_event_candidates

    data = tmp_path / "data"
    data.mkdir()
    _write_jsonl(data / "sniper_processed_events_sniper.jsonl", [{
        "signature": "sig", "slot": 1, "source_received_at_epoch": 1000.0,
        "decision_received_ms": 1000000, "source_feed_age_seconds": 0.5,
        "processing_feed_age_seconds": 0.6, "eligible_mints": [], "events": [],
    }])
    _write_jsonl(data / "sniper_four_lane_dispatch_sniper.jsonl", [{
        "signature": "sig", "source_mode": "processed_websocket",
        "execution_status": "applied", "dispatch_received_ms": 1000001,
    }])
    with pytest.raises(ValueError, match="decision clocks disagree"):
        load_processed_event_candidates(str(data), 3.0)
