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
