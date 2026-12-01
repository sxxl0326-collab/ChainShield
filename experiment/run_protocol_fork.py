"""Execute ordinary ERC-20 and Uniswap V2 calls on a dedicated local Anvil fork."""

import argparse
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from web3 import Web3


BLOCK = 26_499_917
BLOCK_HASH = "3f9cf86316010fd9f9c57e24bf72eb41a0c863bf240027cd86f831be9806f8eb"
TOKENS = {"WETH": "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2",
          "USDC": "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48",
          "DAI": "0x6B175474E89094C44Da98b954EedeAC495271d0F"}
ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
FACTORY = "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f"
PATHS = (("WETH", "USDC"), ("WETH", "DAI"), ("WETH", "USDC", "DAI"), ("WETH", "DAI", "USDC"))


def signature(name, inputs, outputs=(), state="nonpayable"):
    return {"type": "function", "name": name, "stateMutability": state,
            "inputs": [{"name": f"p{i}", "type": t} for i, t in enumerate(inputs)],
            "outputs": [{"name": f"r{i}", "type": t} for i, t in enumerate(outputs)]}


TOKEN_ABI = [signature("balanceOf", ("address",), ("uint256",), "view"),
             signature("allowance", ("address", "address"), ("uint256",), "view"),
             signature("transfer", ("address", "uint256"), ("bool",)),
             signature("approve", ("address", "uint256"), ("bool",)),
             signature("deposit", (), (), "payable")]
ROUTER_ABI = [signature(name, ("uint256", "address[]"), ("uint256[]",), "view")
              for name in ("getAmountsOut", "getAmountsIn")]
ROUTER_ABI += [signature(name, ("uint256", "uint256", "address[]", "address", "uint256"), ("uint256[]",))
               for name in ("swapExactTokensForTokens", "swapTokensForExactTokens")]
FACTORY_ABI = [signature("getPair", ("address", "address"), ("address",), "view")]
PAIR_ABI = [signature("token0", (), ("address",), "view"),
            signature("getReserves", (), ("uint112", "uint112", "uint32"), "view")]


def output_reference(amount, reserves):
    for reserves_in, reserves_out in reserves:
        fee_adjusted = amount * 997
        amount = (fee_adjusted * reserves_out) // (reserves_in * 1000 + fee_adjusted)
    return amount


def input_reference(amount, reserves):
    for reserves_in, reserves_out in reversed(reserves):
        amount = (reserves_in * amount * 1000) // ((reserves_out - amount) * 997) + 1
    return amount


class Fork:
    def __init__(self, rpc):
        parsed = urlsplit(rpc)
        if parsed.hostname not in ("127.0.0.1", "localhost", "::1") or parsed.scheme != "http":
            raise ValueError("A localhost Anvil endpoint is required")
        self.w3 = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 45}))
        initial = self.w3.eth.get_block("latest")
        identity = self.w3.client_version
        if "anvil" not in identity.lower() or self.w3.eth.chain_id != 31337:
            raise ValueError("Expected a dedicated Anvil fork with explicit local chain ID 31337")
        if initial.number != BLOCK or initial.hash.hex() != BLOCK_HASH:
            raise ValueError("Start a clean fork pinned at the study block and block hash")
        self.wallet, self.payee, self.alternate = self.w3.eth.accounts[:3]
        self.tokens = {symbol: self.w3.eth.contract(address=addr, abi=TOKEN_ABI) for symbol, addr in TOKENS.items()}
        self.router = self.w3.eth.contract(address=ROUTER, abi=ROUTER_ABI)
        self.factory = self.w3.eth.contract(address=FACTORY, abi=FACTORY_ABI)
        self.manifest = {"block": BLOCK, "block_hash": BLOCK_HASH, "client": identity,
                         "contracts": {name: {"address": addr, "code_hash": self.w3.keccak(self.w3.eth.get_code(addr)).hex()}
                                       for name, addr in {**TOKENS, "Router02": ROUTER, "Factory": FACTORY}.items()}}
        self.mine(self.tokens["WETH"].functions.deposit(), value=10**19, success=True)
        self.mine(self.tokens["WETH"].functions.approve(ROUTER, 3 * 10**18), success=True)

    def mine(self, fn, value=0, success=None):
        tx = fn.transact({"from": self.wallet, "gas": 500_000, "value": value})
        receipt = self.w3.eth.wait_for_transaction_receipt(tx, timeout=60)
        if success is not None and bool(receipt.status) != success:
            raise RuntimeError("Fixture setup behaved unexpectedly")
        return receipt

    def observe(self, fn, project):
        head = self.w3.eth.get_block("latest").hash
        snapshot = self.w3.manager.request_blocking("evm_snapshot", [])
        try:
            before = project()
            receipt = self.mine(fn)
            after = project()
            return {"ok": bool(receipt.status), "pre": before, "post": after, "gas": receipt.gasUsed}
        finally:
            if not self.w3.manager.request_blocking("evm_revert", [snapshot]) or self.w3.eth.get_block("latest").hash != head:
                raise RuntimeError("Anvil did not restore the checkpoint")

    def state(self, output, wallet_recipient):
        recipient = self.wallet if wallet_recipient else self.payee
        weth = self.tokens["WETH"].functions
        return {"wallet_input": weth.balanceOf(self.wallet).call(),
                "receipt": self.tokens[output].functions.balanceOf(recipient).call(),
                "other_output": self.tokens[output].functions.balanceOf(self.alternate).call(),
                "router_allowance": weth.allowance(self.wallet, ROUTER).call()}

    def reserves(self, path):
        oriented = []
        for first, second in zip(path, path[1:]):
            address = self.factory.functions.getPair(first, second).call()
            pair = self.w3.eth.contract(address=address, abi=PAIR_ABI)
            reserve0, reserve1, _ = pair.functions.getReserves().call()
            token0 = pair.functions.token0().call()
            oriented.append((reserve0, reserve1) if token0 == first else (reserve1, reserve0))
        return oriented


