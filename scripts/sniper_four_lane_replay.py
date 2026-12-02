#!/usr/bin/env python3
"""Causal replay of the four paper lanes over the recorded actionable feed sequence."""
from __future__ import annotations
import argparse, json, os, sys
from collections import defaultdict

# Running this file as ``python scripts/...`` puts scripts/ rather than the
# repository root on sys.path. Make package imports deterministic in CI.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from pumpbot.four_lane_adapters import make_default_adapters
from pumpbot.four_lane_paper_observer import FourLanePaperObserver
from pumpbot.live_exec_sim import VirtualWallet

def read_jsonl(path):
    rows=[]
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row=json.loads(line)
                    if isinstance(row,dict): rows.append(row)
                except json.JSONDecodeError:
                    continue
    return rows

def replay(data_dir, out_dir, stake_usd=1.0, starting_wallet_usd=10.0, gas_usd=0.0285,
           source_mode="actionable_dispatch", max_feed_age_seconds=3.0):
    with open(os.path.join(data_dir,"sol_usd_snapshot.json"),encoding="utf-8") as f:
        sol_usd=float(json.load(f)["sol_usd"])
    if sol_usd<=0 or stake_usd<=0 or starting_wallet_usd<=0 or gas_usd<0:
        raise ValueError("invalid SOL/USD, stake, wallet or gas assumption")
    summaries=defaultdict(list)
    for row in read_jsonl(os.path.join(data_dir,"sniper_transactions_sniper.jsonl")):
        if row.get("signature"): summaries[str(row["signature"])].append(row)
    events=defaultdict(list)
    for row in read_jsonl(os.path.join(data_dir,"sniper_canonical_events_sniper.jsonl")):
        if row.get("signature") and isinstance(row.get("payload"),dict):
            events[str(row["signature"])].append((int(row.get("event_index") or 0),
                str(row.get("event_type") or ""),row["payload"]))
    if source_mode == "actionable_dispatch":
        dispatches=[r for r in read_jsonl(os.path.join(data_dir,"sniper_four_lane_dispatch_sniper.jsonl"))
                    if r.get("execution_status")=="applied"]
        dispatches.sort(key=lambda r:(int(r.get("observer_sequence") or 0),int(r.get("dispatch_slot") or 0)))
    elif source_mode == "websocket_arrival":
        # Counterfactual: process the decoded processed-WebSocket notification
        # at its actual arrival time, rather than when confirmed-block recovery
        # eventually catches up. Keep only notifications inside the live age gate.
        dispatches=[]
        for sig, rows in summaries.items():
            arrivals=[float(row["feed_received_at_epoch"]) for row in rows
                      if isinstance(row.get("feed_received_at_epoch"),(int,float))]
            ages=[float(row["feed_latency_seconds"]) for row in rows
                  if isinstance(row.get("feed_latency_seconds"),(int,float))]
            if len(arrivals)!=len(rows) or len(ages)!=len(rows) or not rows:
                continue
            if min(ages)<-2.0 or max(ages)>max_feed_age_seconds:
                continue
            dispatches.append({
                "signature":sig,
                "dispatch_slot":int(rows[0].get("slot") or 0),
                "dispatch_received_ms":int(max(arrivals)*1000),
                "source_feed_age_seconds":max(ages),
            })
        dispatches.sort(key=lambda r:(int(r["dispatch_received_ms"]),int(r["dispatch_slot"]),r["signature"]))
        for index, row in enumerate(dispatches, start=1):
            row["observer_sequence"]=index
    else:
        raise ValueError("source_mode must be actionable_dispatch or websocket_arrival")
    delay=max(1,int(float(os.environ.get("SNIPER_ENTRY_CONFIRM_SECONDS","3"))*100))
    tp=float(os.environ.get("SNIPER_TAKE_PROFIT","0.20"))
    sl=float(os.environ.get("SNIPER_STOP_LOSS","0.12"))
    hold=int(float(os.environ.get("SNIPER_MAX_HOLD_SECONDS","30"))*1000)
    stake_sol, wallet_sol=stake_usd/sol_usd, starting_wallet_usd/sol_usd
    gas_sol=(gas_usd/2)/sol_usd
    entry_window_seconds=float(os.environ.get("SNIPER_ENTRY_WINDOW_SECONDS","30"))
    base_adapters=make_default_adapters(stake=stake_sol,delay_ms=delay,take_profit=tp,
        stop_loss=sl,max_hold_ms=hold,min_buyers=2,lane_a_max_hold_ms=10000)
    wallets={lane:VirtualWallet(lane,wallet_sol,gas_quote=gas_sol) for lane in "ABCD"}
    observer=FourLanePaperObserver(base_adapters,wallets,entry_window_seconds=entry_window_seconds)
    seen=set(); previous=0; replayed=0; skipped=defaultdict(int)
    last_received_ms=0
    for d in dispatches:
        sig=str(d.get("signature") or "")
        if not sig or sig in seen:
            skipped["duplicate_or_missing_signature"]+=1; continue
        seen.add(sig)
        seq=int(d.get("observer_sequence") or 0)
        slot=int(d.get("dispatch_slot") or d.get("source_slot") or 0)
        received=int(d.get("dispatch_received_ms") or 0)
        raw=sorted(events.get(sig,[]),key=lambda x:x[0])
        txs=summaries.get(sig,[])
        if not raw or not txs or slot<=0 or received<=0:
            skipped["missing_replay_inputs"]+=1; continue
        if seq<=previous:
            skipped["non_increasing_observer_sequence"]+=1; continue
        if source_mode == "websocket_arrival" and slot < observer.last_slot:
            skipped["out_of_order_websocket_slot"]+=1; previous=seq; continue
        previous=seq
        # Bind the actual source notification time in websocket mode; the
        # canonical-dispatch mode uses the recorded confirmed-processing time.
        txs=[{**row,"received_ms":received,"slot":slot} for row in txs]
        try:
            observer.timer_tick(received)
            observer.process_transaction(
                txs,[(kind,payload) for _,kind,payload in raw],
                sig,slot,received,
                trust_received_time=(source_mode == "websocket_arrival"),
            )
        except (ValueError,RuntimeError):
            skipped["observer_rejected_input"]+=1; continue
        replayed+=1
        last_received_ms=max(last_received_ms,received)
    if last_received_ms:
        max_order_lifetime=max(
            int(getattr(adapter,"expires_ms",3000)) + int(getattr(adapter,"delay_ms",delay))
            for adapter in base_adapters.values()
        )
        observer.timer_tick(last_received_ms + max_order_lifetime + 1)
    lanes={}
    for lane,wallet in wallets.items():
        state=wallet.snapshot()
        exits=[x for x in state["fills"] if x.get("side")=="sell"]
        pnls=[float(x.get("pnl_quote") or 0) for x in exits]
        wins=sum(x>0 for x in pnls)
        lanes[lane]={"starting_wallet_usd":starting_wallet_usd,
            "ending_wallet_usd":round(state["balance"]*sol_usd,8),
            "realized_net_pnl_usd":round(state["realized"]*sol_usd,8),
            "closed_trades":len(exits),"wins":wins,"losses":len(exits)-wins,
            "win_rate":round(wins/len(exits),6) if exits else None,
            "open_position":state["position"],"pending_order":state["pending"],
            "orders":state["orders"],"fills":state["fills"]}
    result={"schema_version":1,"paper_only":True,
        "replay_model":("causal four-lane observer over confirmed actionable canonical dispatches" if source_mode == "actionable_dispatch" else "counterfactual four-lane observer over original WebSocket arrival times"),
        "source_mode":source_mode,"max_feed_age_seconds":max_feed_age_seconds,
        "sol_usd":sol_usd,"stake_usd":stake_usd,"starting_wallet_usd_per_lane":starting_wallet_usd,
        "gas_usd_round_trip":gas_usd,"entry_delay_ms":delay,"take_profit":tp,
        "stop_loss":sl,"max_hold_ms":hold,"entry_decision_window_seconds":entry_window_seconds,"actionable_dispatch_records":len(dispatches),
        "replayed_transactions":replayed,"skipped":dict(skipped),"lanes":lanes,
        "limitations":[
          "Only transactions actually dispatched as actionable in the source capture are replayed; stale-feed transactions remain excluded.",
          "Recorded strategy-availability timestamps and confirmed slots are preserved, but this is not a Solana leader/inclusion simulator.",
          "Virtual reserve fills are counterfactual reference fills; priority bidding, network inclusion probability and real failed transactions are not observed.",
          "Same-slot order is inherited from the recorded forward observer sequence.",
          "New entries are restricted to the configured launch-age window; pending orders and open positions continue to receive later events.",
          "The separate outcome tape is not exposed to entry signals.",
          *(["WebSocket-arrival mode is a counterfactual for immediate processing of processed logsSubscribe notifications; it is not the old confirmed-block recovery dispatch path."] if source_mode == "websocket_arrival" else [])]}
    os.makedirs(out_dir,exist_ok=True)
    with open(os.path.join(out_dir,"four_lane_forward_replay.json"),"w",encoding="utf-8") as f:
        json.dump(result,f,indent=2,sort_keys=True); f.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k!="lanes"},indent=2))
    for lane,x in lanes.items():
        print(f"{lane}: closed={x['closed_trades']} W/L={x['wins']}/{x['losses']} net=${x['realized_net_pnl_usd']:.6f}")
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--data-dir",default="./data"); p.add_argument("--out",default="./report")
    p.add_argument("--stake-usd",type=float,default=1.0)
    p.add_argument("--starting-wallet-usd",type=float,default=10.0)
    p.add_argument("--gas-usd",type=float,default=0.0285)
    p.add_argument("--source-mode",choices=["actionable_dispatch","websocket_arrival"],default="actionable_dispatch")
    p.add_argument("--max-feed-age-seconds",type=float,default=3.0)
    a=p.parse_args()
    replay(a.data_dir,a.out,a.stake_usd,a.starting_wallet_usd,a.gas_usd,
           a.source_mode,a.max_feed_age_seconds)

if __name__=="__main__": main()
