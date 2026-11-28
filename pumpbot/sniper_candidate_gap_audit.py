"""Independent confirmed-block audit of candidate-entry reserve-gap failures.

Reconstructs the first failing transition using the same pending-entry rules as
sniper_event_sim, then compares Helius and a separate Solana RPC for the exact
boundary slot(s). Read-only: it never submits transactions or changes strategy.
"""
from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import time
import urllib.error
from collections import defaultdict

from pumpbot.curve_replay import read_jsonl, validate_observed_transition
import base58

from pumpbot.events import (
    COMPLETE_EVENT_DISC, CREATE_EVENT_DISC, TRADE_EVENT_DISC,
    decode_complete, decode_create, decode_trade, events_from_logs,
)
from pumpbot.slot_order import fetch_confirmed_block, rows_from_block
from pumpbot.sniper_reserve_gap_audit import (
    _account_key_strings,
    _block_fingerprints,
    _bonding_curve_address,
    _public_rpc_block,
    PUMP_PROGRAM_ID,
)


EVENT_KEYS = (
    "signature", "block_transaction_index", "block_event_index", "side",
    "sol_amount_raw", "token_amount_raw",
    "virtual_sol_reserves_raw", "virtual_token_reserves_raw",
)


def _read_candidates(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def derive_first_gap_cases(data_dir: str, candidate_csv: str, run: str,
                           delay_seconds: float = 0.5) -> list[dict]:
    """Reproduce only simulator-ledger candidates rejected for entry reserve gaps."""
    ledger = [
        row for row in _read_candidates(candidate_csv)
        if (row.get("reason") or "").startswith("entry_path_invalid:reserve_gap")
    ]
    if not ledger:
        return []

    trades = read_jsonl(os.path.join(data_dir, "sniper_v2_trades_sniper.jsonl"))
    trade_by_key = {
        (str(row.get("mint") or ""), int(row.get("entry_sequence") or -1)): row
        for row in trades
    }
    transactions = read_jsonl(os.path.join(data_dir, "sniper_transactions_sniper.jsonl"))
    tx_by_key = {
        (str(row.get("mint") or ""), str(row.get("signature") or "")): row
        for row in transactions
    }
    target_mints = {str(row.get("mint") or "") for row in ledger}
    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in read_jsonl(os.path.join(data_dir, "sniper_tape_block_ordered_sniper.jsonl")):
        mint, signature = str(row.get("mint") or ""), str(row.get("signature") or "")
        if mint in target_mints and signature and row.get("quote_mint") == "SOL":
            grouped[(mint, signature)].append(row)

    timelines: dict[str, list[dict]] = defaultdict(list)
    for (mint, signature), rows in grouped.items():
        tx = tx_by_key.get((mint, signature))
        if not tx or tx.get("observation_sequence") is None:
            continue
        rows.sort(key=lambda item: (
            item.get("block_event_index") is None,
            item.get("block_event_index") if item.get("block_event_index") is not None else 0,
        ))
        timelines[mint].append({
            "sequence": int(tx["observation_sequence"]),
            "observed_at": float(tx.get("observed_at_epoch") or tx.get("timestamp") or 0),
            "slot": int(tx.get("slot") or rows[-1].get("slot") or 0),
            "signature": signature,
            "rows": rows,
        })
    for rows in timelines.values():
        rows.sort(key=lambda item: item["sequence"])

    cases = []
    for item in ledger:
        mint = str(item.get("mint") or "")
        sequence = int(item.get("entry_sequence") or -1)
        trade = trade_by_key.get((mint, sequence))
        if not trade or not trade.get("entry_signature"):
            cases.append({
                "run": run, "symbol": item.get("symbol"), "mint": mint,
                "entry_sequence": sequence, "derivation_error": "candidate_trade_not_found",
            })
            continue
        timeline = timelines.get(mint, [])
        start_index = next(
            (index for index, event in enumerate(timeline)
             if event["signature"] == trade["entry_signature"]), None
        )
        if start_index is None:
            cases.append({
                "run": run, "symbol": item.get("symbol"), "mint": mint,
                "entry_sequence": sequence, "derivation_error": "entry_signature_not_found_in_tape",
            })
            continue
        start = timeline[start_index]
        previous = start["rows"][-1]
        failure = None
        for event in timeline[start_index + 1:]:
            for row in event["rows"]:
                check = validate_observed_transition(previous, row)
                if not check.get("ok"):
                    failure = (previous, row, check)
                    break
                previous = row
            if failure:
                break
            # Match sniper_event_sim pending-entry fill boundary exactly.
            if (event["slot"] > start["slot"]
                    and event["observed_at"] >= start["observed_at"] + delay_seconds):
                break
        if not failure:
            cases.append({
                "run": run, "symbol": item.get("symbol"), "mint": mint,
                "entry_sequence": sequence, "derivation_error": "first_gap_not_reproduced",
            })
            continue
        previous, current, check = failure
        cases.append({
            "run": run,
            "symbol": item.get("symbol"),
            "mint": mint,
            "entry_sequence": sequence,
            "entry_signature": trade["entry_signature"],
            "previous_slot": int(previous["slot"]),
            "next_slot": int(current["slot"]),
            "previous_signature": previous["signature"],
            "next_signature": current["signature"],
            "reserve_match": bool(check.get("reserve_match")),
            "relative_error": check.get("relative_error"),
        })
    return cases


def _event_key(row: dict) -> tuple:
    return tuple(row.get(key) for key in EVENT_KEYS)


def _account_key_list(transaction: dict) -> list[str]:
    """Return the full account-key vector in Solana message/meta index order."""
    message = ((transaction.get("transaction") or {}).get("message") or {})
    keys = []
    for item in message.get("accountKeys") or []:
        if isinstance(item, str):
            keys.append(item)
        elif isinstance(item, dict):
            keys.append(str(item.get("pubkey") or ""))
    meta = transaction.get("meta") or {}
    loaded = meta.get("loadedAddresses") or {}
    keys.extend(str(value) for value in loaded.get("writable") or [])
    keys.extend(str(value) for value in loaded.get("readonly") or [])
    return keys


ANCHOR_EVENT_IX_TAG = bytes.fromhex("e445a52e51cb9a1d")


def _decode_event_cpi_instruction(data_base58: str) -> dict:
    """Decode Anchor emit_cpi event envelope, preserving unknown event discriminators."""
    try:
        raw = base58.b58decode(data_base58)
    except Exception as exc:
        return {"is_anchor_event_cpi": False, "decode_error": type(exc).__name__}
    if len(raw) < 16 or raw[:8] != ANCHOR_EVENT_IX_TAG:
        return {
            "is_anchor_event_cpi": False,
            "data_length": len(raw),
            "data_prefix_hex": raw[:24].hex(),
        }
    discriminator = raw[8:16]
    body = raw[16:]
    decoders = {
        TRADE_EVENT_DISC: ("trade", decode_trade),
        CREATE_EVENT_DISC: ("create", decode_create),
        COMPLETE_EVENT_DISC: ("complete", decode_complete),
    }
    kind_and_decoder = decoders.get(discriminator)
    result = {
        "is_anchor_event_cpi": True,
        "event_discriminator_hex": discriminator.hex(),
        "event_kind": kind_and_decoder[0] if kind_and_decoder else None,
        "payload_length": len(body),
    }
    if kind_and_decoder:
        try:
            result["decoded_event"] = kind_and_decoder[1](raw[8:])
        except Exception as exc:
            result["decode_error"] = f"{type(exc).__name__}: {exc}"
    return result


def _target_account_balance_deltas(transaction: dict, mint: str) -> dict:
    """Capture actual curve SOL and target-mint token balance deltas for one tx."""
    curve = _bonding_curve_address(mint)
    meta = transaction.get("meta") or {}
    keys = _account_key_list(transaction)
    curve_indices = [i for i, key in enumerate(keys) if key == curve]
    pre_lamports = meta.get("preBalances") or []
    post_lamports = meta.get("postBalances") or []
    curve_lamport_deltas = []
    for index in curve_indices:
        if index < len(pre_lamports) and index < len(post_lamports):
            curve_lamport_deltas.append({
                "account_index": index,
                "pre_lamports": int(pre_lamports[index]),
                "post_lamports": int(post_lamports[index]),
                "delta_lamports": int(post_lamports[index]) - int(pre_lamports[index]),
            })

    def token_map(entries):
        result = {}
        for entry in entries or []:
            if entry.get("mint") != mint:
                continue
            index = int(entry.get("accountIndex", -1))
            amount = int(((entry.get("uiTokenAmount") or {}).get("amount")) or 0)
            result[index] = {
                "account_index": index,
                "account": keys[index] if 0 <= index < len(keys) else None,
                "owner": entry.get("owner"),
                "amount": amount,
            }
        return result

    pre_tokens = token_map(meta.get("preTokenBalances"))
    post_tokens = token_map(meta.get("postTokenBalances"))
    watched_account_indices = set(curve_indices) | set(pre_tokens) | set(post_tokens)
    token_deltas = []
    for index in sorted(set(pre_tokens) | set(post_tokens)):
        before = pre_tokens.get(index, {"amount": 0, "owner": None, "account": None})
        after = post_tokens.get(index, {"amount": 0, "owner": None, "account": None})
        token_deltas.append({
            "account_index": index,
            "account": after.get("account") or before.get("account"),
            "owner": after.get("owner") or before.get("owner"),
            "pre_amount": before["amount"],
            "post_amount": after["amount"],
            "delta_amount": after["amount"] - before["amount"],
        })

    message = ((transaction.get("transaction") or {}).get("message") or {})
    outer = message.get("instructions") or []
    inner_groups = meta.get("innerInstructions") or []
    instructions = []
    event_cpi_diagnostics = []
    for group_index, group in enumerate([{"index": -1, "instructions": outer}] + inner_groups):
        for instruction_index, instruction in enumerate(group.get("instructions") or []):
            program_index = instruction.get("programIdIndex")
            program_id = instruction.get("programId")
            if program_id is None and isinstance(program_index, int) and 0 <= program_index < len(keys):
                program_id = keys[program_index]
            account_indices = instruction.get("accounts") or []
            if isinstance(account_indices, list) and account_indices and isinstance(account_indices[0], dict):
                account_indices = []
            touched = [
                int(index) for index in account_indices
                if isinstance(index, int) and 0 <= index < len(keys)
            ]
            if watched_account_indices and not set(touched).intersection(watched_account_indices) and program_id != PUMP_PROGRAM_ID:
                continue
            parsed = instruction.get("parsed")
            data_base58 = str(instruction.get("data") or "")
            outer_instruction_index = group.get("index", -1)
            if program_id == PUMP_PROGRAM_ID and outer_instruction_index >= 0:
                event_cpi_diagnostics.append({
                    "outer_instruction_index": outer_instruction_index,
                    "instruction_index": instruction_index,
                    "signature_data_base58": data_base58,
                    **_decode_event_cpi_instruction(data_base58),
                })
            instructions.append({
                "outer_instruction_index": outer_instruction_index,
                "instruction_index": instruction_index,
                "program_id": program_id,
                "program": instruction.get("program"),
                "parsed_type": parsed.get("type") if isinstance(parsed, dict) else None,
                "parsed_info": parsed.get("info") if isinstance(parsed, dict) else None,
                "account_keys": [keys[index] for index in touched],
                "data_prefix": data_base58[:32],
                "data_base58": data_base58 if program_id == PUMP_PROGRAM_ID else None,
            })

    return {
        "curve_address": curve,
        "curve_lamport_deltas": curve_lamport_deltas,
        "target_mint_token_deltas": token_deltas,
        "target_account_instructions": instructions[:80],
        "event_cpi_diagnostics": event_cpi_diagnostics,
        "pre_token_balance_count_for_mint": len(pre_tokens),
        "post_token_balance_count_for_mint": len(post_tokens),
    }


def _events_with_program_ids(logs: list[str]) -> list[dict]:
    """Associate each decoded Anchor event with the program that emitted its log."""
    stack = []
    tagged = []
    for line in logs or []:
        if line.startswith("Program ") and " invoke [" in line:
            program_id = line[len("Program "):line.index(" invoke [")]
            stack.append(program_id)
        elif line.startswith("Program ") and (
            line.endswith(" success") or " failed: " in line
        ):
            program_id = line[len("Program "):].split(" ", 1)[0]
            if stack and stack[-1] == program_id:
                stack.pop()
            elif program_id in stack:
                stack = stack[:len(stack) - 1 - stack[::-1].index(program_id)]
        elif line.startswith("Program data: "):
            for kind, event in events_from_logs([line]):
                if kind != "trade":
                    continue
                tagged.append({
                    "kind": kind,
                    "program_id": stack[-1] if stack else None,
                    "mint": event.get("mint"),
                    "side": "buy" if event.get("is_buy") else "sell",
                    "sol_amount_raw": event.get("sol_amount"),
                    "token_amount_raw": event.get("token_amount"),
                    "virtual_sol_reserves_raw": event.get("virtual_sol_reserves"),
                    "virtual_token_reserves_raw": event.get("virtual_token_reserves"),
                })
    return tagged


def _transaction_program_ids(transaction: dict) -> dict:
    """Resolve top-level and CPI program IDs, including address-table-loaded programs."""
    tx = transaction.get("transaction") or {}
    meta = transaction.get("meta") or {}
    message = tx.get("message") or {}
    ordered_keys = []
    for item in message.get("accountKeys") or []:
        if isinstance(item, str):
            ordered_keys.append(item)
        elif isinstance(item, dict) and item.get("pubkey"):
            ordered_keys.append(str(item["pubkey"]))
    loaded = meta.get("loadedAddresses") or {}
    ordered_keys.extend(str(value) for value in loaded.get("writable") or [])
    ordered_keys.extend(str(value) for value in loaded.get("readonly") or [])

    def resolve(instruction: dict) -> str | None:
        if instruction.get("programId"):
            return str(instruction["programId"])
        index = instruction.get("programIdIndex")
        if index is None:
            return None
        index = int(index)
        return ordered_keys[index] if 0 <= index < len(ordered_keys) else None

    top_level = [
        program_id for program_id in (
            resolve(instruction) for instruction in message.get("instructions") or []
        ) if program_id
    ]
    inner = [
        program_id
        for group in meta.get("innerInstructions") or []
        for program_id in (
            resolve(instruction) for instruction in group.get("instructions") or []
        )
        if program_id
    ]
    return {
        "top_level_program_ids": top_level,
        "inner_program_ids": inner,
        "pump_program_invoked": PUMP_PROGRAM_ID in top_level or PUMP_PROGRAM_ID in inner,
    }


def _unparsed_target_transactions(block: dict, mint: str) -> list[dict]:
    """Expose transactions touching the mint/curve but lacking a decoded trade event."""
    curve = _bonding_curve_address(mint)
    diagnostics = []
    for index, transaction in enumerate(block.get("transactions") or []):
        tx = transaction.get("transaction") or {}
        signatures = tx.get("signatures") or []
        signature = signatures[0] if signatures else None
        meta = transaction.get("meta") or {}
        logs = meta.get("logMessages") or []
        keys = _account_key_strings(transaction)
        program_info = _transaction_program_ids(transaction)
        top_level_program_ids = program_info["top_level_program_ids"]
        inner_program_ids = program_info["inner_program_ids"]
        decoded = events_from_logs(logs)
        target_events = [
            event for _kind, event in decoded if event.get("mint") == mint
        ]
        mentions_mint = mint in keys or any(mint in line for line in logs)
        mentions_curve = curve in keys
        if (mentions_mint or mentions_curve) and not target_events:
            diagnostics.append({
                "transaction_index": index,
                "signature": signature,
                "account_key_mentions_mint": mint in keys,
                "account_key_mentions_bonding_curve": mentions_curve,
                "log_mentions_mint": any(mint in line for line in logs),
                "log_count": len(logs),
                "no_logs": not bool(logs),
                "instruction_lines": [
                    line for line in logs
                    if line.startswith("Program log: Instruction:")
                ],
                "program_invoke_lines": [
                    line for line in logs if " invoke [" in line
                ][:30],
                "program_log_prefixes": [
                    line[:160] for line in logs
                    if line.startswith("Program log: ")
                ][:20],
                "pump_program_key_present": PUMP_PROGRAM_ID in keys,
                "pump_program_invoked_in_logs": any(
                    PUMP_PROGRAM_ID in line for line in logs
                ),
                "top_level_program_ids": top_level_program_ids,
                "inner_program_ids": inner_program_ids,
                "pump_program_invoked_in_instructions": program_info["pump_program_invoked"],
                "program_data_count": sum(
                    line.startswith("Program data: ") for line in logs
                ),
                "program_data_prefixes": [
                    line[:140] for line in logs
                    if line.startswith("Program data: ")
                ][:10],
                "meta_error": meta.get("err"),
                "successful_without_decoded_trade": meta.get("err") is None,
                "balance_deltas": _target_account_balance_deltas(transaction, mint),
            })
    return diagnostics


def _target_event_transactions(block: dict, mint: str) -> list[dict]:
    """Retain every decoded Pump event for the mint, including create/complete events."""
    diagnostics = []
    for transaction_index, transaction in enumerate(block.get("transactions") or []):
        tx = transaction.get("transaction") or {}
        signatures = tx.get("signatures") or []
        signature = signatures[0] if signatures else None
        meta = transaction.get("meta") or {}
        logs = meta.get("logMessages") or []
        target_events = [
            {"kind": kind, **event}
            for kind, event in events_from_logs(logs)
            if event.get("mint") == mint
        ]
        if not target_events:
            continue
        instruction_lines = [
            line for line in logs
            if line.startswith("Program log: Instruction:")
        ]
        program_data_lines = [
            line for line in logs if line.startswith("Program data: ")
        ]
        known_discriminators = {
            TRADE_EVENT_DISC: "trade",
            CREATE_EVENT_DISC: "create",
            COMPLETE_EVENT_DISC: "complete",
        }
        program_data_diagnostics = []
        for line_index, line in enumerate(program_data_lines):
            encoded = line[len("Program data: "):]
            try:
                raw = base64.b64decode(encoded, validate=True)
                discriminator = raw[:8]
                program_data_diagnostics.append({
                    "line_index": line_index,
                    "discriminator_hex": discriminator.hex(),
                    "known_event_kind": known_discriminators.get(discriminator),
                    "payload_length": len(raw),
                    "payload_prefix_hex": raw[:32].hex(),
                    "base64_prefix": encoded[:48],
                })
            except Exception as exc:
                program_data_diagnostics.append({
                    "line_index": line_index,
                    "decode_error": type(exc).__name__,
                    "base64_prefix": encoded[:48],
                })
        trade_instruction_count = sum(
            any(name in line for name in ("Instruction: Buy", "Instruction: Sell"))
            for line in instruction_lines
        )
        decoded_trade_count = sum(event.get("kind") == "trade" for event in target_events)
        diagnostics.append({
            "transaction_index": transaction_index,
            "signature": signature,
            "meta_error": meta.get("err"),
            **_transaction_program_ids(transaction),
            "events": target_events,
            "instruction_lines": instruction_lines,
            "trade_instruction_log_count": trade_instruction_count,
            "decoded_trade_event_count": decoded_trade_count,
            "instruction_event_count_delta": trade_instruction_count - decoded_trade_count,
            "program_data_count": len(program_data_lines),
            "program_data_diagnostics": program_data_diagnostics,
            "relevant_log_trace": [
                line for line in logs
                if " invoke [" in line
                or line.startswith("Program log: Instruction:")
                or line.startswith("Program data: ")
                or line.endswith(" success")
                or " failed:" in line
            ],
            "balance_deltas": _target_account_balance_deltas(transaction, mint),
        })
    return diagnostics


def _public_rpc_block_with_fallback(slot: int, endpoints: list[str],
                                    retries_per_endpoint: int = 3) -> tuple[dict, str]:
    """Fetch a confirmed block from an independent public RPC with bounded retries."""
    last_error = None
    for endpoint in endpoints:
        for attempt in range(retries_per_endpoint):
            try:
                block = _public_rpc_block(slot, endpoint)
                time.sleep(0.25)
                return block, endpoint
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError) as exc:
                last_error = exc
            if attempt + 1 < retries_per_endpoint:
                time.sleep(min(2 ** attempt, 8))
    raise RuntimeError(
        f"all independent public RPC endpoints failed for slot {slot}: {last_error}"
    )