def movement(evidence):
    pre, post = evidence["pre"], evidence["post"]
    return pre["wallet_input"] - post["wallet_input"], post["receipt"] - pre["receipt"]


def study(fork):
    weth = fork.tokens["WETH"].functions
    for index in range(8):
        amount = (index + 1) * 10**14
        recipient = fork.payee if index % 2 == 0 else fork.alternate
        obs = fork.observe(weth.transfer(recipient, amount), lambda: fork.state("WETH", False))
        debit, receipt = movement(obs)
        expected = recipient == fork.payee
        qualified = obs["ok"] and debit == receipt == amount and obs["pre"]["other_output"] == obs["post"]["other_output"]
        assert obs["ok"] and qualified == expected
        yield {"case_id": f"transfer-{index+1:02d}", "family": "transfer", "expected": expected,
               "argument_eligible": expected, "native_ok": obs["ok"], "eligible": qualified, "observation": obs}

    for index, prior in enumerate((0, 1, 10**14, 10**18) * 2):
        spender = fork.alternate
        target = 0 if index % 4 == 3 else (index + 1) * 10**14
        offered = target if index < 4 else target + 1
        fork.mine(weth.approve(spender, prior), success=True)

        def project_allowance():
            return {"allowance": weth.allowance(fork.wallet, spender).call(), "wallet_input": weth.balanceOf(fork.wallet).call()}

        obs = fork.observe(weth.approve(spender, offered), project_allowance)
        qualified = obs["ok"] and obs["post"]["allowance"] == target and obs["pre"]["wallet_input"] == obs["post"]["wallet_input"]
        assert obs["pre"]["allowance"] == prior and obs["post"]["allowance"] == offered and qualified == (offered == target)
        yield {"case_id": f"approval-{index+1:02d}", "family": "approval", "expected": offered == target,
               "argument_eligible": offered == target, "native_ok": obs["ok"], "eligible": qualified, "observation": obs}

    for path_index, symbols in enumerate(PATHS):
        path = [TOKENS[symbol] for symbol in symbols]
        reserves = fork.reserves(path)
        deadline = fork.w3.eth.get_block("latest").timestamp + 3600
        input_fn = fork.router.functions.swapExactTokensForTokens
        output_fn = fork.router.functions.swapTokensForExactTokens
        for index in range(3):
            amount = (path_index + index + 1) * 10**15
            quoted = output_reference(amount, reserves)
            assert quoted > 0 and quoted == fork.router.functions.getAmountsOut(amount, path).call()[-1]
            floor = quoted if index != 1 else quoted + 1
            recipient = fork.wallet if index != 2 else fork.alternate
            obs = fork.observe(input_fn(amount, floor, path, recipient, deadline), lambda: fork.state(symbols[-1], True))
            debit, receipt = movement(obs)
            eligible = obs["ok"] and recipient == fork.wallet and debit == amount and receipt >= floor
            expected = index == 0
            assert obs["ok"] == (index != 1) and eligible == expected
            yield {"case_id": f"input-{path_index}-{index}", "family": "exact-input", "path": symbols, "quote": quoted, "reserves": reserves,
                   "expected": expected, "argument_eligible": index != 2, "native_ok": obs["ok"], "eligible": eligible, "observation": obs}
        for index in range(2):
            amount = (path_index + 1) * (10**6 if symbols[-1] == "USDC" else 10**18)
            quoted = input_reference(amount, reserves)
            assert quoted == fork.router.functions.getAmountsIn(amount, path).call()[0]
            cap = quoted if index == 0 else quoted - 1
            obs = fork.observe(output_fn(amount, cap, path, fork.wallet, deadline), lambda: fork.state(symbols[-1], True))
            debit, receipt = movement(obs)
            eligible = obs["ok"] and 0 < debit <= cap and receipt == amount
            expected = index == 0
            assert obs["ok"] == expected and eligible == expected
            yield {"case_id": f"output-{path_index}-{index}", "family": "exact-output", "path": symbols, "quote": quoted, "reserves": reserves,
                   "expected": expected, "argument_eligible": True, "native_ok": obs["ok"], "eligible": eligible, "observation": obs}


def run(rpc, out):
    fork = Fork(rpc)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    with (out / "protocol_cases.jsonl").open("w", encoding="utf-8") as logs:
        for row in study(fork):
            logs.write(json.dumps(row) + "\n")
            logs.flush()
            rows.append(row)
    results = {}
    for family in dict.fromkeys(row["family"] for row in rows):
        subset = [row for row in rows if row["family"] == family]
        results[family] = dict(Counter("revert" if not x["native_ok"] else "eligible" if x["eligible"] else "arg_reject" for x in subset))
    (out / "summary.json").write_text(json.dumps({"n": len(rows), "manifest": fork.manifest, "outcome": results}, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(rows)} cases on the pinned fork.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc", default="http://127.0.0.1:18545")
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results") / "protocol_fork")
    args = parser.parse_args()
    run(args.rpc, args.out)
