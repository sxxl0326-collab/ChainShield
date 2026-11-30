"""Read-only archival EVM replay of supported Intent2Tx reference transactions."""

import argparse
import hashlib
import json
import random
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from eth_abi import decode
from eth_utils import keccak


RPC = "https://eth.drpc.org"
RECEIPT_RPC = "https://rpc.mevblocker.io"
DATASET = "https://huggingface.co/datasets/Intent2Tx/web3_intents_to_ethereum_transactions/tree/4d32d20c9e3363a1433e66fa658e948e73341aa8"
WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"
DAI = "0x6b175474e89094c44da98b954eedeac495271d0f"
ROUTER = "0x7a250d5630b4cf539739df2c5dacb4c659f2488d"
# Canonical WETH9 and Maker DAI mainnet storage layouts.
TOKENS = {WETH: ("WETH", 3, 4), DAI: ("DAI", 2, 3)}
TOPICS = {name: "0x" + keccak(text=f"{name}(address,address,uint256)").hex()
          for name in ("Transfer", "Approval")}
SELECTORS = {"0xa9059cbb": "transfer", "0x095ea7b3": "approve",
             "0x38ed1739": "exact-input", "0x8803dbee": "exact-output"}


def rpc(url, method, params):
    request = Request(url, data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                      headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=25) as response:
                reply = json.load(response)
            if "error" not in reply and reply.get("result") is not None:
                return reply["result"]
            error = reply.get("error", {"message": "null result"})
            if error.get("code") not in (-32000, -32005, -32603, 429):
                raise RuntimeError(str(error))
        except (HTTPError, URLError, TimeoutError, HTTPException, json.JSONDecodeError, OSError) as exc:
            error = exc
        if attempt < 4:
            time.sleep(min(6, 0.5 * 2**attempt))
    raise RuntimeError(f"{method}: {error}")


def samples(path):
    strata = defaultdict(dict)
    counts = Counter()
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for line in stream:
            digest.update(line)
            counts["dataset_rows"] += 1
            row = json.loads(line)
            metadata = row["metadata"]
            contract = metadata["contract_address"].lower()
            wallet = metadata["from"].lower()
            calldata = metadata["input_data"].lower()
            operation = SELECTORS.get(calldata[:10])
            if not operation:
                continue
            try:
                arguments = bytes.fromhex(calldata[10:])
                if contract in TOKENS and operation in ("transfer", "approve"):
                    target, amount = decode(["address", "uint256"], arguments)
                    if operation == "transfer" and (not amount or wallet == target):
                        continue
                    tier = f"{TOKENS[contract][0]}/{operation}"
                    policy = {"target": target, "amount": amount}
                elif contract == ROUTER and operation in ("exact-input", "exact-output"):
                    amount, bound, route, target, _ = decode(
                        ["uint256", "uint256", "address[]", "address", "uint256"], arguments)
                    if not 2 <= len(route) <= 3 or route[0] == route[-1] or not all(t in TOKENS for t in route):
                        continue
                    tier = operation
                    policy = {"target": target, "amount": amount, "bound": bound, "route": route}
                else:
                    continue
            except (ValueError, IndexError):
                continue
            tx = row["tx_hash"].lower()
            strata[tier][tx] = {"tx_hash": tx, "operation": operation, "tier": tier,
                                "wallet": wallet, "to": contract, "calldata": calldata,
                                "intent_text": metadata["intent"], "policy": policy,
                                "dataset_time": metadata["block_time"]}
    selected = []
    for tier, matching in sorted(strata.items()):
        counts[tier] = len(matching)
        draws = random.Random(f"20261128/{tier}").sample(sorted(matching), min(64, len(matching)))
        selected.extend(matching[tx] for tx in draws)
    random.Random(20261128).shuffle(selected)
    return selected, dict(counts), digest.hexdigest()


def mapping_slot(address, slot):
    slot_word = slot.to_bytes(32, "big") if isinstance(slot, int) else bytes.fromhex(slot[2:])
    return "0x" + keccak(bytes.fromhex(address[2:]).rjust(32, b"\0") + slot_word).hex()


def storage_pair(diff, token, slot):
    before = diff["pre"].get(token, {}).get("storage", {}).get(slot)
    after = diff["post"].get(token, {}).get("storage", {}).get(slot)
    if before is None and after is None:
        return None
    return int(before or "0x0", 16), int(after or "0x0", 16)


def log_key(log):
    return log["address"].lower(), tuple(topic.lower() for topic in log["topics"]), log["data"].lower()


def trace_logs(node):
    if "error" in node:
        return
    yield from node.get("logs", ())
    for child in node.get("calls", ()):
        yield from trace_logs(child)


def delta(diff, token, holder):
    values = storage_pair(diff, token, mapping_slot(holder, TOKENS[token][1]))
    return 0 if values is None else values[1] - values[0]


