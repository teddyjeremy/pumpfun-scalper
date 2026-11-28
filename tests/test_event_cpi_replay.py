import base64
import struct

import base58

from pumpbot.events import (
    ANCHOR_EVENT_IX_TAG,
    PUMP_PROGRAM_ID,
    TRADE_EVENT_DISC,
    events_from_transaction,
)


def _trade_event(mint_byte: int, sol_amount: int, token_amount: int) -> bytes:
    mint = bytes([mint_byte]) * 32
    user = bytes([mint_byte + 1]) * 32
    fee_recipient = bytes([mint_byte + 2]) * 32
    creator = bytes([mint_byte + 3]) * 32
    return b"".join([
        TRADE_EVENT_DISC,
        mint,
        struct.pack("<QQB", sol_amount, token_amount, 1),
        user,
        struct.pack("<qQQQQ", 1_700_000_000, 30_000_000_000, 1_000_000_000_000_000,
                    10_000_000_000, 900_000_000_000_000),
        fee_recipient,
        struct.pack("<QQ", 95, 10_000_000),
        creator,
        struct.pack("<QQ", 30, 3_000_000),
    ])


def _transaction_with_cpis(event_payloads, logs=None):
    return {
        "transaction": {
            "message": {
                "accountKeys": [PUMP_PROGRAM_ID],
                "instructions": [],
            },
        },
        "meta": {
            "logMessages": logs or [],
            "innerInstructions": [{
                "index": 0,
                "instructions": [{
                    "programIdIndex": 0,
                    "accounts": [],
                    "data": base58.b58encode(
                        ANCHOR_EVENT_IX_TAG + payload
                    ).decode(),
                } for payload in event_payloads],
            }],
        },
    }


def test_inner_event_cpi_recovers_trade_events_missing_from_logs():
    first = _trade_event(1, 100, 50)
    second = _trade_event(2, 200, 75)
    # Only the first trade reached Program data logs; both self-CPI payloads exist.
    logs = ["Program data: " + base64.b64encode(first).decode()]
    transaction = _transaction_with_cpis([first, second], logs)

    events = events_from_transaction(transaction)

    assert len(events) == 2
    assert [kind for kind, _ in events] == ["trade", "trade"]
    assert [event["sol_amount"] for _, event in events] == [100, 200]
    assert [event["token_amount"] for _, event in events] == [50, 75]


def test_log_events_remain_fallback_when_no_inner_event_cpi_exists():
    payload = _trade_event(4, 300, 125)
    transaction = {
        "transaction": {"message": {"accountKeys": [PUMP_PROGRAM_ID], "instructions": []}},
        "meta": {
            "logMessages": ["Program data: " + base64.b64encode(payload).decode()],
            "innerInstructions": [],
        },
    }

    events = events_from_transaction(transaction)

    assert len(events) == 1
    assert events[0][0] == "trade"
    assert events[0][1]["sol_amount"] == 300


def test_non_pump_inner_instruction_is_not_decoded_as_pump_event():
    payload = _trade_event(5, 400, 150)
    transaction = _transaction_with_cpis([payload])
    transaction["transaction"]["message"]["accountKeys"] = ["OtherProgram111111111111111111111111111111"]
    transaction["meta"]["innerInstructions"][0]["instructions"][0]["programIdIndex"] = 0

    assert events_from_transaction(transaction) == []


def test_confirmed_block_rows_use_inner_cpi_events():
    from pumpbot.slot_order import rows_from_block

    payload = _trade_event(7, 500, 225)
    mint = base58.b58encode(bytes([7]) * 32).decode()
    transaction = _transaction_with_cpis([payload])
    transaction["transaction"]["signatures"] = ["confirmed-trade-signature"]
    block = {"transactions": [transaction]}

    rows, summary = rows_from_block(block, 123456, {mint}, {})

    assert summary["decoded_target_trade_events"] == 1
    assert len(rows) == 1
    assert rows[0]["mint"] == mint
    assert rows[0]["signature"] == "confirmed-trade-signature"
    assert rows[0]["side"] == "buy"
    assert rows[0]["sol_amount_raw"] == 500
    assert rows[0]["token_amount_raw"] == 225


def test_failed_transaction_events_are_not_committed_to_trade_tape():
    payload = _trade_event(8, 600, 250)
    transaction = _transaction_with_cpis(
        [payload],
        logs=["Program data: " + base64.b64encode(payload).decode()],
    )
    transaction["meta"]["err"] = {"InstructionError": [0, {"Custom": 1}]}

    assert events_from_transaction(transaction) == []
