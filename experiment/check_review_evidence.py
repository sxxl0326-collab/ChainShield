"""Re-score archived observations without RPC access, inference, or EVM execution."""
from collections import Counter
import argparse
from fractions import Fraction
import json
from itertools import combinations
from math import comb
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent / "results"


def rows(name):
    return [json.loads(line) for line in (ROOT / name).read_text(encoding="utf-8").splitlines()]


def settlement():
    calls = rows("steth_history/observations.jsonl")
    counts = {}
    for tau in (0, 1, 2):
        allowed = [r for r in calls if abs(r["debit"] - r["amount"]) <= tau
                   and r["credit"] >= r["amount"] - tau]
        counts[tau] = [len(allowed), sum(r["credit"] > 0 for r in allowed)]
    finite = [r for r in rows("spender_grouping/observations.jsonl") if r["family"] == "finite_usdc"]
    result = Counter()
    for r in finite:
        before, after = r["pre"], r["post"]
        debit, credit = before[0] - after[0], after[1] - before[1]
        ceiling = r["calibrated_spend_limit"]
        assert 0 < debit <= ceiling == before[2] and credit == r["size"]
        assert after[2] == ceiling - debit and (after[2] == 0) == r["eligible"]
        result[r["size"]] += int(after[2] == 0)
    assert len(finite) == 12 and list(result.values()) == [1, 1, 1]
    return {"steth_tolerance_only_and_positive": counts, "finite_usdc_amount_pass": len(finite),
            "zero_residual_by_output_size": result}


def alternative_orders():
    """Keep the original proposal fixed; reorder only retries. Exact random expectation."""
    catalogs = [r for r in rows("pruning_study/paired_search.jsonl") if r["mode"] == "fixed" and r["k"] == 15]
    output = {}
    for k in (1, 3, 7, 15):
        expected = Fraction()
        quote_found = quote_calls = combined_found = combined_calls = 0
        for row in catalogs:
            first, *tail = row["route_order"]
            feasible = set(row["feasible_routes"])
            if first in feasible:
                expected += 1
            else:
                draws = min(k, len(tail))
                expected += 1 - Fraction(comb(len(tail) - len(feasible), draws), comb(len(tail), draws))
            # Pre-replay registry rate. Stable ties preserve original retry order.
            ranked = sorted(tail, key=lambda a: -row["keys"][a][0])
            for route in [first, *ranked[:k]]:
                quote_calls += 1
                if route in feasible:
                    quote_found += 1
                    break
            # Score a replay from the checked fixture semantics. A key becomes
            # excludable only after an attempted route fails its own margin.
            bad_rate, bad_fee = set(), set()
            calls = 0
            for route in [first, *ranked]:
                rate, fee = row["keys"][route]
                if calls == k + 1:
                    break
                if rate in bad_rate or fee in bad_fee:
                    assert route not in feasible
                    continue
                calls += 1
                short = row["amount"] * rate // 10000 < row["floor"]
                assert (not short and fee == 0) == (route in feasible)
                if route in feasible:
                    combined_found += 1
                    break
                if short:
                    bad_rate.add(rate)
                if fee:
                    bad_fee.add(fee)
            combined_calls += calls
        output[k] = {"random_expected_catalogs": float(expected), "quote_catalogs": quote_found,
                     "quote_replays": quote_calls, "rank_then_prune_catalogs": combined_found,
                     "rank_then_prune_replays": combined_calls}
    return output


def models():
    originals = rows("model_study/model_attempts.jsonl")
    retries = rows("model_followup/model_attempts.jsonl")
    fixed = json.loads((ROOT / "model_followup/summary.json").read_text())["initial_and_fixed"]
    scores = {}
    for model, report in fixed.items():
        initial = [r for r in originals if r["model"] == model and r["mode"] == "model-proposal"]
        blocked = {r["case_id"] for r in initial if not r["state_eligible"]}
        complete = sum(r["fulfilled"] and r["state_eligible"] for r in initial)
        assert len(initial) == 32 and complete == report["initial_complete"]
        assert complete == sum(r["fulfilled"] for r in initial)
        assert complete == sum(r["fulfilled"] and r["argument_eligible"] for r in initial)
        data = {"initial": complete, "raw_violations": sum(r["observation"]["status"] == "ok" and
                not r["fulfilled"] for r in initial), "argument_violations": sum(r["accepted_violation_argument"]
                for r in initial), "state_violations": sum(r["accepted_violation_state"] for r in initial),
                "fixed_final": complete + report["fixed_recovered"]}
        for mode in ("generic-retry", "witness-retry"):
            arm = [r for r in retries if r["model"] == model and r["mode"] == mode]
            assert len(arm) == len(blocked) and {r["case_id"] for r in arm} == blocked
            assert all(not r["accepted_violation_state"] for r in arm)
            data[mode] = complete + sum(r["fulfilled"] and r["state_eligible"] for r in arm)
        scores[model] = data
    return scores


def coverage_ablation():
    catalogs = [r for r in rows("pruning_study/paired_search.jsonl") if r["mode"] == "fixed" and r["k"] == 15]
    keys = sorted({(field, value) for r in catalogs for pair in r["keys"].values()
                   for field, value in enumerate(pair)})
    assert len(keys) == 8
    totals = {}
    for n in (0, 2, 4, 6, 8):
        costs = []
        for subset in combinations(keys, n):
            enabled = set(subset)
            calls = 0
            for r in catalogs:
                failed = set()
                found = False
                for route in r["route_order"]:
                    rate, fee = r["keys"][route]
                    if (0, rate) in failed or (1, fee) in failed:
                        assert route not in r["feasible_routes"]
                        continue
                    calls += 1
                    if route in r["feasible_routes"]:
                        found = True
                        break
                    if r["amount"] * rate // 10000 < r["floor"] and (0, rate) in enabled:
                        failed.add((0, rate))
                    if fee and (1, fee) in enabled:
                        failed.add((1, fee))
                assert found == r["feasible"]
            costs.append(calls)
        totals[n] = {"subsets": len(costs), "mean_replays": sum(costs) / len(costs)}
    return totals


def replay_fixed():
    from chainshield_core import Sandbox, shield
    from fixtures import Candidate, Intent
    from run_benchmark import fulfilled
    sandbox = Sandbox()
    totals = {}
    for row in rows("model_study/model_attempts.jsonl"):
        if row["mode"] != "model-proposal":
            continue
        intent = Intent(**row["intent"])
        ok, trace = shield(sandbox, intent, Candidate(**row["proposal"]), 1, guided=False)
        final = trace[-1].observation
        count = totals.setdefault(row["model"], Counter())
        count["completed"] += int(ok and fulfilled(intent, final))
        count["violations"] += int(ok and final.status == "ok" and not fulfilled(intent, final))
        count["repair_attempts"] += len(trace) - 1
        count["requests"] += 1
    return totals


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay-fixed", action="store_true", help="Also re-execute deterministic repairs on a fresh local EVM.")
    args = parser.parse_args()
    times = rows("pruning_study/route_latency.jsonl")
    print(json.dumps({"settlement": settlement(), "order_controls": alternative_orders(), "enabled_keys_of_eight": coverage_ablation(),
                      "original_model_cohorts": models(), "uncached_16_route_median_ms": {
                          m: median(r["elapsed_ms"] for r in times if r["routes"] == 16 and r["mode"] == m)
                          for m in ("fixed", "prune")}}, indent=2))
    if args.replay_fixed:
        print(json.dumps(replay_fixed(), indent=2))