def replay(row, rpc_url, receipt_url):
    tx, token, wallet = row["tx_hash"], row["to"], row["wallet"]
    target, amount = row["policy"]["target"], row["policy"]["amount"]
    operation = row["operation"]
    try:
        call = rpc(rpc_url, "debug_traceTransaction", [tx, {"tracer": "callTracer", "tracerConfig": {"withLog": True}}])
        diff = rpc(rpc_url, "debug_traceTransaction", [tx, {"tracer": "prestateTracer", "tracerConfig": {"diffMode": True}}])
        try:
            receipt = rpc(receipt_url, "eth_getTransactionReceipt", [tx])
        except RuntimeError:
            receipt = rpc(rpc_url, "eth_getTransactionReceipt", [tx])
        trace_receipt_match = Counter(map(log_key, trace_logs(call))) == Counter(map(log_key, receipt["logs"]))
        bound_payload = (call["input"].lower() == row["calldata"] and
                         call["from"].lower() == receipt["from"].lower() == wallet and
                         call["to"].lower() == receipt["to"].lower() == token and
                         receipt["transactionHash"].lower() == tx and int(call["value"], 16) == 0)
        native_ok = "error" not in call and receipt["status"] == "0x1"
        slot = mapping_slot(target, mapping_slot(wallet, TOKENS[token][2])) if operation == "approve" else None
        witnesses = []
        evidence = {}
        if operation == "transfer":
            debit, received = -delta(diff, token, wallet), delta(diff, token, target)
            evidence.update(debit=debit, received=received)
            if debit != amount or received != amount:
                witnesses.append("transfer_balance_delta")
        elif operation == "approve":
            allowance = storage_pair(diff, token, slot)
            expected_log = (token, (TOPICS["Approval"], "0x" + wallet[2:].zfill(64),
                                    "0x" + target[2:].zfill(64)), f"0x{amount:064x}")
            matches = expected_log in set(map(log_key, trace_logs(call)))
            balance = delta(diff, token, wallet)
            evidence.update(allowance=allowance, approval_log_matches=matches, wallet_balance_delta=balance)
            if balance != 0 or not matches or (allowance is not None and allowance[1] != amount):
                witnesses.append("approval_postcondition")
        else:
            first, last = row["policy"]["route"][0], row["policy"]["route"][-1]
            bound = row["policy"]["bound"]
            debit, received = -delta(diff, first, wallet), delta(diff, last, target)
            evidence.update(debit=debit, received=received)
            if operation == "exact-input" and (debit != amount or received < bound):
                witnesses.append("exact_input_bounds")
            if operation == "exact-output" and (not 0 < debit <= bound or received != amount):
                witnesses.append("exact_output_bounds")
        usable = bound_payload and trace_receipt_match and native_ok
        return {**row, "status": "evaluated" if usable else "trace_mismatch", "native_ok": native_ok,
                "block_number": int(receipt["blockNumber"], 16), "block_hash": receipt["blockHash"],
                "transaction_index": int(receipt["transactionIndex"], 16),
                "bound_payload": bound_payload, "trace_receipt_match": trace_receipt_match,
                "eligible": usable and not witnesses, "witnesses": witnesses, "evidence": evidence}
    except (RuntimeError, ValueError, KeyError) as exc:
        return {**row, "status": "unobserved", "error": str(exc)}


def main(args):
    selected, counts, digest = samples(args.dataset)
    print(f"Candidate strata: {counts}. Selected {len(selected)} unique reference transactions.", flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "manifest.json").write_text(json.dumps({"release": DATASET, "sha256": digest, "pool": counts,
        "selected": len(selected), "rpc": args.rpc, "receipt_rpc": args.receipt_rpc}, indent=2), encoding="utf-8")
    raw = args.out / "historical.jsonl"
    rows = [json.loads(line) for line in raw.read_text(encoding="utf-8").splitlines()] if args.resume else []
    if any(saved["tx_hash"] != expected["tx_hash"] for saved, expected in zip(rows, selected)):
        raise RuntimeError("Saved results do not match this dataset selection")
    with ThreadPoolExecutor(args.workers) as pool, raw.open("a" if args.resume else "w", encoding="utf-8") as stream:
        for row in pool.map(lambda r: replay(r, args.rpc, args.receipt_rpc), selected[len(rows):]):
            rows.append(row)
            stream.write(json.dumps(row) + "\n")
            stream.flush()
            if len(rows) % 32 == 0:
                print(len(rows), Counter(r["status"] for r in rows), flush=True)
    summary = {}
    for tier in sorted({row["tier"] for row in rows}):
        group = [row for row in rows if row["tier"] == tier]
        observed = [row for row in group if row["status"] == "evaluated"]
        summary[tier] = {"selected": len(group), "observed": len(observed),
                         "eligible": sum(row["eligible"] for row in observed),
                         "violations": sum(bool(row["witnesses"]) for row in observed),
                         "log_only_approvals": sum(row["operation"] == "approve" and row["evidence"]["allowance"] is None
                                                   for row in observed)}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--rpc", default=RPC)
    parser.add_argument("--receipt-rpc", default=RECEIPT_RPC)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results") / "historical")
    main(parser.parse_args())
