"""Audit canonical direct stETH transfers using transaction-indexed archive views."""
import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from eth_utils import keccak
from run_historical import RPC, RECEIPT_RPC, TOPICS, rpc

TOKEN = "0xae7ab96520de3a18e5e111b5eaab095312d7fe84"
SHARES_EVENT = "0x" + keccak(text="TransferShares(address,address,uint256)").hex()
FIRST, LAST = 20_000_000, 20_002_047


def read_holders(block, index, holders):
    queries = [{"to": TOKEN, "data": "0x" + keccak(text=method)[:4].hex() + addr[2:].zfill(64)}
               for method in ("balanceOf(address)", "sharesOf(address)") for addr in holders]
    result = rpc(RPC, "eth_callMany", [[{"transactions": queries}],
                 {"blockNumber": block, "transactionIndex": index}])[0]
    if len(result) != 4:
        raise ValueError("Incomplete historical view")
    return [int(item["value"], 16) for item in result]


def observe(tx):
    receipt = rpc(RECEIPT_RPC, "eth_getTransactionReceipt", [tx["hash"]])
    data = tx["input"]
    sender, recipient = tx["from"].lower(), "0x" + data[34:74]
    amount = int(data[74:], 16)
    assert receipt["status"] == "0x1" and receipt["transactionHash"] == tx["hash"]
    assert receipt["blockHash"] == tx["blockHash"] and receipt["transactionIndex"] == tx["transactionIndex"]
    index = int(tx["transactionIndex"], 16)
    before, after = [read_holders(tx["blockNumber"], i, (sender, recipient)) for i in (index, index+1)]
    shares = after[3] - before[3]
    topics = ["0x" + a[2:].zfill(64) for a in (sender, recipient)]
    events = {log["topics"][0]: int(log["data"], 16) for log in receipt["logs"]
              if log["address"].lower() == TOKEN and log["topics"][1:] == topics}
    if shares != before[2] - after[2] or shares != events[SHARES_EVENT]:
        raise ValueError(f"{tx['hash']}: before={before}, after={after}, TransferShares={events[SHARES_EVENT]}")
    assert events[TOPICS["Transfer"]] == amount
    debit, credit = before[0] - after[0], after[1] - before[1]
    return {"tx_hash": tx["hash"], "block": int(tx["blockNumber"], 16), "block_hash": tx["blockHash"],
            "index": index, "sender": sender, "recipient": recipient, "calldata": data, "amount": amount,
            "pre_balances_and_shares": before, "post_balances_and_shares": after,
            "transfer_event_amount": events[TOPICS["Transfer"]], "transfer_shares": shares,
            "debit": debit, "credit": credit, "receipt_shortfall": amount-credit,
            "exact_debit_min_receipt_pass": debit == amount and credit >= amount}


def main(out):
    logs = []
    for start in range(FIRST,LAST+1,512):
        logs.extend(rpc(RECEIPT_RPC, "eth_getLogs", [{"address": TOKEN, "fromBlock": hex(start),
                    "toBlock": hex(min(start+511,LAST)), "topics": [TOPICS["Transfer"]]}]))
    hashes = list(dict.fromkeys(log["transactionHash"] for log in logs))
    with ThreadPoolExecutor(max_workers=8) as pool:
        transactions = list(pool.map(lambda h: rpc(RPC, "eth_getTransactionByHash", [h]), hashes))
        assert [tx["hash"] for tx in transactions] == hashes
        selected = [tx for tx in transactions if tx["to"] and tx["to"].lower() == TOKEN
                    and tx["input"][:10] == "0xa9059cbb" and len(tx["input"]) == 138
                    and tx["from"].lower() != "0x"+tx["input"][34:74] and int(tx["input"][74:], 16) > 0]
        rows = list(pool.map(observe, selected))
    out.mkdir(parents=True, exist_ok=True)
    (out/"observations.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows), encoding="utf8")
    summary = {"window": [FIRST, LAST], "transfer_event_transactions": len(hashes), "selected": len(rows),
               "receipt_shortfall_in_base_units": dict(Counter(r["receipt_shortfall"] for r in rows)),
               "exact_debit_min_receipt_rejected": sum(not r["exact_debit_min_receipt_pass"] for r in rows),
               "zero_share_transfers": sum(r["transfer_shares"] == 0 for r in rows),
               "positive_share_receipt_shortfalls": sum(r["transfer_shares"]>0 and r["credit"]<r["amount"] for r in rows),
               "archive_views": RPC, "receipt_and_log_source": RECEIPT_RPC}
    (out/"summary.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf8")
    print(summary)


def check_dataset(path, out):
    """Bind dataset labels to top-level canonical transactions before inclusion."""
    with path.open(encoding="utf8") as file:
        labeled = [json.loads(line) for line in file if TOKEN in line.lower()]
    selected = {r["tx_hash"]:r["metadata"] for r in labeled if
                r["metadata"]["contract_address"].lower() == TOKEN and
                r["metadata"]["input_data"][:10].lower() == "0xa9059cbb"}
    records = []
    for h, meta in selected.items():
        tx = rpc(RPC,"eth_getTransactionByHash",[h])
        assert tx["hash"] == h
        records.append({"tx_hash":h, "dataset_to":TOKEN, "dataset_calldata":meta["input_data"],
                        "top_level_to":tx["to"], "top_level_selector":tx["input"][:10],
                        "payload_matches": tx["to"].lower() == TOKEN and tx["input"] == meta["input_data"].lower()})
    out.mkdir(parents=True,exist_ok=True)
    (out/"dataset_screen.json").write_text(json.dumps(records,indent=2)+"\n",encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results")/"steth_history")
    parser.add_argument("--screen-intent2tx", type=Path, help="Check the pinned split's top-level stETH labels")
    args = parser.parse_args()
    if args.screen_intent2tx:
        check_dataset(args.screen_intent2tx,args.out)
    else:
        main(args.out)
