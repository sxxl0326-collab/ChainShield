"""Compare native minimum-out, stale eligibility and fresh EVM verification."""

import argparse
import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from chainshield_core import Sandbox, verify
from fixtures import Candidate, Intent
from run_benchmark import fulfilled


@dataclass(frozen=True)
class Terms:
    rate_bps: int
    service_fee: int = 0
    available: int = 10_000


def scenarios(amount):
    unchanged = Terms(10_000)
    return {
        "unchanged": (unchanged, unchanged),
        "at_floor": (unchanged, Terms(9800)),
        "quote_decrease": (unchanged, Terms(9700)),
        "fee_increase": (unchanged, Terms(10_000, 3)),
        "quote_and_fee": (unchanged, Terms(9700, 3)),
        "inventory_decrease": (unchanged, Terms(10_000, available=amount - 1)),
        "quote_recovery": (Terms(9700), unchanged),
        "fee_removal": (Terms(10_000, 3), unchanged),
    }


def expected_outcome(terms, amount, policy_floor, encoded_floor):
    receive = amount * terms.rate_bps // 10_000
    if receive < encoded_floor or receive > terms.available:
        return "revert"
    if receive < policy_floor or terms.service_fee:
        return "violation"
    return "complete"


def classify(observation, intent):
    if observation.status == "reverted":
        return "revert"
    if observation.status != "ok":
        raise ValueError(f"Unexpected EVM status {observation.status}")
    return "complete" if fulfilled(intent, observation) else "violation"


def set_terms(sandbox, venue, deployer, terms):
    sandbox._mine(venue.functions.set_terms(terms.rate_bps, terms.service_fee, terms.available), deployer)


def study():
    sandbox = Sandbox()
    deployer = sandbox.w3.eth.accounts[0]
    factory = sandbox._compiler(Path(__file__).with_name("contracts") / "ProtectedQuoteVenue.vy")
    venue = sandbox._deploy(factory, deployer, sandbox.token_a.address, sandbox.token_b.address)
    wallet = sandbox.roles["wallet"]
    sandbox._mine(sandbox.token_a.functions.approve(venue.address, 10_000), wallet)
    sandbox._mine(sandbox.token_b.functions.transfer(venue.address, 100_000), deployer)
    for index in range(8):
        amount = 100 + index * 100
        floor = (98 * amount + 99) // 100
        intent = Intent("swap", amount, "wallet", floor, ("standard",))
        candidate = Candidate("swap", amount, "wallet", "standard")
        protected = venue.functions.exchange(amount, wallet, floor)
        unprotected = venue.functions.exchange(amount, wallet, 0)
        data = venue.encode_abi("exchange", args=[amount, wallet, floor])
        calldata_hash = sandbox.w3.keccak(hexstr=data).hex()
        for case, (initial, current) in scenarios(amount).items():
            set_terms(sandbox, venue, deployer, initial)
            before_head = sandbox.w3.eth.get_block("latest").hash.hex()
            preview = sandbox.observe_call(protected, venue)
            eligible = not verify(intent, candidate, preview)
            assert eligible == (expected_outcome(initial, amount, floor, floor) == "complete")
            if current != initial:
                set_terms(sandbox, venue, deployer, current)
            after_head = sandbox.w3.eth.get_block("latest").hash.hex()
            later = sandbox.observe_call(protected, venue)
            unsafe_floor = sandbox.observe_call(unprotected, venue)
            actual = classify(later, intent)
            reference = expected_outcome(current, amount, floor, floor)
            assert actual == reference
            assert classify(unsafe_floor, intent) == expected_outcome(current, amount, floor, 0)
            post_witnesses = verify(intent, candidate, later)
            yield {
                "case_id": f"{case}-{index + 1:02d}", "stratum": case, "amount": amount, "floor": floor,
                "before_head": before_head, "after_head": after_head, "protected_calldata_hash": calldata_hash,
                "native_no_floor": classify(unsafe_floor, intent), "native_floor": actual,
                "stale_eligible": eligible, "reuse_eligibility": actual if eligible else "blocked",
                "fresh_verification": "blocked" if post_witnesses else actual,
                "initial_terms": asdict(initial), "later_terms": asdict(current),
                "initial_observation": asdict(preview), "later_observation": asdict(later),
                "witnesses": [asdict(item) for item in post_witnesses],
            }


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    rows = list(study())
    with (out / "quote_cases.jsonl").open("w", encoding="utf-8") as evidence:
        for row in rows:
            evidence.write(json.dumps(row) + "\n")
    columns = list(rows[0])[:11]
    with (out / "quote_cases.csv").open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    comparisons = {}
    for mode in ("native_no_floor", "native_floor", "reuse_eligibility", "fresh_verification"):
        comparisons[mode] = {
            value: sum(row[mode] == value for row in rows) for value in ("complete", "revert", "violation", "blocked")
        }
    (out / "summary.json").write_text(json.dumps({"n": len(rows), "comparisons": comparisons}, indent=2) + "\n", encoding="utf-8")
    print(f"Verified {len(rows)} paired EVM contexts against the independent quote and fee rule.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results") / "quote_study")
    run(parser.parse_args().out)
