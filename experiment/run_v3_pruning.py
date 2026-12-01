"""Check one predicate-equivalence certificate on a dedicated local Ethereum fork."""

import argparse
import json
import random
from pathlib import Path

from run_protocol_fork import Fork, TOKENS, movement, signature


MAX_ALLOWANCE = 2**256 - 1
V3_FACTORY = "0x1F98431c8aD98523631AE4a59f267346ea31F984"
ROUTERS = {
    "classic": ("0xE592427A0AEce92De3Edee1F18E0157C05861564",
                "bb90113d2f9a5e9b7feb15a1d1fff06c1ee1575b3f9b1181778ffd0cf633e7ea"),
    "router02": ("0x68b3465833fb72A70ecDF485E0e4C7bD8665Fc45",
                 "6ec798e80f3a19de650826338677604e54d6664f44a33b53a20b22b1939f402e"),
}
POOLS = {
    100: ("0xe0554a476a092703abdb3ef35c80e0d76d32939f", "65154c5c5a7a171a3d89df22d2a11319ddcb60bdf00ff9a4e3bd7312cb6badce"),
    500: ("0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "a981b66c747a3d9fa29d7e200d5faaa2826960523d0e5a0df8148e8868c480b4"),
    3000: ("0x8ad599c3a0ff1de082011efddc58f1908eb6e6d8", "f2b8b58f95b1471751302e520a0e7c410ce9846ed46020be253dbd25fbb6da11"),
    10000: ("0x7bea39867e4169dbe237d55c8242a8f2fcdcc387", "2586d936b2dc471e1bdf304d2c264f28b085999c5f0ddb758fbe8c85511413d5"),
}
GET_FACTORY = signature("factory", (), ("address",), "view")


def exact_input_abi(has_deadline):
    fields = ["address", "address", "uint24", "address"]
    if has_deadline:
        fields.append("uint256")
    fields.extend(("uint256", "uint256", "uint160"))
    fn = signature("exactInputSingle", (), ("uint256",), "payable")
    fn["inputs"] = [{"name": "params", "type": "tuple",
                     "components": [{"name": f"p{i}", "type": field} for i, field in enumerate(fields)]}]
    return fn


def check_deployments(fork):
    w3 = fork.w3
    factory = w3.eth.contract(address=V3_FACTORY, abi=[
        signature("getPool", ("address", "address", "uint24"), ("address",), "view")])
    whitelist = {**ROUTERS, **{f"pool-{fee}": pair for fee, pair in POOLS.items()},
                 "factory": (V3_FACTORY, "4d7b8525cd5d14343fa67a732fba5b24cddba11620ca88392f4ec6c52f91fd69"),
                 "WETH9": (TOKENS["WETH"], "d0a06b12ac47863b5c7be4185c2deaad1c61557033f56c7d4ea74429cbb25e23"),
                 "USDC": (TOKENS["USDC"], "d80d4b7c890cb9d6a4893e6b52bc34b56b25335cb13716e0d1d31383e6b41505")}
    for label, (addr, expected) in whitelist.items():
        actual = w3.keccak(w3.eth.get_code(w3.to_checksum_address(addr))).hex()
        if actual != expected:
            raise ValueError(f"Unexpected runtime code for {label}")
    assert not w3.eth.get_code(fork.wallet)
    routers = {}
    for name, (address, _) in ROUTERS.items():
        routers[name] = w3.eth.contract(address=address, abi=[GET_FACTORY, exact_input_abi(name == "classic")])
        assert routers[name].functions.factory().call() == V3_FACTORY
    for fee, (address, _) in POOLS.items():
        pool_address = factory.functions.getPool(TOKENS["WETH"], TOKENS["USDC"], fee).call()
        pool = w3.eth.contract(address=pool_address, abi=[GET_FACTORY,
            signature("token0", (), ("address",), "view"), signature("token1", (), ("address",), "view"),
            signature("fee", (), ("uint24",), "view"), signature("liquidity", (), ("uint128",), "view")])
        assert pool_address.lower() == address and pool.functions.factory().call() == V3_FACTORY
        assert pool.functions.fee().call() == fee and pool.functions.liquidity().call() > 0
        assert {pool.functions.token0().call(), pool.functions.token1().call()} == {TOKENS["WETH"], TOKENS["USDC"]}
    return routers, whitelist


def decide(order, observations, retry_limit, prune):
    examined = []
    excluded = []
    failed_keys = set()
    for name in order:
        observation = observations[name]
        if len(examined) == retry_limit + 1:
            break
        key = tuple(observation["residual_key"] or ())
        if prune and key in failed_keys:
            excluded.append(name)
            continue
        examined.append(name)
        if observation["eligible"]:
            return name, examined, excluded
        if key and observation["passed_output"] and observation["post_allowance"] > 0:
            failed_keys.add(key)
    return None, examined, excluded


def run(args):
    fork = Fork(args.rpc)
    routers, whitelist = check_deployments(fork)
    weth, usdc = (fork.tokens[token].functions for token in ("WETH", "USDC"))
    wallet = fork.wallet
    args.out.mkdir(parents=True, exist_ok=True)
    recorded, searches = [], []
    for amount in (10**15, 3 * 10**15, 9 * 10**15):
        floor = 10**6
        for name, router in routers.items():
            fork.mine(weth.approve(router.address, MAX_ALLOWANCE if name == "classic" else amount), success=True)
        head = fork.w3.eth.get_block("latest")
        observed = {}
        for name, router in routers.items():
            pre_allowance = weth.allowance(wallet, router.address).call()
            for fee in POOLS:
                params = (TOKENS["WETH"], TOKENS["USDC"], fee, wallet)
                if name == "classic":
                    params += (head.timestamp + 3600,)
                fn = router.functions.exactInputSingle(params + (amount, floor, 0))

                def project():
                    return {"wallet_input": weth.balanceOf(wallet).call(),
                            "receipt": usdc.balanceOf(wallet).call(),
                            "allowance": weth.allowance(wallet, router.address).call()}

                key = [head.hash.hex(), wallet, TOKENS["WETH"], router.address] if (
                    name == "classic" and pre_allowance == MAX_ALLOWANCE) else None
                ev = fork.observe(fn, project)
                debit, receipt = movement(ev)
                assert ev["ok"] and debit == amount and receipt >= floor
                post_allowance = ev["post"]["allowance"]
                assert ev["pre"]["allowance"] == pre_allowance
                assert post_allowance == (MAX_ALLOWANCE if key else 0)
                route = f"{name}-{fee}"
                row = {"route": route, "input": amount, "floor": floor, "fee": fee, "context": head.hash.hex(),
                       "pool": POOLS[fee][0], "receipt": receipt, "debit": debit, "passed_output": True,
                       "post_allowance": post_allowance, "residual_key": key, "eligible": post_allowance == 0,
                       "observation": ev}
                observed[route] = row
                recorded.append(row)
        for seed in range(12):
            rng = random.Random(f"20261128/{amount}/{seed}")
            first = rng.choice([route for route in observed if route.startswith("classic-")])
            remaining = sorted(set(observed) - {first})
            order = [first] + rng.sample(remaining, len(remaining))
            for budget in (1, 2, 7):
                for mode in ("fixed", "prune"):
                    chosen, attempts, skipped = decide(order, observed, budget, mode == "prune")
                    assert all(not observed[route]["eligible"] for route in skipped)
                    searches.append({"amount": amount, "seed": seed, "k": budget, "mode": mode, "order": order,
                                     "eligible": chosen is not None, "chosen": chosen, "replays": len(attempts),
                                     "attempts": attempts, "skipped": skipped})
    summary = {"fork": fork.manifest, "recognized_deployments": whitelist, "n_replays": len(recorded),
               "residual_failures": sum(not row["eligible"] for row in recorded), "catalogs": len(searches)//6,
               "results": {}}
    for budget in (1, 2, 7):
        summary["results"][budget] = {}
        for mode in ("fixed", "prune"):
            group = [row for row in searches if row["k"] == budget and row["mode"] == mode]
            summary["results"][budget][mode] = {"qualified": sum(row["eligible"] for row in group),
                                                "replays": sum(row["replays"] for row in group)}
    for filename, rows in (("observations.jsonl", recorded), ("searches.jsonl", searches)):
        (args.out / filename).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(summary["results"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default="http://127.0.0.1:18548")
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results") / "v3_pruning")
    run(parser.parse_args())
