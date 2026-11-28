"""Targeted confirmed-block audit for unresolved event-simulator reserve gaps.

This is a read-only Helius getBlock audit. It never submits transactions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.request

from pumpbot.curve_replay import validate_observed_transition
from pumpbot.events import events_from_transaction
from solders.pubkey import Pubkey
from pumpbot.slot_order import fetch_confirmed_block, rows_from_block

PUMP_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"


def _bonding_curve_address(mint: str) -> str:
    program = Pubkey.from_string(PUMP_PROGRAM_ID)
    mint_key = Pubkey.from_string(mint)
    curve, _ = Pubkey.find_program_address([b"bonding-curve", bytes(mint_key)], program)
    return str(curve)


GAPS = [
    {
        "run": "run15",
        "symbol": "FROG",
        "mint": "9VfNW5e5uSFU1arqptzQAi9BHJknAFFB8ZTihDHBpump",
        "slot": 474668102,
        "previous_signature": "ZjF3fZk6vDVoeZNTLn5G6TAnTy2csJg8ouQPYT2kS2eqsxcLX4SkD6ECA9YnDJsMhcmeBeeQx1ntquNt7QWDAtZ",
        "next_signature": "FRxAcnQzNbEMVNoZBtBFVT2n1sJa7Ef7vSq4vZFXwGQPTEQg9Yh6TtujqHdwFsSUVtkquYrHwqcNsMF8hgVifWK",
        "previous_observation_sequence": 45175,
        "next_observation_sequence": 45176,
    },
    {
        "run": "run15",
        "symbol": "FROG",
        "mint": "G26dnSXYHeNe7av3csoddg2AHDAMeJ3rxbPjCj6npump",
        "slot": 474668048,
        "previous_signature": "Sunpaq6YZZBh7VN3e6JzG949Rs2TKbJtwUyJ7pXpL4VSxLsKnPgCCKtptyoHuNgaLXnYx2FK5ZTGc5FweF46Te7",
        "next_signature": "qpfxhDsdvRCdwDzjLxW5Kj5RTrjJQZajYXRi2gayHi4EG8y2i7UznUxYfSv2NhDNdof6LbQQ9Vkzf6nvRSQmXwh",
        "previous_observation_sequence": 44511,
        "next_observation_sequence": 44512,
    },
    {
        "run": "run15",
        "symbol": "AI",
        "mint": "Ds2pdoqNyrdfJjEdiz4RVdL2mgYouccFpucCqmVypump",
        "slot": 474672587,
        "previous_signature": "2KL7uUPpd9n4dmTDsRzSbJam3ZSSDn9awugjKzy5VuW4wRVr1sBFoKnovWvu9Z1noxvhG3uc9dLYb4b9ufgqPZ6F",
        "next_signature": "2uFmFTy8ZC9oGQSnTEPQxLuBwwbWSiNegWt9agsVfYQbvcQD1fFYatYnSBtS4RU7jqPDkD4GcNKx61vLEDFGqBc2",
        "previous_observation_sequence": 117954,
        "next_observation_sequence": 117955,
    },
    {
        "run": "run15",
        "symbol": "AI",
        "mint": "Ds2pdoqNyrdfJjEdiz4RVdL2mgYouccFpucCqmVypump",
        "slot": 474672587,
        "previous_signature": "2KL7uUPpd9n4dmTDsRzSbJam3ZSSDn9awugjKzy5VuW4wRVr1sBFoKnovWvu9Z1noxvhG3uc9dLYb4b9ufgqPZ6F",
        "next_signature": "2uFmFTy8ZC9oGQSnTEPQxLuBwwbWSiNegWt9agsVfYQbvcQD1fFYatYnSBtS4RU7jqPDkD4GcNKx61vLEDFGqBc2",
        "previous_observation_sequence": 117954,
        "next_observation_sequence": 117955,
    },
    {
        "run": "run17",
        "symbol": "FREEFALL",
        "mint": "GMHegGzw1WZ5vyAsw3FFPoqB5iL3Gfy8vSmUfMxwpump",
        "slot": 474991353,
        "previous_signature": "2VXEmw8gVrAka6MWbC7SJ6Figqghq7eMdDn14DCaHpJgVL6Kpx3sHxyQxNtDivEGo2Hhc3PBGayWDZE1WzXaG3kS",
        "next_signature": "3Ga5nyAUHk4b7SGz4km3T5ndxroFgeShjAq4m1648GLE1Gc4Yg4UKNfe8QLbBQXh2zRweLZ26odTGPBcAFjPr69v",
        "previous_observation_sequence": 167837,
        "next_observation_sequence": 167838,
    },
    {
        "run": "run17",
        "symbol": "LEANSOL",
        "mint": "83pohRaaQtTFzY9p1D6rYhmJnr5knE5MkLvZU1EUpump",
        "slot": 474986380,
        "previous_signature": "5FqtVpx6MmhNznPZjgg5EYogaqhQagoJBcmGhydaETsNcZaHzCmo3iRMNPcbJosVT68ZTXkwZRWvM218TwLrEKgu",
        "next_signature": "61SJaXiq59u2nBYV3XJ8TSZVDGRTDCQsQDG9PQ55U8NruakrgY6oiL7NozWgUb1kJn31yMxRmBVhiPsPh7FS89qf",
        "previous_observation_sequence": 114935,
        "next_observation_sequence": 114936,
    },
]


def _account_key_strings(transaction: dict) -> set[str]:
    message = ((transaction.get("transaction") or {}).get("message") or {})
    keys = set()
    for item in message.get("accountKeys") or []:
        if isinstance(item, str):
            keys.add(item)
        elif isinstance(item, dict) and item.get("pubkey"):
            keys.add(str(item["pubkey"]))
    meta = transaction.get("meta") or {}
    loaded = meta.get("loadedAddresses") or {}
    for group in ("writable", "readonly"):
        keys.update(str(value) for value in loaded.get(group) or [])
    return keys


def _public_rpc_block(slot: int, endpoint: str, timeout: int = 30) -> dict:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "getBlock",
        "params": [
            int(slot),
            {
                "commitment": "confirmed",
                "encoding": "json",
                "transactionDetails": "full",
                "rewards": False,
                "maxSupportedTransactionVersion": 1,
            },
        ],
    }
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode("utf-8"))
    if body.get("error"):
        raise RuntimeError(f"public RPC getBlock error: {body['error']}")
    if not isinstance(body.get("result"), dict):
        raise RuntimeError("public RPC returned no confirmed block result")
    return body["result"]


def _block_fingerprints(block: dict, case: dict) -> dict:
    signatures = []
    for transaction in block.get("transactions") or []:
        sigs = ((transaction.get("transaction") or {}).get("signatures") or [])
        signatures.append(sigs[0] if sigs else "")
    rows, _ = rows_from_block(block, int(case["slot"]), {case["mint"]}, {})
    events = [
        {
            key: row.get(key) for key in (
                "signature", "block_transaction_index", "block_event_index",
                "side", "sol_amount_raw", "token_amount_raw",
                "virtual_sol_reserves_raw", "virtual_token_reserves_raw",
            )
        }
        for row in rows
    ]
    return {
        "transaction_count": len(signatures),
        "signature_order_sha256": hashlib.sha256(
            "\n".join(signatures).encode("utf-8")
        ).hexdigest(),
        "target_event_count": len(events),
        "target_event_sha256": hashlib.sha256(
            json.dumps(events, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    }


def audit_block(block: dict, case: dict) -> dict:
    """Compare observed boundary signatures with confirmed canonical target-mint events."""
    mint = case["mint"]
    curve_address = _bonding_curve_address(mint)
    slot = int(case["slot"])
    rows, summary = rows_from_block(block, slot, {mint}, {})
    rows.sort(key=lambda row: (
        int(row.get("block_transaction_index") or 0),
        int(row.get("block_event_index") or 0),
    ))
    block_signature_indices = {}
    for index, transaction in enumerate(block.get("transactions") or []):
        signatures = ((transaction.get("transaction") or {}).get("signatures") or [])
        if signatures:
            block_signature_indices[signatures[0]] = index
    previous_index = block_signature_indices.get(case["previous_signature"])
    next_index = block_signature_indices.get(case["next_signature"])

    transactions = []
    missing_log_indices = []
    unparsed_mint_transactions = []
    for index, transaction in enumerate(block.get("transactions") or []):
        tx = transaction.get("transaction") or {}
        signatures = tx.get("signatures") or []
        signature = signatures[0] if signatures else None
        meta = transaction.get("meta") or {}
        logs = meta.get("logMessages") or []
        keys = _account_key_strings(transaction)
        decoded = events_from_transaction(transaction)
        target_events = [
            {"kind": kind, **event}
            for kind, event in decoded if event.get("mint") == mint
        ]
        mentions_mint = mint in keys or any(mint in line for line in logs)
        mentions_curve = curve_address in keys
        mentions_target_accounts = mentions_mint or mentions_curve
        if not logs:
            missing_log_indices.append(index)
        if mentions_target_accounts and not target_events:
            unparsed_mint_transactions.append({
                "transaction_index": index,
                "signature": signature,
                "account_key_mentions_mint": mint in keys,
                "account_key_mentions_bonding_curve": mentions_curve,
                "log_mentions_mint": any(mint in line for line in logs),
                "log_count": len(logs),
                "program_invoke_lines": [
                    line for line in logs if " invoke [" in line
                ][:20],
                "program_data_prefixes": [
                    line[:100] for line in logs if line.startswith("Program data: ")
                ][:20],
                "meta_error": meta.get("err"),
            })
        if (
            (previous_index is not None and next_index is not None
             and previous_index - 2 <= index <= next_index + 2)
            or mentions_target_accounts or target_events
        ):
            transactions.append({
                "transaction_index": index,
                "signature": signature,
                "log_count": len(logs),
                "mentions_target_mint": mentions_mint,
                "mentions_bonding_curve": mentions_curve,
                "target_event_count": len(target_events),
                "decoded_event_kinds": [kind for kind, _ in decoded],
                "instruction_lines": [
                    line for line in logs if line.startswith("Program log: Instruction:")
                ],
                "program_data_count": sum(line.startswith("Program data: ") for line in logs),
                "program_data_prefixes": [
                    line[:180] for line in logs if line.startswith("Program data: ")
                ][:40],
                "program_invoke_lines": [
                    line for line in logs if " invoke [" in line
                ][:30],
                "target_events": target_events,
                "meta_error": meta.get("err"),
            })

    continuity = []
    for previous, current in zip(rows, rows[1:]):
        check = validate_observed_transition(previous, current)
        continuity.append({
            "from_signature": previous.get("signature"),
            "from_transaction_index": previous.get("block_transaction_index"),
            "to_signature": current.get("signature"),
            "to_transaction_index": current.get("block_transaction_index"),
            "ok": bool(check.get("ok")),
            "reason": check.get("reason"),
            "relative_error": check.get("relative_error"),
        })

    fingerprints = _block_fingerprints(block, case)
    return {
        "run": case["run"],
        "symbol": case["symbol"],
        "block_fingerprints": fingerprints,
        "mint": mint,
        "bonding_curve": curve_address,
        "slot": slot,
        "block_time": block.get("blockTime"),
        "parent_slot": block.get("parentSlot"),
        "block_transaction_count": summary["block_transactions"],
        "transactions_without_logs": summary["transactions_without_logs"],
        "transactions_without_logs_near_gap": [
            index for index in missing_log_indices
            if previous_index is not None and next_index is not None
            and previous_index < index < next_index
        ],
        "observed_previous_signature": case["previous_signature"],
        "observed_next_signature": case["next_signature"],
        "previous_signature_confirmed_index": previous_index,
        "next_signature_confirmed_index": next_index,
        "both_boundary_signatures_confirmed": previous_index is not None and next_index is not None,
        "previous_boundary_trade_event_decoded": any(
            row.get("signature") == case["previous_signature"] for row in rows
        ),
        "next_boundary_trade_event_decoded": any(
            row.get("signature") == case["next_signature"] for row in rows
        ),
        "confirmed_target_trade_event_count": len(rows),
        "confirmed_target_trade_events": rows,
        "target_mint_transactions_without_decoded_trade_event": unparsed_mint_transactions,
        "relevant_transactions": transactions,
        "canonical_reserve_continuity": continuity,
        "canonical_path_continuous": (
            previous_index is not None and next_index is not None
            and any(row.get("signature") == case["previous_signature"] for row in rows)
            and any(row.get("signature") == case["next_signature"] for row in rows)
            and bool(rows) and all(edge["ok"] for edge in continuity)
        ),
        "conclusion": (
            "canonical_events_reconstruct_continuous_path"
            if previous_index is not None and next_index is not None
            and any(row.get("signature") == case["previous_signature"] for row in rows)
            and any(row.get("signature") == case["next_signature"] for row in rows)
            and rows and all(edge["ok"] for edge in continuity)
            else "canonical_path_still_has_gap_or_boundary_signature_missing"
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="./report")
    parser.add_argument("--delay", type=float, default=0.15)
    args = parser.parse_args()
    api_key = os.environ.get("HELIUS_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY is required for confirmed-block gap audit")

    public_rpc = os.environ.get(
        "SOLANA_PUBLIC_RPC_URL", "https://api.mainnet-beta.solana.com"
    )
    results = []
    for case in GAPS:
        try:
            block = fetch_confirmed_block(
                int(case["slot"]), api_key, delay_seconds=max(0.0, args.delay)
            )
            result = audit_block(block, case)
            try:
                independent_block = _public_rpc_block(int(case["slot"]), public_rpc)
                independent_audit = audit_block(independent_block, case)
                def event_key(row):
                    return tuple(row.get(key) for key in (
                        "signature", "block_transaction_index", "block_event_index",
                        "side", "sol_amount_raw", "token_amount_raw",
                        "virtual_sol_reserves_raw", "virtual_token_reserves_raw",
                    ))
                helius_event_keys = {event_key(row) for row in result["confirmed_target_trade_events"]}
                public_event_keys = {event_key(row) for row in independent_audit["confirmed_target_trade_events"]}
                result["independent_public_rpc"] = {
                    "endpoint_host": public_rpc.split("/")[2] if "://" in public_rpc else "configured",
                    "block_fingerprints": independent_audit["block_fingerprints"],
                    "confirmed_target_trade_events": independent_audit["confirmed_target_trade_events"],
                    "canonical_reserve_continuity": independent_audit["canonical_reserve_continuity"],
                    "relevant_transactions": independent_audit["relevant_transactions"],
                    "events_only_in_helius": [
                        row for row in result["confirmed_target_trade_events"]
                        if event_key(row) not in public_event_keys
                    ],
                    "events_only_in_public_rpc": [
                        row for row in independent_audit["confirmed_target_trade_events"]
                        if event_key(row) not in helius_event_keys
                    ],
                    "same_transaction_order": (
                        result["block_fingerprints"]["signature_order_sha256"]
                        == independent_audit["block_fingerprints"]["signature_order_sha256"]
                    ),
                    "same_target_events": (
                        result["block_fingerprints"]["target_event_sha256"]
                        == independent_audit["block_fingerprints"]["target_event_sha256"]
                    ),
                    "same_target_event_count": (
                        result["block_fingerprints"]["target_event_count"]
                        == independent_audit["block_fingerprints"]["target_event_count"]
                    ),
                    "canonical_path_continuous": independent_audit["canonical_path_continuous"],
                    "conclusion": independent_audit["conclusion"],
                }
            except Exception as public_exc:
                result["independent_public_rpc"] = {
                    "audit_error": f"{type(public_exc).__name__}: {public_exc}"
                }
            results.append(result)
        except Exception as exc:
            results.append({
                "run": case["run"], "symbol": case["symbol"],
                "mint": case["mint"], "slot": case["slot"],
                "audit_error": f"{type(exc).__name__}: {exc}",
                "conclusion": "confirmed_block_unavailable",
            })

    os.makedirs(args.out, exist_ok=True)
    json_path = os.path.join(args.out, "sniper_unresolved_reserve_gap_audit.json")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump({"model": "confirmed-block targeted reserve-gap audit",
                   "read_only": True, "results": results}, handle, indent=2)

    lines = [
        "# Sniper unresolved reserve-gap audit", "",
        "> Read-only confirmed-block reconstruction. No strategy or live execution changes.", "",
        "| Session | Mint | Slot | Boundary signatures confirmed | Canonical target events | Continuous? | Conclusion |",
        "|---|---|---:|---|---:|---|---|",
    ]
    for result in results:
        lines.append(
            f"| {result['run']} | {result['symbol']} | {result['slot']} | "
            f"{result.get('both_boundary_signatures_confirmed', False)} | "
            f"{result.get('confirmed_target_trade_event_count', 0)} | "
            f"{result.get('canonical_path_continuous', False)} | "
            f"{result['conclusion']} |"
        )
    for result in results:
        lines += ["", f"## {result['run']} — {result['symbol']}", ""]
        independent = result.get("independent_public_rpc") or {}
        if independent.get("audit_error"):
            lines.append(f"- Independent public RPC comparison unavailable: {independent['audit_error']}")
        elif independent:
            lines += [
                f"- Independent public RPC transaction order matches: {independent['same_transaction_order']}",
                f"- Independent public RPC target trade events match: {independent['same_target_events']}",
                f"- Independent public RPC target event count matches: {independent['same_target_event_count']}",
                f"- Independent public RPC path continuous: {independent['canonical_path_continuous']}",
                f"- Events only in Helius: {len(independent.get('events_only_in_helius', []))}",
                f"- Events only in public RPC: {len(independent.get('events_only_in_public_rpc', []))}",
            ]
            if independent.get("events_only_in_public_rpc"):
                lines += ["", "### Events only returned by independent public RPC", ""]
                for row in independent["events_only_in_public_rpc"]:
                    lines.append(
                        f"- tx#{row.get('block_transaction_index')} event#{row.get('block_event_index')} "
                        f"{row.get('signature')} {row.get('side')} "
                        f"SOL={row.get('sol_amount_raw')} tokens={row.get('token_amount_raw')} "
                        f"virtual SOL={row.get('virtual_sol_reserves_raw')} "
                        f"virtual tokens={row.get('virtual_token_reserves_raw')}"
                    )
            if independent.get("canonical_reserve_continuity"):
                lines += ["", "### Independent public RPC reserve continuity", ""]
                for edge in independent["canonical_reserve_continuity"]:
                    if not edge["ok"]:
                        lines.append(
                            f"- tx#{edge['from_transaction_index']} → tx#{edge['to_transaction_index']}: "
                            f"GAP: {edge['reason']} (relative error={edge['relative_error']})"
                        )
            if independent.get("relevant_transactions"):
                lines += ["", "### Independent public RPC boundary transactions", ""]
                for row in independent["relevant_transactions"]:
                    if (result.get("previous_signature_confirmed_index") is not None
                            and result.get("next_signature_confirmed_index") is not None
                            and result["previous_signature_confirmed_index"] - 1
                            <= row["transaction_index"]
                            <= result["next_signature_confirmed_index"] + 1):
                        lines.append(
                            f"- tx#{row['transaction_index']} {row['signature']}: "
                            f"logs={row['log_count']}, target events={row['target_event_count']}, "
                            f"mint={row['mentions_target_mint']}, curve={row['mentions_bonding_curve']}, "
                            f"error={row['meta_error']}"
                        )
        if result.get("audit_error"):
            lines.append(f"- Audit error: {result['audit_error']}")
            continue
        lines += [
            f"- Confirmed block transactions: {result['block_transaction_count']}",
            f"- Transactions without logs in block: {result['transactions_without_logs']}",
            f"- Transactions without logs between boundary indices: {result['transactions_without_logs_near_gap']}",
            f"- Previous boundary signature index: {result['previous_signature_confirmed_index']}",
            f"- Next boundary signature index: {result['next_signature_confirmed_index']}",
            f"- Mint/curve account transactions without decoded trade events: {len(result['target_mint_transactions_without_decoded_trade_event'])}",
            "",
            "### Canonical target-mint events",
            "",
        ]
        for row in result["confirmed_target_trade_events"]:
            lines.append(
                f"- tx#{row['block_transaction_index']} {row['signature']} "
                f"{row['side']} SOL={row.get('sol_amount_raw')} "
                f"tokens={row.get('token_amount_raw')} "
                f"virtual SOL={row.get('virtual_sol_reserves_raw')} "
                f"virtual tokens={row.get('virtual_token_reserves_raw')}"
            )
        lines += ["", "### Raw log evidence around the boundary", ""]
        for row in result["relevant_transactions"]:
            if (result.get("previous_signature_confirmed_index") is not None
                    and result.get("next_signature_confirmed_index") is not None
                    and result["previous_signature_confirmed_index"] - 1
                    <= row["transaction_index"]
                    <= result["next_signature_confirmed_index"] + 1):
                lines.append(
                    f"- tx#{row['transaction_index']} {row['signature']}: "
                    f"logs={row['log_count']}, parsed event kinds={row.get('decoded_event_kinds')}, "
                    f"Program data lines={row.get('program_data_count')}, "
                    f"target events={row['target_event_count']}"
                )
                lines.extend(
                    f"  - {instruction}" for instruction in row.get("instruction_lines", [])
                )
                lines.extend(
                    f"  - {prefix}" for prefix in row.get("program_data_prefixes", [])
                )
        lines += ["", "### Reserve continuity", ""]
        for edge in result["canonical_reserve_continuity"]:
            lines.append(
                f"- tx#{edge['from_transaction_index']} → tx#{edge['to_transaction_index']}: "
                f"{'continuous' if edge['ok'] else 'GAP: ' + str(edge['reason'])} "
                f"(relative error={edge['relative_error']})"
            )
        lines += ["", "### Target-mint transactions without decoded trade events", ""]
        for row in result["target_mint_transactions_without_decoded_trade_event"]:
            lines.append(
                f"- tx#{row['transaction_index']} {row['signature']} "
                f"logs={row['log_count']} mint_account={row['account_key_mentions_mint']} "
                f"bonding_curve_account={row['account_key_mentions_bonding_curve']} "
                f"meta_error={row['meta_error']}"
            )
        if not result["target_mint_transactions_without_decoded_trade_event"]:
            lines.append("- None found.")
    with open(os.path.join(args.out, "sniper_unresolved_reserve_gap_audit.md"),
              "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
