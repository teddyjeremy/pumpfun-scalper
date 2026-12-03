import json

from pumpbot.sniper_event_sim import _equity, simulate_dataset


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _buy(mint, signature, slot, quote, vq, vt, real):
    tokens = (quote - 1) * vt // (vq + quote - 1)
    return {
        "mint": mint, "symbol": mint, "quote_mint": "SOL",
        "signature": signature, "slot": slot, "side": "buy",
        "sol_amount_raw": quote, "token_amount_raw": tokens,
        "virtual_sol_reserves_raw": vq + quote,
        "virtual_token_reserves_raw": vt - tokens,
        "real_token_reserves_raw": real - tokens,
        "fee_bps": 95, "creator_fee_bps": 30,
        "cashback_bps": 0, "cashback_fee_raw": 0,
        "block_timestamp": 100,
    }


def test_single_wallet_uses_executable_trigger_and_skips_overlapping_candidate(tmp_path):
    mint_a, mint_b = "MintA", "MintB"
    vq, vt, real = 30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000
    rows_a = []
    for sig, slot, quote in [
        ("a-signal", 10, 20_000_000),
        ("a-entry-fill", 11, 20_000_000),
    ]:
        row = _buy(mint_a, sig, slot, quote, vq, vt, real)
        rows_a.append(row)
        vq, vt, real = row["virtual_sol_reserves_raw"], row["virtual_token_reserves_raw"], row["real_token_reserves_raw"]
    pump = _buy(mint_a, "a-pump", 12, 5_000_000_000, vq, vt, real)
    rows_a.append(pump)
    vq, vt, real = pump["virtual_sol_reserves_raw"], pump["virtual_token_reserves_raw"], pump["real_token_reserves_raw"]
    exit_fill = _buy(mint_a, "a-exit-fill", 13, 100_000_000, vq, vt, real)
    rows_a.append(exit_fill)

    row_b = _buy(mint_b, "b-signal", 12, 20_000_000, 30_000_000_000,
                 1_000_000_000_000_000, 700_000_000_000_000)
    tape = rows_a[:2] + [row_b] + rows_a[2:]
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", tape)

    tx_rows = []
    specs = [
        (mint_a, "a-signal", 1, 100.0, 10),
        (mint_a, "a-entry-fill", 2, 100.6, 11),
        (mint_a, "a-pump", 3, 101.0, 12),
        (mint_b, "b-signal", 4, 101.2, 12),
        (mint_a, "a-exit-fill", 5, 101.8, 13),
    ]
    for mint, sig, seq, observed, slot in specs:
        tx_rows.append({
            "mint": mint, "signature": sig, "observation_sequence": seq,
            "observed_at_epoch": observed, "timestamp": int(observed), "slot": slot,
        })
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", tx_rows)
    _write_jsonl(tmp_path / "sniper_launches_sniper.jsonl", [])
    _write_jsonl(tmp_path / "sniper_v2_trades_sniper.jsonl", [
        {"mint": mint_a, "symbol": "A", "entry_signature": "a-signal",
         "entry_sequence": 1, "entry_slot": 10, "entry_buy_sol": 1.1},
        {"mint": mint_b, "symbol": "B", "entry_signature": "b-signal",
         "entry_sequence": 4, "entry_slot": 20, "entry_buy_sol": 1.1},
    ])

    result = simulate_dataset(
        str(tmp_path), run_label="synthetic", sol_usd=71.69,
        delay_seconds=0.5, take_profit_pct=0.20, stop_loss_pct=-0.12,
        max_hold_seconds=30.0,
    )
    assert result["summary"]["closed_trades"] == 1
    assert result["summary"]["entries_filled"] == 1
    assert result["trades"][0]["exit_trigger"] == "take_profit"
    assert result["trades"][0]["exit_fill_signature"] == "a-exit-fill"
    assert any(row.get("reason") == "wallet_position_open" for row in result["candidates"])


def test_capture_end_does_not_force_liquidation(tmp_path):
    mint = "OpenMint"
    vq, vt, real = 30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000
    rows = [
        _buy(mint, "signal", 10, 20_000_000, vq, vt, real),
    ]
    fill = _buy(mint, "entry-fill", 11, 20_000_000,
                rows[-1]["virtual_sol_reserves_raw"],
                rows[-1]["virtual_token_reserves_raw"],
                rows[-1]["real_token_reserves_raw"])
    rows.append(fill)
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", rows)
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", [
        {"mint": mint, "signature": "signal", "observation_sequence": 1,
         "observed_at_epoch": 100.0, "timestamp": 100, "slot": 10},
        {"mint": mint, "signature": "entry-fill", "observation_sequence": 2,
         "observed_at_epoch": 100.6, "timestamp": 100, "slot": 11},
    ])
    _write_jsonl(tmp_path / "sniper_launches_sniper.jsonl", [])
    _write_jsonl(tmp_path / "sniper_v2_trades_sniper.jsonl", [
        {"mint": mint, "symbol": "OPEN", "entry_signature": "signal",
         "entry_sequence": 1, "entry_slot": 10, "entry_buy_sol": 1.2},
    ])

    result = simulate_dataset(str(tmp_path), run_label="open", sol_usd=71.69)
    assert result["summary"]["closed_trades"] == 0
    assert result["summary"]["open_position_at_capture_end"]["status"] == "open_at_capture_end"
    assert result["summary"]["ending_cash_usd"] == 9.0



