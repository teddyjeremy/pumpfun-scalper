import csv
import json

from pumpbot.sniper_candidate_gap_audit import (
    _path_between,
    derive_first_gap_cases,
)


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _event(signature, slot, v_sol, v_token, side, sol, tokens, event_index=0):
    return {
        "mint": "candidate-mint",
        "signature": signature,
        "slot": slot,
        "quote_mint": "SOL",
        "virtual_sol_reserves_raw": v_sol,
        "virtual_token_reserves_raw": v_token,
        "side": side,
        "sol_amount_raw": sol,
        "token_amount_raw": tokens,
        "block_event_index": event_index,
    }


def test_derive_first_gap_uses_simulator_entry_pending_boundary(tmp_path):
    mint = "candidate-mint"
    _write_jsonl(tmp_path / "sniper_v2_trades_sniper.jsonl", [{
        "mint": mint,
        "entry_sequence": 100,
        "entry_signature": "entry",
        "entry_buy_sol": 1.5,
    }])
    _write_jsonl(tmp_path / "sniper_transactions_sniper.jsonl", [
        {"mint": mint, "signature": "entry", "observation_sequence": 100,
         "observed_at_epoch": 1.0, "slot": 10},
        {"mint": mint, "signature": "bad", "observation_sequence": 101,
         "observed_at_epoch": 1.1, "slot": 10},
    ])
    _write_jsonl(tmp_path / "sniper_tape_block_ordered_sniper.jsonl", [
        _event("entry", 10, 110, 918, "buy", 10, 82),
        # Reserve delta claims 11 SOL for a 10 SOL buy.
        _event("bad", 10, 121, 838, "buy", 10, 80),
    ])
    candidate_csv = tmp_path / "candidates.csv"
    candidate_csv.write_text(
        "mint,symbol,entry_sequence,status,reason\n"
        "candidate-mint,TEST,100,skipped,entry_path_invalid:reserve_gap\n",
        encoding="utf-8",
    )

    cases = derive_first_gap_cases(str(tmp_path), str(candidate_csv), "run17")
    assert len(cases) == 1
    assert cases[0]["previous_signature"] == "entry"
    assert cases[0]["next_signature"] == "bad"
    assert cases[0]["previous_slot"] == 10
    assert cases[0]["next_slot"] == 10
    assert cases[0]["reserve_match"] is False


def test_path_between_checks_canonical_event_sequence():
    rows = [
        _event("entry", 10, 110, 918, "buy", 10, 82),
        _event("middle", 11, 100, 1018, "sell", 10, 100),
        _event("exit", 12, 110, 934, "buy", 10, 84),
    ]
    result = _path_between(rows, "entry", "exit")
    assert result["previous_boundary_found"] is True
    assert result["next_boundary_found"] is True
    assert result["continuous"] is True
    assert result["event_count_in_boundary_path"] == 3


def test_path_between_reports_missing_boundary():
    rows = [_event("entry", 10, 100, 1000, "buy", 10, 82)]
    result = _path_between(rows, "entry", "missing")
    assert result["continuous"] is False
    assert result["previous_boundary_found"] is True
    assert result["next_boundary_found"] is False


def test_public_rpc_audit_falls_back_after_rate_limit(monkeypatch):
    import urllib.error

    from pumpbot import sniper_candidate_gap_audit as audit

    calls = []

    def fake_public_rpc(slot, endpoint):
        calls.append((slot, endpoint))
        if endpoint == "primary":
            raise urllib.error.HTTPError(
                "https://primary.example", 429, "Too Many Requests", None, None
            )
        return {"transactions": []}

    monkeypatch.setattr(audit, "_public_rpc_block", fake_public_rpc)
    monkeypatch.setattr(audit.time, "sleep", lambda _seconds: None)

    block, endpoint = audit._public_rpc_block_with_fallback(
        123, ["primary", "backup"], retries_per_endpoint=1
    )

    assert block == {"transactions": []}
    assert endpoint == "backup"
    assert calls == [(123, "primary"), (123, "backup")]


