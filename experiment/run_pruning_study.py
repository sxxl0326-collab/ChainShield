"""Compare fixed route search and witness-based rejection-cache pruning on a local EVM."""

import argparse
import csv
import json
import random
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

from vyper import compile_code

from chainshield_core import Sandbox, verify
from fixtures import Candidate, Intent
from run_benchmark import fulfilled


QUOTES = (9200, 9600, 10_000, 10_300)
FEES = (0, 1, 3, 7)
CATALOGS = {
    "quote_only": ([(0, 0), (1, 0), (2, 0), (3, 0)], 9800),
    "fee_only": ([(2, 0), (2, 1), (2, 2), (2, 3), (3, 0), (3, 2)], 9800),
    "mixed_grid": ([(q, f) for q in (0, 1, 2) for f in (0, 1, 2)], 9800),
    "shared_receipt": ([(0, f) for f in range(4)] + [(1, 1), (1, 2), (3, 0), (3, 2)], 9800),
    "shared_debit": ([(q, 2) for q in range(4)] + [(q, 0) for q in (0, 1, 3)], 9800),
    "no_feasible": ([(q, f) for q in range(4) for f in (1, 2)] + [(0, 0), (1, 0)], 9800),
    "multiple_feasible": ([(q, f) for q in (0, 1, 2, 3) for f in (0, 1)], 9500),
    "no_shared_fields": ([(3, 0), (2, 1), (1, 2), (0, 3)], 9800),
}


def deploy_catalog(sandbox, fees=FEES):
    deployer = sandbox.w3.eth.accounts[0]
    wallet = sandbox.roles["wallet"]
    factory = sandbox._compiler(Path(__file__).with_name("contracts") / "ProtectedQuoteVenue.vy")
    venues = {}
    for q, rate in enumerate(QUOTES):
        for f, fee in enumerate(fees):
            venue = sandbox._deploy(factory, deployer, sandbox.token_a.address, sandbox.token_b.address)
            sandbox._mine(venue.functions.set_terms(rate, fee, 10_000), deployer)
            sandbox._mine(sandbox.token_a.functions.approve(venue.address, 10_000), wallet)
            sandbox._mine(sandbox.token_b.functions.transfer(venue.address, 100_000), deployer)
            venues[q, f] = venue
    return venues


def certify_terms(sandbox, venues):
    """Check the adapter identity and read its terms at the replay checkpoint."""
    root = Path(__file__).with_name("contracts")
    expected = {}
    for name in ("ProtectedQuoteVenue", "TestToken"):
        source = (root / f"{name}.vy").read_text(encoding="utf-8")
        runtime = compile_code(source, output_formats=["bytecode_runtime"])["bytecode_runtime"]
        expected[name] = bytes.fromhex(runtime[2:])
    for token in (sandbox.token_a, sandbox.token_b):
        assert bytes(sandbox.w3.eth.get_code(token.address)) == expected["TestToken"]
    deployer = sandbox.w3.eth.accounts[0]
    suffix = b"".join(bytes.fromhex(addr[2:]).rjust(32, b"\0")
                       for addr in (sandbox.token_a.address, sandbox.token_b.address, deployer))
    terms = {}
    for route, venue in venues.items():
        assert bytes(sandbox.w3.eth.get_code(venue.address)) == expected["ProtectedQuoteVenue"] + suffix
        rate = venue.functions.rate_bps().call()
        fee = venue.functions.service_fee().call()
        allowance = sandbox.token_a.functions.allowance(sandbox.roles["wallet"], venue.address).call()
        funded = sandbox.token_b.functions.balanceOf(venue.address).call()
        capacity = min(venue.functions.available_output().call(), funded)
        terms[route] = (rate, fee, allowance, capacity)
    return terms


def effect(terms, amount, balance):
    rate, fee, allowance, capacity = terms
    debit, receipt = amount + fee, amount * rate // 10_000
    if debit > min(allowance, balance) or receipt > capacity:
        raise ValueError("A candidate falls outside the certified funding bounds")
    return debit, receipt


def validate_keys(keys, effects):
    by_field = ({}, {})
    for route, (receipt_key, debit_key) in keys.items():
        debit, receipt = effects[route]
        for table, key, value in zip(by_field, (receipt_key, debit_key), (receipt, debit)):
            if table.setdefault(key, value) != value:
                return False
    return True


def audit_terms(sandbox, venues, terms, balance, out):
    head = sandbox.w3.eth.get_block("latest").hash.hex()
    samples = random.Random(20261128).sample(range(421, 1500), 5)
    checks = []
    for amount in samples:
        for route, venue in venues.items():
            computed = effect(terms[route], amount, balance)
            ev = sandbox.observe_call(venue.functions.exchange(amount, sandbox.roles["wallet"], 0), venue)
            assert ev.status == "ok"
            observed = (ev.before.wallet_a - ev.after.wallet_a, ev.after.wallet_b - ev.before.wallet_b)
            assert observed == computed
            checks.append({"route": route, "amount": amount, "predicted": computed, "measured": observed})
    route_effects = {route: effect(term, samples[0], balance) for route, term in terms.items()}
    correct = {route: (term[0], term[1]) for route, term in terms.items()}
    assert validate_keys(correct, route_effects)
    mutated = dict(correct)
    mutated[(1, 0)] = mutated[(0, 0)]
    invalid_grouping_rejected = not validate_keys(mutated, route_effects)
    assert invalid_grouping_rejected
    assert sandbox.w3.eth.get_block("latest").hash.hex() == head
    out.write_text(json.dumps({"checkpoint": head, "samples": samples, "checked_replays": len(checks),
                              "invalid_grouping_rejected": invalid_grouping_rejected,
                              "terms": [{"route": route, "rate_fee_allowance_capacity": term}
                                        for route, term in terms.items()],
                              "runtime_hashes": {venue.address: sandbox.w3.keccak(
                                  sandbox.w3.eth.get_code(venue.address)).hex() for venue in venues.values()},
                              "checks": checks}, indent=2) + "\n", encoding="utf-8")
    return head