def test_unfilled_entry_expires_and_does_not_block_next_candidate(tmp_path):
    mint_a, mint_b = "StaleMint", "NextMint"
    row_a = _buy(mint_a, "stale-signal", 10, 20_000_000,
                 30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000)
    row_b0 = _buy(mint_b, "next-signal", 20, 20_000_000,
                  30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000)
    row_b1 = _buy(mint_b, "next-fill", 21, 20_000_000,
                  row_b0["virtual_sol_reserves_raw"],
                  row_b0["virtual_token_reserves_raw"],
                  row_b0["real_token_reserves_raw"])
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [row_a, row_b0, row_b1])
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", [
        {"mint": mint_a, "signature": "stale-signal", "observation_sequence": 1,
         "observed_at_epoch": 100.0, "timestamp": 100, "slot": 10},
        {"mint": mint_b, "signature": "next-signal", "observation_sequence": 2,
         "observed_at_epoch": 104.0, "timestamp": 104, "slot": 20},
        {"mint": mint_b, "signature": "next-fill", "observation_sequence": 3,
         "observed_at_epoch": 104.6, "timestamp": 104, "slot": 21},
    ])
    _write_jsonl(tmp_path / "sniper_launches_sniper.jsonl", [])
    _write_jsonl(tmp_path / "sniper_v2_trades_sniper.jsonl", [
        {"mint": mint_a, "symbol": "STALE", "entry_signature": "stale-signal",
         "entry_sequence": 1, "entry_slot": 10, "entry_buy_sol": 1.2},
        {"mint": mint_b, "symbol": "NEXT", "entry_signature": "next-signal",
         "entry_sequence": 2, "entry_slot": 20, "entry_buy_sol": 1.2},
    ])

    result = simulate_dataset(
        str(tmp_path), run_label="expiry", sol_usd=71.69,
        delay_seconds=0.5, entry_timeout_seconds=3.0,
    )
    assert result["summary"]["entries_filled"] == 1
    assert result["summary"]["open_position_at_capture_end"]["mint"] == mint_b
    assert any(row.get("reason") == "entry_fill_timeout" for row in result["candidates"])


def test_invalid_executable_mark_is_not_treated_as_cash_only():
    position = {
        "curve_state": {
            "virtual_quote_reserves": 30_000_000_000,
            "virtual_token_reserves": 0,
        },
        "tokens_raw": 1,
        "last_event": {"fee_bps": 95, "creator_fee_bps": 30},
    }
    assert _equity(9.0, position, 71.69) is None


def test_candidate_timeline_rejects_observation_time_regression(tmp_path):
    mint = "ChronologyMint"
    first = _buy(mint, "signal", 10, 20_000_000,
                 30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000)
    second = _buy(mint, "later-sequence", 11, 20_000_000,
                  first["virtual_sol_reserves_raw"],
                  first["virtual_token_reserves_raw"],
                  first["real_token_reserves_raw"])
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [first, second])
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", [
        {"mint": mint, "signature": "signal", "observation_sequence": 1,
         "observed_at_epoch": 100.0, "timestamp": 100, "slot": 10},
        {"mint": mint, "signature": "later-sequence", "observation_sequence": 2,
         "observed_at_epoch": 99.0, "timestamp": 99, "slot": 11},
    ])
    _write_jsonl(tmp_path / "sniper_launches_sniper.jsonl", [])
    _write_jsonl(tmp_path / "sniper_v2_trades_sniper.jsonl", [
        {"mint": mint, "symbol": "CHRONO", "entry_signature": "signal",
         "entry_sequence": 1, "entry_slot": 10, "entry_buy_sol": 1.2},
    ])

    import pytest
    with pytest.raises(ValueError, match="observed_at_epoch regresses"):
        simulate_dataset(str(tmp_path), run_label="chronology", sol_usd=71.69)


def test_replays_transaction_lane_entries_without_recorded_global_sequence(tmp_path):
    mint = "TxLaneMint"
    vq, vt, real = 30_000_000_000, 1_000_000_000_000_000, 700_000_000_000_000
    signal = _buy(mint, "tx-signal", 10, 20_000_000, vq, vt, real)
    fill = _buy(
        mint, "tx-fill", 11, 20_000_000,
        signal["virtual_sol_reserves_raw"],
        signal["virtual_token_reserves_raw"],
        signal["real_token_reserves_raw"],
    )
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [signal, fill])
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", [
        {"mint": mint, "signature": "tx-signal", "observation_sequence": 1,
         "observed_at_epoch": 100.0, "timestamp": 100, "slot": 10},
        {"mint": mint, "signature": "tx-fill", "observation_sequence": 2,
         "observed_at_epoch": 100.6, "timestamp": 100, "slot": 11},
    ])
    _write_jsonl(tmp_path / "sniper_launches_sniper.jsonl", [])
    _write_jsonl(tmp_path / "sniper_tx_entries_sniper.jsonl", [
        {"mint": mint, "symbol": "TX", "entry_signature": "tx-signal",
         "entry_buy_sol": 0.2},
    ])

    result = simulate_dataset(
        str(tmp_path), run_label="transaction-lane", sol_usd=71.69,
        candidate_file="sniper_tx_entries_sniper.jsonl",
        min_entry_buy_sol=0.0,
    )
    assert result["summary"]["candidate_count"] == 1
    assert result["summary"]["entries_filled"] == 1
    assert result["summary"]["open_position_at_capture_end"]["mint"] == mint
