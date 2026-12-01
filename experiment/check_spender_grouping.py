"""Compare spender grouping and predicate certificates on pinned, read-only V3 simulations."""
import itertools
import json
from pathlib import Path

from eth_abi import encode
from eth_utils import keccak
from run_historical import RPC, rpc
from run_protocol_fork import BLOCK, BLOCK_HASH, TOKENS
from run_v3_pruning import MAX_ALLOWANCE, POOLS, ROUTERS

ROOT = Path(__file__).with_name("results")
WALLET = "0x1033000000000000000000000000000000002089"
WETH, USDC = TOKENS["WETH"], TOKENS["USDC"]
CLASSIC = ROUTERS["classic"][0]


def call(to, method, types=(), args=(), value=0):
    sig = method + "(" + ",".join(types) + ")"
    data = keccak(text=sig)[:4] + encode(types, args)
    return {"from": WALLET, "to": to, "data": "0x"+data.hex(), "value": hex(value), "gas": hex(800_000)}


def simulate(calls):
    result = rpc(RPC, "eth_callMany", [[{"transactions": calls}],
                 {"blockNumber": hex(BLOCK), "transactionIndex": -1}, {WALLET: {"balance": hex(10**20)}}])[0]
    if len(result) != len(calls) or any("value" not in r for r in result):
        raise RuntimeError(f"Incomplete read-only V3 simulation: {result}")
    return [int(r["value"][2:] or "0", 16) for r in result]


def swap(router_name, mode, token_in, token_out, fee, amount, bound):
    types = ["address", "address", "uint24", "address"]
    values = [token_in, token_out, fee, WALLET]
    if router_name == "classic":
        types.append("uint256")
        values.append(2**64-1)
    types += ["uint256", "uint256", "uint160"]
    values += [amount, bound, 0]
    return call(ROUTERS[router_name][0], mode, ["("+",".join(types)+")"], [values])


def approve(token, spender, amount):
    return call(token, "approve", ["address","uint256"], [spender, amount])


def projection(token_in, token_out, spender):
    return [call(token, "balanceOf", ["address"], [WALLET]) for token in (token_in,token_out)] + [
        call(token_in, "allowance", ["address","address"], [WALLET,spender])]


def observation(setup, action, fields):
    values = simulate(setup + fields + [action] + fields)
    before, result, after = values[-7:-4], values[-4], values[-3:]
    return {"pre": before, "post": after, "router_return": result,
            "debit": before[0]-after[0], "credit": after[1]-before[1], "residual": after[2]}


def maximum_key(action, pre_allowance):
    """Keys live in one search with a fixed checkpoint, setup, EOA, and cap."""
    if pre_allowance != MAX_ALLOWANCE or action["from"] != WALLET:
        return None
    # Accept only the two hash-checked direct WETH9 calls supported by this adapter.
    for name,(address,_) in ROUTERS.items():
        template = swap(name,"exactInputSingle",WETH,USDC,500,1,1)
        if (action["to"] == address and action["data"][:74] == template["data"][:74]
                and action["value"] == "0x0"):
            return "maximum-WETH9"
    return None


def search(rows, order, mode, k):
    failed, attempts, skipped = set(), [], []
    for route in order:
        if len(attempts) == k+1:
            break
        row = rows[route]
        if mode == "spender_allowance":
            key = (row["spender"], row["pre"][2])
        elif mode == "spender":
            key = row["spender"]
        elif mode == "certificate":
            key = row["certificate"]
        elif mode == "fixed":
            key = None
        else:
            raise ValueError(f"Unknown search mode: {mode}")
        if key is not None and key in failed:
            skipped.append(route)
            continue
        attempts.append(route)
        if row["eligible"]:
            break
        # Every successful but ineligible observation in these families violates the residual cap.
        assert row["residual"] > 0
        if key is not None:
            failed.add(key)
    return {"order": order, "mode": mode, "k": k, "attempts": attempts, "skipped": skipped,
            "unsafe_skips": sum(rows[r]["eligible"] for r in skipped),
            "eligible": rows[attempts[-1]]["eligible"]}


