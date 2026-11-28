from pumpbot.sniper_reserve_gap_audit import GAPS, _block_fingerprints, _bonding_curve_address, audit_block


def test_gap_audit_flags_mint_transactions_without_decoded_trade_events():
    case = GAPS[1]
    mint = case["mint"]
    curve = _bonding_curve_address(mint)
    block = {
        "blockTime": 1795875989,
        "parentSlot": 474986379,
        "transactions": [
            {
                "transaction": {
                    "signatures": [case["previous_signature"]],
                    "message": {"accountKeys": [mint, curve]},
                },
                "meta": {"logMessages": [], "err": None},
            },
            {
                "transaction": {
                    "signatures": ["intervening-signature"],
                    "message": {"accountKeys": [mint]},
                },
                "meta": {"logMessages": [], "err": None},
            },
            {
                "transaction": {
                    "signatures": [case["next_signature"]],
                    "message": {"accountKeys": [mint]},
                },
                "meta": {"logMessages": [], "err": None},
            },
        ],
    }

    result = audit_block(block, case)
    assert result["both_boundary_signatures_confirmed"] is True
    assert result["previous_signature_confirmed_index"] == 0
    assert result["next_signature_confirmed_index"] == 2
    assert result["transactions_without_logs_near_gap"] == [1]
    assert result["bonding_curve"] == curve
    assert len(result["target_mint_transactions_without_decoded_trade_event"]) == 3
    assert [row["account_key_mentions_bonding_curve"] for row in result["target_mint_transactions_without_decoded_trade_event"]] == [True, False, False]
    assert result["canonical_path_continuous"] is False
    assert result["conclusion"] == "canonical_path_still_has_gap_or_boundary_signature_missing"


def test_block_fingerprint_detects_canonical_transaction_order_change():
    case = GAPS[0]
    block_a = {
        "transactions": [
            {"transaction": {"signatures": ["sig-a"], "message": {"accountKeys": []}}, "meta": {"logMessages": []}},
            {"transaction": {"signatures": ["sig-b"], "message": {"accountKeys": []}}, "meta": {"logMessages": []}},
        ]
    }
    block_b = {
        "transactions": [
            {"transaction": {"signatures": ["sig-b"], "message": {"accountKeys": []}}, "meta": {"logMessages": []}},
            {"transaction": {"signatures": ["sig-a"], "message": {"accountKeys": []}}, "meta": {"logMessages": []}},
        ]
    }
    assert _block_fingerprints(block_a, case)["signature_order_sha256"] != _block_fingerprints(block_b, case)["signature_order_sha256"]


def test_reserve_gap_audit_includes_post_cpi_simulation_path_errors():
    from pumpbot.sniper_reserve_gap_audit import GAPS

    by_mint = {case["mint"]: case for case in GAPS}
    frog = by_mint["G26dnSXYHeNe7av3csoddg2AHDAMeJ3rxbPjCj6npump"]
    freefall = by_mint["GMHegGzw1WZ5vyAsw3FFPoqB5iL3Gfy8vSmUfMxwpump"]

    assert frog["run"] == "run15"
    assert frog["slot"] == 474668048
    assert frog["previous_observation_sequence"] == 44511
    assert frog["next_observation_sequence"] == 44512

    assert freefall["run"] == "run17"
    assert freefall["slot"] == 474991353
    assert freefall["previous_observation_sequence"] == 167837
    assert freefall["next_observation_sequence"] == 167838
