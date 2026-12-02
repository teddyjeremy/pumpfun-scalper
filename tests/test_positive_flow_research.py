from scripts.positive_flow_research import rolling_rows
from scripts.paired_latency_replay import replay_lane


def tx(mint, sig, slot, observed, price, buyers, buy, sell, reserve_sol=100.0,
       creator_sell=False):
    return {
        "mint": mint, "signature": sig, "slot": slot,
        "observed_at_epoch": observed, "final_price_sol": price,
        "buyer_wallets": buyers, "buyer_count": len(buyers),
        "buy_count": 1 if buy else 0, "buy_sol": buy, "sell_sol": sell,
        "net_buy_sol": buy - sell, "creator_sell": creator_sell,
        "final_virtual_sol_reserves_raw": int(reserve_sol * 1e9),
    }


def test_rolling_flow_aggregates_distinct_buyers_and_persistent_net_pressure():
    rows = [
        tx("M", "a", 1, 100.0, 1.00, ["A"], 0.30, 0.00),
        tx("M", "b", 2, 100.5, 1.02, ["B"], 0.30, 0.05),
    ]
    result = rolling_rows(
        rows, 1.0, min_buyers=2, max_sell_ratio=0.25,
        min_net_buy_sol=0.50, min_reserve_fraction=0.005,
    )
    last = result[-1]
    assert last["buyer_wallets"] == ["A", "B"]
    assert last["rolling_flow_net_buy_sol"] == 0.55
    assert last["rolling_flow_gate_pass"] is True


def test_rolling_flow_rejects_sell_pressure_and_creator_selling():
    rows = [
        tx("M", "a", 1, 100.0, 1.00, ["A"], 0.30, 0.00),
        tx("M", "b", 2, 100.5, 1.02, ["B"], 0.20, 0.15, creator_sell=True),
    ]
    result = rolling_rows(
        rows, 1.0, min_buyers=2, max_sell_ratio=0.25,
        min_net_buy_sol=0.10, min_reserve_fraction=0.001,
    )
    assert result[-1]["rolling_flow_gate_pass"] is False


def test_rolling_flow_does_not_use_future_or_expired_transactions():
    rows = [
        tx("M", "a", 1, 100.0, 1.00, ["A"], 0.30, 0.00),
        tx("M", "b", 2, 102.0, 1.02, ["B"], 0.30, 0.00),
    ]
    result = rolling_rows(
        rows, 1.0, min_buyers=2, max_sell_ratio=0.25,
        min_net_buy_sol=0.10, min_reserve_fraction=0.001,
    )
    assert result[-1]["rolling_flow_buyer_count"] == 1



def test_rolling_flow_uses_wallet_buy_sol_when_buyer_wallet_list_is_empty():
    first = tx("M", "a", 1, 100.0, 1.00, [], 0.30, 0.00)
    first["wallet_buy_sol"] = {"A": 0.30}
    second = tx("M", "b", 2, 100.5, 1.02, [], 0.30, 0.00)
    second["wallet_buy_sol"] = {"B": 0.30}
    result = rolling_rows(
        [first, second], 1.0, min_buyers=2, max_sell_ratio=0.25,
        min_net_buy_sol=0.50, min_reserve_fraction=0.005,
    )
    assert result[-1]["buyer_wallets"] == ["A", "B"]
    assert result[-1]["rolling_flow_gate_pass"] is True



def test_replay_refreshes_buyer_breadth_while_confirmation_window_is_open():
    first = tx("M", "a", 1, 100.0, 1.00, ["A"], 0.30, 0.00)
    first["rolling_flow_window_seconds"] = 1.0
    first["rolling_flow_gate_pass"] = False
    second = tx("M", "b", 2, 100.5, 1.02, ["A", "B"], 0.30, 0.00)
    second["rolling_flow_window_seconds"] = 1.0
    second["rolling_flow_gate_pass"] = True
    replay = replay_lane(
        [first, second], latency_seconds=0.5, wallet_loss_guard=False,
        positive_entry_flow=True,
    )
    assert len(replay["entries"]) == 1
    assert replay["entries"][0]["signal_buyer_count"] == 2