def run():
    block = rpc(RPC, "eth_getBlockByNumber", [hex(BLOCK), False])
    assert block["hash"] == "0x"+BLOCK_HASH
    assert rpc(RPC, "eth_getCode", [WALLET,hex(BLOCK)]) == "0x"
    old = ROOT/"v3_pruning"
    deployments = json.loads((old/"summary.json").read_text())["recognized_deployments"]
    for address, digest in deployments.values():
        code = rpc(RPC, "eth_getCode", [address,hex(BLOCK)])
        assert keccak(bytes.fromhex(code[2:])).hex() == digest
    cases = [json.loads(s) for s in (old/"observations.jsonl").read_text().splitlines()]
    orders = [json.loads(s) for s in (old/"searches.jsonl").read_text().splitlines()]
    observed, searches = [], []
    def compare(family, size, rows, sequences, budgets):
        for name,row in rows.items():
            observed.append(dict(row, family=family, size=size, route=name))
        for order in sequences:
            for k in budgets:
                for mode in ("fixed","spender","certificate"):
                    searches.append(dict(search(rows,order,mode,k),family=family,size=size))
    deposit = call(WETH,"deposit",value=10**18)
    funding = [deposit, approve(WETH,CLASSIC,10**18),
               swap("classic","exactInputSingle",WETH,USDC,500,10**17,1)]
    for size in sorted({r["input"] for r in cases}):
        seq = [r["order"] for r in orders if r["amount"] == size and r["k"] == 7 and r["mode"] == "fixed"]
        a = {r["route"]: {"spender": ROUTERS[r["route"].split("-")[0]][0], "eligible":r["eligible"],
                          "residual":r["post_allowance"], "certificate": str(r["residual_key"]) if r["residual_key"] else None}
             for r in cases if r["input"] == size}
        compare("original",size,a,seq,(1,2,7))

        fields = projection(USDC,WETH,CLASSIC)
        def usdc_swap(fee, cap):
            return swap("classic","exactOutputSingle",USDC,WETH,fee,size,cap)
        # The cap is chosen deliberately to leave exactly one or more eligible tiers.
        limit = 100_000_000
        quotes = {fee: simulate(funding+[approve(USDC,CLASSIC,limit),usdc_swap(fee,limit)])[-1] for fee in POOLS}
        allowance = max(quotes.values())
        b = {}
        for fee in POOLS:
            action = usdc_swap(fee,allowance)
            ev = observation(funding+[approve(USDC,CLASSIC,allowance)],action,fields)
            assert ev["credit"] == size and ev["debit"] == ev["router_return"] == quotes[fee]
            assert ev["pre"][2] == allowance and ev["residual"] == allowance-ev["debit"]
            b[str(fee)] = dict(ev,spender=CLASSIC,eligible=ev["residual"]==0,certificate=maximum_key(action,allowance),
                               calibrated_spend_limit=allowance)
        compare("finite_usdc",size,b,itertools.permutations(b),(3,))
        # Under maximum approval either canonical direct router preserves WETH9's sentinel.
        setup = [deposit]+[approve(WETH,r[0],MAX_ALLOWANCE) for r in ROUTERS.values()]
        c = {}
        for name,(address,_) in ROUTERS.items():
            for fee in POOLS:
                action = swap(name,"exactInputSingle",WETH,USDC,fee,size,1)
                fields = projection(WETH,USDC,address)
                pre_allowance = simulate(setup+[fields[-1]])[-1]
                key = maximum_key(action,pre_allowance)
                ev = observation(setup,action,fields)
                assert ev["debit"] == size and ev["credit"] == ev["router_return"] >= 1
                assert ev["pre"][2] == ev["residual"] == MAX_ALLOWANCE
                c[f"{name}-{fee}"] = dict(ev,spender=address,eligible=ev["residual"]==0,certificate=key)
        compare("both_max_weth",size,c,seq,(7,))
    summary = {}
    for row in searches:
        g = summary.setdefault(row["family"],{}).setdefault(row["k"],{}).setdefault(row["mode"],
                 dict(orders=0,qualified=0,replays=0,unsafe_skips=0))
        for key,n in (("orders",1),("qualified",row["eligible"]),("replays",len(row["attempts"])),
                      ("unsafe_skips",row["unsafe_skips"])):
            g[key] += n
    out = ROOT/"spender_grouping"
    out.mkdir(exist_ok=True)
    for name,rows in (("observations",observed),("searches",searches)):
        (out/f"{name}.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows),encoding="utf8")
    (out/"summary.json").write_text(json.dumps({"block_hash":block["hash"],"results":summary},indent=2)+"\n")
    print(summary)


if __name__ == "__main__":
    run()