def _path_between(rows: list[dict], previous_signature: str,
                  next_signature: str) -> dict:
    ordered = sorted(rows, key=lambda row: (
        int(row.get("slot") or 0),
        int(row.get("block_transaction_index") or 0),
        int(row.get("block_event_index") or 0),
    ))
    previous_indices = [
        index for index, row in enumerate(ordered)
        if row.get("signature") == previous_signature
    ]
    next_indices = [
        index for index, row in enumerate(ordered)
        if row.get("signature") == next_signature
    ]
    if not previous_indices or not next_indices:
        return {
            "continuous": False,
            "previous_boundary_found": bool(previous_indices),
            "next_boundary_found": bool(next_indices),
            "gap_edges": [],
        }
    left, right = max(previous_indices), min(next_indices)
    if left >= right:
        return {
            "continuous": False,
            "previous_boundary_found": True,
            "next_boundary_found": True,
            "gap_edges": [{"reason": "canonical_boundary_order_reversed"}],
        }
    segment = ordered[left:right + 1]
    gaps = []
    for previous, current in zip(segment, segment[1:]):
        check = validate_observed_transition(previous, current)
        if not check.get("ok"):
            gaps.append({
                "from_signature": previous.get("signature"),
                "to_signature": current.get("signature"),
                "from_slot": previous.get("slot"),
                "to_slot": current.get("slot"),
                "reason": check.get("reason"),
                "relative_error": check.get("relative_error"),
                "reserve_match": check.get("reserve_match"),
            })
    return {
        "continuous": not gaps,
        "previous_boundary_found": True,
        "next_boundary_found": True,
        "gap_edges": gaps,
        "event_count_in_boundary_path": len(segment),
    }