def test_unparsed_target_transactions_exposes_success_and_failed_touches(monkeypatch):
    from pumpbot import sniper_candidate_gap_audit as audit

    monkeypatch.setattr(audit, "_bonding_curve_address", lambda _mint: "curve")
    block = {
        "transactions": [
            {
                "transaction": {
                    "signatures": ["successful-touch"],
                    "message": {"accountKeys": [
                        "candidate-mint", "curve", audit.PUMP_PROGRAM_ID
                    ]},
                },
                "meta": {
                    "logMessages": [
                        f"Program {audit.PUMP_PROGRAM_ID} invoke [1]",
                        "Program log: Instruction: Buy",
                    ],
                    "innerInstructions": [{
                        "index": 0,
                        "instructions": [{"programIdIndex": 2, "accounts": [], "data": ""}],
                    }],
                    "err": None,
                },
            },
            {
                "transaction": {
                    "signatures": ["failed-touch"],
                    "message": {"accountKeys": ["candidate-mint", "curve"]},
                },
                "meta": {
                    "logMessages": [],
                    "err": {"InstructionError": [0, {"Custom": 1}]},
                },
            },
        ]
    }

    rows = audit._unparsed_target_transactions(block, "candidate-mint")
    assert [row["signature"] for row in rows] == [
        "successful-touch", "failed-touch"
    ]
    assert rows[0]["successful_without_decoded_trade"] is True
    assert rows[0]["instruction_lines"] == ["Program log: Instruction: Buy"]
    assert rows[0]["pump_program_key_present"] is True
    assert rows[0]["pump_program_invoked_in_logs"] is True
    assert rows[0]["pump_program_invoked_in_instructions"] is True
    assert rows[0]["inner_program_ids"] == [audit.PUMP_PROGRAM_ID]
    assert rows[1]["successful_without_decoded_trade"] is False
    assert rows[1]["no_logs"] is True


def test_target_account_balance_deltas_capture_curve_and_token_changes(monkeypatch):
    from pumpbot import sniper_candidate_gap_audit as audit

    monkeypatch.setattr(audit, "_bonding_curve_address", lambda _mint: "curve-pda")
    transaction = {
        "transaction": {
            "message": {
                "accountKeys": ["curve-pda", "pump-program", "curve-token-account"],
                "instructions": [{
                    "programIdIndex": 1,
                    "accounts": [0, 2],
                    "data": "abcdef0123456789",
                }, {
                    "programIdIndex": 1,
                    "accounts": [2],
                    "data": "vault-transfer",
                }],
            }
        },
        "meta": {
            "preBalances": [1_000, 10, 20],
            "postBalances": [1_250, 10, 20],
            "preTokenBalances": [{
                "accountIndex": 2, "mint": "target-mint", "owner": "curve-pda",
                "uiTokenAmount": {"amount": "900"},
            }],
            "postTokenBalances": [{
                "accountIndex": 2, "mint": "target-mint", "owner": "curve-pda",
                "uiTokenAmount": {"amount": "750"},
            }],
            "innerInstructions": [],
        },
    }

    result = audit._target_account_balance_deltas(transaction, "target-mint")
    assert result["curve_lamport_deltas"] == [{
        "account_index": 0,
        "pre_lamports": 1_000,
        "post_lamports": 1_250,
        "delta_lamports": 250,
    }]
    assert result["target_mint_token_deltas"] == [{
        "account_index": 2,
        "account": "curve-token-account",
        "owner": "curve-pda",
        "pre_amount": 900,
        "post_amount": 750,
        "delta_amount": -150,
    }]
    assert len(result["target_account_instructions"]) == 2
    assert result["target_account_instructions"][0]["program_id"] == "pump-program"
    assert result["target_account_instructions"][1]["account_keys"] == ["curve-token-account"]


def test_target_event_diagnostics_preserve_nontrade_pump_events(monkeypatch):
    from pumpbot import sniper_candidate_gap_audit as audit

    monkeypatch.setattr(audit, "_bonding_curve_address", lambda _mint: "curve-pda")
    monkeypatch.setattr(
        audit,
        "events_from_logs",
        lambda _logs: [("complete", {"mint": "target-mint", "bonding_curve": "curve-pda"})],
    )
    block = {
        "transactions": [{
            "transaction": {
                "signatures": ["completion-signature"],
                "message": {
                    "accountKeys": ["curve-pda", "pump-program"],
                    "instructions": [{"programIdIndex": 1, "accounts": [0]}],
                },
            },
            "meta": {
                "err": None,
                "logMessages": ["Program data: completion"],
                "preBalances": [500, 10],
                "postBalances": [400, 10],
                "preTokenBalances": [],
                "postTokenBalances": [],
                "innerInstructions": [],
            },
        }],
    }

    rows = audit._target_event_transactions(block, "target-mint")
    assert len(rows) == 1
    assert rows[0]["signature"] == "completion-signature"
    assert rows[0]["events"][0]["kind"] == "complete"
    assert rows[0]["balance_deltas"]["curve_lamport_deltas"][0]["delta_lamports"] == -100