def search(order, routes, observe, budget, mode):
    attempts = []
    skipped = []
    seen_keys = set()
    rejected_quote, rejected_fee = set(), set()
    for route in order:
        quote_key, fee_key = routes[route]
        if len(attempts) == budget + 1:
            break
        if mode != "fixed" and (quote_key, fee_key) in seen_keys:
            skipped.append((route, "equivalent pair"))
            continue
        if mode == "prune" and (quote_key in rejected_quote or fee_key in rejected_fee):
            skipped.append((route, "known failing field"))
            continue
        witnesses = observe(route)
        attempts.append({"route": route, "witnesses": [asdict(w) for w in witnesses]})
        if not witnesses:
            return route, attempts, skipped
        seen_keys.add((quote_key, fee_key))
        for violation in witnesses:
            if violation.field == "receipt":
                rejected_quote.add(quote_key)
            elif violation.field == "debit":
                rejected_fee.add(fee_key)
    return None, attempts, skipped


def study(audit_path):
    sandbox = Sandbox()
    venues = deploy_catalog(sandbox)
    wallet = sandbox.roles["wallet"]
    terms = certify_terms(sandbox, venues)
    balance = sandbox.token_a.functions.balanceOf(wallet).call()
    head = audit_terms(sandbox, venues, terms, balance, audit_path)
    for family_index, (family, (groups, floor_bps)) in enumerate(CATALOGS.items()):
        for index in range(8):
            rng = random.Random(20261126 + family_index * 100 + index)
            entries = list(groups)
            rng.shuffle(entries)
            amount = 137 + 47 * index
            floor = (amount * floor_bps + 9999) // 10_000
            order = tuple(f"v{key:03d}" for key in rng.sample(range(100, 999), len(entries)))
            routes = dict(zip(order, entries))
            if sandbox.w3.eth.get_block("latest").hash.hex() != head:
                raise RuntimeError("The replay context changed after certification")
            certified = {name: terms[entry][:2] for name, entry in routes.items()}
            effects = {name: effect(terms[entry], amount, balance) for name, entry in routes.items()}
            assert validate_keys(certified, effects)
            singletons = {name: (name, name) for name in order}
            intent = Intent("swap", amount, "wallet", floor, order)
            parent = Candidate("swap", amount, "wallet")
            feasible = {name for name, (q, f) in routes.items()
                        if FEES[f] == 0 and amount * QUOTES[q] // 10_000 >= floor}
            cache = {}

            def observe(route):
                if route not in cache:
                    venue = venues[routes[route]]
                    evidence = sandbox.observe_call(venue.functions.exchange(amount, wallet, 0), venue)
                    if evidence.status != "ok":
                        raise RuntimeError(f"Unexpected execution failure on {family}/{route}")
                    witnesses = verify(intent, replace(parent, venue=route), evidence)
                    if (route in feasible) != fulfilled(intent, evidence) or (not witnesses) != (route in feasible):
                        raise RuntimeError(f"Reference and EVM disagree on {family}/{route}")
                    cache[route] = witnesses
                return cache[route]

            for k in (1, 3, 7, 15):
                fixed = None
                for mode in ("fixed", "dedup", "prune", "singleton"):
                    chosen, attempts, skipped = search(order, singletons if mode == "singleton" else certified,
                                                       observe, k, "prune" if mode == "singleton" else mode)
                    if mode == "fixed":
                        fixed = (chosen, attempts)
                    if mode == "singleton":
                        assert (chosen, attempts) == fixed and not skipped
                    if any(ignored in feasible for ignored, _ in skipped):
                        raise RuntimeError("A certified skip excluded a feasible route")
                    yield {"case_id": f"{family}-{index+1:02d}", "family": family, "k": k, "mode": mode,
                           "feasible": bool(feasible), "qualified": chosen is not None, "replays": len(attempts),
                           "skipped": len(skipped), "chosen": chosen, "amount": amount, "floor": floor,
                           "registry": routes, "keys": singletons if mode == "singleton" else certified,
                           "route_order": order, "feasible_routes": sorted(feasible),
                           "attempts": attempts, "skip_reasons": skipped}
            # Also replay skipped and unvisited routes to validate the registry assumptions exhaustively.
            for route in order:
                observe(route)


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with (output / "paired_search.jsonl").open("w", encoding="utf-8") as evidence:
        for row in study(output / "certificate_audit.json"):
            evidence.write(json.dumps(row) + "\n")
            rows.append(row)
    with (output / "paired_search.csv").open("w", encoding="utf-8", newline="") as sheet:
        writer = csv.DictWriter(sheet, list(rows[0])[:9], extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    summary = {}
    for k in (1, 3, 7, 15):
        summary[k] = {}
        for mode in ("fixed", "dedup", "prune", "singleton"):
            group = [row for row in rows if row["k"] == k and row["mode"] == mode]
            summary[k][mode] = {"n": len(group), "feasible": sum(row["feasible"] for row in group),
                                "qualified": sum(row["qualified"] for row in group), "replays": sum(row["replays"] for row in group),
                                "skipped": sum(row["skipped"] for row in group)}
    counts = Counter(row["case_id"] for row in rows)
    assert set(counts.values()) == {16}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Audited {len(counts)} catalogs, {len(rows)} paired search outcomes.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/pruning"))
    run(parser.parse_args().out)