def audit_candidate_case(case: dict, api_key: str, public_rpcs: list[str],
                         block_cache: dict, delay_seconds: float = 0.15) -> dict:
    if case.get("derivation_error"):
        return {**case, "conclusion": case["derivation_error"]}
    mint = case["mint"]
    first_slot, last_slot = sorted((int(case["previous_slot"]), int(case["next_slot"])))
    if last_slot - first_slot > 32:
        return {**case, "conclusion": "slot_span_exceeds_audit_safety_limit"}
    slots = list(range(first_slot, last_slot + 1))
    helius_rows, public_rows = [], []
    slot_results = []
    for slot in slots:
        cache_key = (slot, "helius")
        if cache_key not in block_cache:
            block_cache[cache_key] = fetch_confirmed_block(
                slot, api_key, delay_seconds=delay_seconds
            )
        helius_block = block_cache[cache_key]
        public_key = (slot, "public")
        if public_key not in block_cache:
            block_cache[public_key] = _public_rpc_block_with_fallback(slot, public_rpcs)
        public_block, public_endpoint = block_cache[public_key]

        launches = {mint: {"symbol": case.get("symbol") or mint[:8]}}
        h_rows, _ = rows_from_block(helius_block, slot, {mint}, launches)
        p_rows, _ = rows_from_block(public_block, slot, {mint}, launches)
        h_unparsed = _unparsed_target_transactions(helius_block, mint)
        p_unparsed = _unparsed_target_transactions(public_block, mint)
        h_target_events = _target_event_transactions(helius_block, mint)
        p_target_events = _target_event_transactions(public_block, mint)
        helius_rows.extend(h_rows)
        public_rows.extend(p_rows)
        h_fp = _block_fingerprints(helius_block, {"mint": mint, "slot": slot})
        p_fp = _block_fingerprints(public_block, {"mint": mint, "slot": slot})
        h_unparsed_signatures = {row.get("signature") for row in h_unparsed}
        p_unparsed_signatures = {row.get("signature") for row in p_unparsed}
        slot_results.append({
            "slot": slot,
            "public_rpc_endpoint": public_endpoint,
            "helius_transaction_count": h_fp["transaction_count"],
            "public_transaction_count": p_fp["transaction_count"],
            "same_transaction_order": (
                h_fp["signature_order_sha256"] == p_fp["signature_order_sha256"]
            ),
            "helius_target_event_count": len(h_rows),
            "public_target_event_count": len(p_rows),
            "same_target_events": [_event_key(x) for x in h_rows] == [_event_key(x) for x in p_rows],
            "helius_unparsed_target_transactions": h_unparsed,
            "public_unparsed_target_transactions": p_unparsed,
            "helius_target_event_transactions": h_target_events,
            "public_target_event_transactions": p_target_events,
            "same_unparsed_target_transaction_signatures": (
                h_unparsed_signatures == p_unparsed_signatures
            ),
            "helius_successful_unparsed_count": sum(
                row["successful_without_decoded_trade"] for row in h_unparsed
            ),
            "public_successful_unparsed_count": sum(
                row["successful_without_decoded_trade"] for row in p_unparsed
            ),
            "helius_events": h_rows,
            "public_events": p_rows,
            "helius_event_programs": [
                {"signature": row.get("signature"),
                 "transaction_index": row.get("block_transaction_index"),
                 "event_index": row.get("block_event_index"),
                 "program_id": row.get("event_program_id"),
                 "side": row.get("side")}
                for row in h_rows
            ],
            "public_event_programs": [
                {"signature": row.get("signature"),
                 "transaction_index": row.get("block_transaction_index"),
                 "event_index": row.get("block_event_index"),
                 "program_id": row.get("event_program_id"),
                 "side": row.get("side")}
                for row in p_rows
            ],
        })

    helius_path = _path_between(
        helius_rows, case["previous_signature"], case["next_signature"]
    )
    public_path = _path_between(
        public_rows, case["previous_signature"], case["next_signature"]
    )
    helius_keys = {_event_key(row) for row in helius_rows}
    public_keys = {_event_key(row) for row in public_rows}
    only_helius = [row for row in helius_rows if _event_key(row) not in public_keys]
    only_public = [row for row in public_rows if _event_key(row) not in helius_keys]

    if public_path["continuous"] and only_public:
        conclusion = "independent_rpc_adds_events_and_reconstructs_continuous_path"
    elif public_path["continuous"] and not only_public:
        conclusion = "both_sources_reconstruct_continuous_path"
    elif not public_path["continuous"] and not only_public and not only_helius:
        conclusion = "both_sources_agree_path_remains_discontinuous"
    elif only_public or only_helius:
        conclusion = "rpc_sources_disagree_path_requires_manual_review"
    else:
        conclusion = "independent_path_unresolved"

    return {
        **case,
        "slots": slot_results,
        "helius_boundary_path": helius_path,
        "public_rpc_boundary_path": public_path,
        "events_only_in_helius": only_helius,
        "events_only_in_public_rpc": only_public,
        "conclusion": conclusion,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run15-data", required=True)
    parser.add_argument("--run17-data", required=True)
    parser.add_argument("--run15-candidates", required=True)
    parser.add_argument("--run17-candidates", required=True)
    parser.add_argument("--out", default="./report")
    parser.add_argument("--delay", type=float, default=0.15)
    parser.add_argument("--entry-delay", type=float, default=0.5)
    args = parser.parse_args()
    api_key = os.environ.get("HELIUS_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("HELIUS_API_KEY is required for confirmed-block gap audit")
    public_rpcs = [
        endpoint.strip() for endpoint in os.environ.get(
            "SOLANA_PUBLIC_RPC_URLS",
            "https://solana-rpc.publicnode.com,https://api.mainnet-beta.solana.com",
        ).split(",") if endpoint.strip()
    ]

    cases = (
        derive_first_gap_cases(args.run15_data, args.run15_candidates, "run15", args.entry_delay)
        + derive_first_gap_cases(args.run17_data, args.run17_candidates, "run17", args.entry_delay)
    )
    block_cache = {}
    results = []
    for case in cases:
        try:
            results.append(audit_candidate_case(
                case, api_key, public_rpcs, block_cache, args.delay
            ))
        except Exception as exc:
            results.append({
                **case,
                "audit_error": f"{type(exc).__name__}: {exc}",
                "conclusion": "confirmed_block_unavailable",
            })

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "sniper_candidate_entry_gap_audit.json"),
              "w", encoding="utf-8") as handle:
        json.dump({
            "model": "candidate entry first-failure confirmed-block audit",
            "read_only": True,
            "candidate_gap_count": len(cases),
            "audited_case_count": len(results),
            "unique_block_count": len({
                slot for case in cases if not case.get("derivation_error")
                for slot in range(min(case["previous_slot"], case["next_slot"]), max(case["previous_slot"], case["next_slot"]) + 1)
            }),
            "results": results,
        }, handle, indent=2)

    lines = [
        "# Sniper candidate-entry reserve-gap audit", "",
        "> First failing entry-pending transition only; confirmed-block comparison; read-only.", "",
        "| Run | Symbol | Mint | Boundary slots | Helius path continuous | Public RPC path continuous | Events only public | Conclusion |",
        "|---|---|---|---|---:|---:|---:|---|",
    ]
    for row in results:
        lines.append(
            f"| {row.get('run')} | {row.get('symbol')} | {row.get('mint')} | "
            f"{row.get('previous_slot')}→{row.get('next_slot')} | "
            f"{(row.get('helius_boundary_path') or {}).get('continuous', False)} | "
            f"{(row.get('public_rpc_boundary_path') or {}).get('continuous', False)} | "
            f"{len(row.get('events_only_in_public_rpc', []))} | {row.get('conclusion')} |"
        )
    for row in results:
        lines += ["", f"## {row.get('run')} — {row.get('symbol')} ({row.get('mint')})", ""]
        lines.append(
            f"- Entry sequence: {row.get('entry_sequence')}; entry signature: {row.get('entry_signature')}"
        )
        lines.append(
            f"- Failed transition: {row.get('previous_signature')} → {row.get('next_signature')}"
        )
        lines.append(f"- Original observed relative error: {row.get('relative_error')}")
        if row.get("audit_error") or row.get("derivation_error"):
            lines.append(f"- Audit/derivation issue: {row.get('audit_error') or row.get('derivation_error')}")
            continue
        lines.append(
            f"- Helius boundary path: {(row.get('helius_boundary_path') or {}).get('continuous')}; "
            f"public RPC boundary path: {(row.get('public_rpc_boundary_path') or {}).get('continuous')}"
        )
        for slot in row.get("slots", []):
            for provider in ("helius", "public"):
                for tx in slot.get(f"{provider}_target_event_transactions", []):
                    lines.append(
                        f"  - {provider} transaction programs: top-level={tx.get('top_level_program_ids')}, "
                        f"inner={tx.get('inner_program_ids')}, Pump invoked={tx.get('pump_program_invoked')}"
                    )
                    for event in tx.get("events", []):
                        lines.append(
                            f"- {provider} decoded {event.get('kind')} event in tx#{tx['transaction_index']} "
                            f"{tx.get('signature')}: ix={event.get('ix_name')}, "
                            f"side={event.get('is_buy')}, vSOL={event.get('virtual_sol_reserves')}, "
                            f"vToken={event.get('virtual_token_reserves')}, "
                            f"meta_error={tx.get('meta_error')}"
                        )
                    if tx.get("instruction_event_count_delta"):
                        lines.append(
                            f"  - Instruction/event mismatch: buy/sell instruction logs="
                            f"{tx['trade_instruction_log_count']}, decoded trade events="
                            f"{tx['decoded_trade_event_count']}, "
                            f"delta={tx['instruction_event_count_delta']}"
                        )
                    for diagnostic in tx.get("program_data_diagnostics", []):
                        lines.append(
                            f"  - Program data #{diagnostic['line_index']}: "
                            f"discriminator={diagnostic.get('discriminator_hex')}, "
                            f"known_kind={diagnostic.get('known_event_kind')}, "
                            f"payload_bytes={diagnostic.get('payload_length')}, "
                            f"prefix={diagnostic.get('base64_prefix')}"
                        )
                    if tx.get("instruction_event_count_delta"):
                        lines.extend(
                            f"  - Trace: {line}" for line in tx.get("relevant_log_trace", [])
                        )
                    for cpi in tx.get("balance_deltas", {}).get("event_cpi_diagnostics", []):
                        lines.append(
                            f"  - Event CPI outer_ix={cpi['outer_instruction_index']} "
                            f"inner_ix={cpi['instruction_index']}: "
                            f"Anchor event={cpi.get('is_anchor_event_cpi')}, "
                            f"kind={cpi.get('event_kind')}, "
                            f"discriminator={cpi.get('event_discriminator_hex')}, "
                            f"decoded={bool(cpi.get('decoded_event'))}, "
                            f"decode_error={cpi.get('decode_error')}"
                        )
            lines.append(
                f"- Slot {slot['slot']}: transaction order matches={slot['same_transaction_order']}; "
                f"target events match={slot['same_target_events']}; "
                f"Helius/public target events={slot['helius_target_event_count']}/{slot['public_target_event_count']}; "
                f"public endpoint={slot['public_rpc_endpoint']}; "
                f"successful unparsed mint/curve txs Helius/Public="
                f"{slot['helius_successful_unparsed_count']}/{slot['public_successful_unparsed_count']}"
            )
            for provider in ("helius", "public"):
                for tx in slot[f"{provider}_unparsed_target_transactions"]:
                    lines.append(
                        f"  - {provider} unparsed target-account tx#{tx['transaction_index']} "
                        f"{tx.get('signature')}: logs={tx['log_count']}, "
                        f"instructions={tx['instruction_lines']}, "
                        f"Pump key/log/instruction="
                        f"{tx['pump_program_key_present']}/"
                        f"{tx['pump_program_invoked_in_logs']}/"
                        f"{tx['pump_program_invoked_in_instructions']}, "
                        f"top-level programs={tx['top_level_program_ids']}, "
                        f"inner programs={tx['inner_program_ids']}, "
                        f"program invokes={tx['program_invoke_lines']}, "
                        f"meta_error={tx['meta_error']}"
                    )
        for boundary_name in ("previous_signature", "next_signature"):
            boundary_signature = row.get(boundary_name)
            if boundary_signature:
                h_programs = [
                    event for slot in row.get("slots", [])
                    for event in slot.get("helius_event_programs", [])
                    if event.get("signature") == boundary_signature
                ]
                p_programs = [
                    event for slot in row.get("slots", [])
                    for event in slot.get("public_event_programs", [])
                    if event.get("signature") == boundary_signature
                ]
                lines.append(
                    f"- {boundary_name} event programs Helius/PublicNode: "
                    f"{[event.get('program_id') for event in h_programs]} / "
                    f"{[event.get('program_id') for event in p_programs]}"
                )
        for event in row.get("events_only_in_public_rpc", []):
            lines.append(
                f"- Public-only event: slot {event.get('slot')} tx#{event.get('block_transaction_index')} "
                f"{event.get('signature')} {event.get('side')} SOL={event.get('sol_amount_raw')} "
                f"tokens={event.get('token_amount_raw')} virtual SOL={event.get('virtual_sol_reserves_raw')} "
                f"virtual tokens={event.get('virtual_token_reserves_raw')}"
            )
        for edge in (row.get("public_rpc_boundary_path") or {}).get("gap_edges", []):
            lines.append(
                f"- Public RPC remaining gap: {edge.get('from_signature')} → {edge.get('to_signature')} "
                f"({edge.get('reason')}, relative error={edge.get('relative_error')})"
            )
    with open(os.path.join(args.out, "sniper_candidate_entry_gap_audit.md"),
              "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