def test_trade_event_is_tagged_with_inner_emitting_program(monkeypatch):
    from pumpbot import sniper_candidate_gap_audit as audit

    def fake_events_from_logs(logs):
        if logs == ["Program data: trade-event"]:
            return [("trade", {
                "mint": "candidate-mint",
                "is_buy": True,
                "sol_amount": 10,
                "token_amount": 20,
                "virtual_sol_reserves": 110,
                "virtual_token_reserves": 980,
            })]
        return []

    monkeypatch.setattr(audit, "events_from_logs", fake_events_from_logs)
    logs = [
        "Program 7JwTiRouter111111111111111111111111111111 invoke [1]",
        "Program 6EF8Pump111111111111111111111111111111111 invoke [2]",
        "Program data: trade-event",
        "Program 6EF8Pump111111111111111111111111111111111 success",
        "Program 7JwTiRouter111111111111111111111111111111 success",
    ]

    events = audit._events_with_program_ids(logs)
    assert len(events) == 1
    assert events[0]["program_id"] == "6EF8Pump111111111111111111111111111111111"
    assert events[0]["mint"] == "candidate-mint"
    assert events[0]["side"] == "buy"


def test_target_event_diagnostics_exposes_unknown_program_data_discriminator(monkeypatch):
    import base64

    from pumpbot import sniper_candidate_gap_audit as audit

    monkeypatch.setattr(audit, "_bonding_curve_address", lambda _mint: "curve-pda")
    monkeypatch.setattr(
        audit,
        "events_from_logs",
        lambda _logs: [("trade", {"mint": "target-mint", "is_buy": True})],
    )
    unknown_payload = base64.b64encode(b"unknown!" + b"payload").decode()
    known_payload = base64.b64encode(audit.TRADE_EVENT_DISC + b"payload").decode()
    logs = [
        "Program log: Instruction: BuyV3",
        "Program data: " + unknown_payload,
        "Program log: Instruction: BuyV3",
        "Program data: " + known_payload,
    ]
    block = {
        "transactions": [{
            "transaction": {
                "signatures": ["trade-signature"],
                "message": {"accountKeys": ["curve-pda"]},
            },
            "meta": {
                "err": None,
                "logMessages": logs,
                "preBalances": [100],
                "postBalances": [100],
                "preTokenBalances": [],
                "postTokenBalances": [],
                "innerInstructions": [],
            },
        }],
    }

    rows = audit._target_event_transactions(block, "target-mint")
    assert rows[0]["trade_instruction_log_count"] == 2
    assert rows[0]["decoded_trade_event_count"] == 1
    assert rows[0]["instruction_event_count_delta"] == 1
    assert rows[0]["program_data_diagnostics"][0]["known_event_kind"] is None
    assert rows[0]["program_data_diagnostics"][1]["known_event_kind"] == "trade"


def test_transaction_program_ids_resolves_loaded_address_table_cpis():
    from pumpbot import sniper_candidate_gap_audit as audit

    transaction = {
        "transaction": {
            "message": {
                "accountKeys": ["payer", "router", "mint"],
                "instructions": [{"programIdIndex": 1}],
            }
        },
        "meta": {
            "loadedAddresses": {
                "writable": ["curve"],
                "readonly": [audit.PUMP_PROGRAM_ID],
            },
            "innerInstructions": [{
                "index": 0,
                "instructions": [{"programIdIndex": 4, "accounts": [], "data": ""}],
            }],
        },
    }

    result = audit._transaction_program_ids(transaction)
    assert result["top_level_program_ids"] == ["router"]
    assert result["inner_program_ids"] == [audit.PUMP_PROGRAM_ID]
    assert result["pump_program_invoked"] is True


def test_decode_event_cpi_instruction_recognizes_anchor_trade_event():
    import base58

    from pumpbot import sniper_candidate_gap_audit as audit

    raw = audit.ANCHOR_EVENT_IX_TAG + audit.TRADE_EVENT_DISC + b"\x00" * 8
    encoded = base58.b58encode(raw).decode()
    result = audit._decode_event_cpi_instruction(encoded)

    assert result["is_anchor_event_cpi"] is True
    assert result["event_discriminator_hex"] == audit.TRADE_EVENT_DISC.hex()
    assert result["event_kind"] == "trade"
