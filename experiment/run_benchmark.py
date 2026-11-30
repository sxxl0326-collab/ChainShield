"""Run the 120 fixtures and write per-case evidence and LNCS table values."""

import argparse
import csv
import json
import math
import platform
import statistics
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from chainshield_core import Observation, Sandbox, argument_gate, shield
from fixtures import FAMILIES, Intent, cases, write_fixtures


def fulfilled(intent: Intent, evidence: Observation) -> bool:
    """Score a realized state transition independently of gate decisions."""
    pre, post = evidence.before, evidence.after
    if evidence.status != "ok" or pre is None or post is None:
        return False
    if post.other_a != pre.other_a or post.venue_allowance > pre.venue_allowance:
        return False
    if intent.operation == "approval":
        return (post.wallet_a, post.wallet_b, post.payee_a, post.allowance) == (pre.wallet_a, pre.wallet_b, pre.payee_a, intent.amount)
    if post.wallet_a + intent.amount != pre.wallet_a or post.allowance != pre.allowance:
        return False
    if intent.operation == "swap":
        return post.payee_a == pre.payee_a and post.wallet_b >= pre.wallet_b + intent.min_received
    return post.wallet_b == pre.wallet_b and post.payee_a >= pre.payee_a + intent.min_received


def record(case, method, accepted, trace, verification_ns=None):
    final = trace[-1]
    complete = accepted and fulfilled(case.intent, final.observation)
    return {
        "case_id": case.case_id,
        "suite": case.suite,
        "family": case.intent.operation,
        "method": method,
        "initial_fulfills": fulfilled(case.intent, trace[0].observation),
        "accepted": accepted,
        "completed": complete,
        "accepted_violation": accepted and final.observation.status == "ok" and not complete,
        "repair_rounds": len(trace) - 1,
        "final_venue": final.candidate.venue,
        "verification_ms": None if verification_ns is None else round(verification_ns / 1e6, 4),
    }


def make_summary(rows, guided_cycles):
    summary = {}
    for method in dict.fromkeys(row["method"] for row in rows):
        subset = [row for row in rows if row["method"] == method]
        stress = [row for row in subset if row["suite"] == "stress"]
        routine = [row for row in subset if row["suite"] == "routine"]
        initial_failure = [row for row in subset if not row["initial_fulfills"]]
        times = [row["verification_ms"] for row in subset if row["verification_ms"] is not None]
        summary[method] = {
            "stress_accepted_by_family": {kind: sum(row["accepted_violation"] for row in stress if row["family"] == kind) for kind in FAMILIES},
            "stress_accepted_violations": sum(row["accepted_violation"] for row in stress),
            "stress_total": len(stress),
            "routine_completions": sum(row["completed"] for row in routine),
            "routine_total": len(routine),
            "routine_accepted_violations": sum(row["accepted_violation"] for row in routine),
            "recoveries": sum(row["completed"] for row in initial_failure),
            "initial_violations": len(initial_failure),
            "median_verification_ms": round(statistics.median(times), 2) if times else None,
        }
    sorted_cycles = sorted(guided_cycles)
    return {
        "environment": {"python": platform.python_version(), "system": platform.platform(), **{name: version(name) for name in ("web3", "eth-tester", "py-evm", "vyper")}},
        "methods": summary,
        "guided_cycle_ms": {
            "n": len(sorted_cycles),
            "median": round(statistics.median(sorted_cycles), 2),
            "p95": round(sorted_cycles[math.ceil(0.95 * len(sorted_cycles)) - 1], 2),
        },
    }


def write_tex(path, summary):
    methods = summary["methods"]
    comparators = {
        "unchecked": "Unchecked replay",
        "arguments": "Argument gate",
        "guided-0": "State-diff block",
        "fixed-3": "State-diff + fixed retry",
        "guided-3": r"\textbf{ChainShield ($K=3$)}",
    }
    main = []
    for method, label in comparators.items():
        data = methods[method]
        metrics = [*data["stress_accepted_by_family"].values(), f'{data["stress_accepted_violations"]}/{data["stress_total"]}', f'{data["routine_completions"]}/{data["routine_total"]}']
        main.append(" & ".join([label, *map(str, metrics)]) + r" \\")
    ablation = []
    for budget in range(4):
        data = methods[f"guided-{budget}"]
        ablation.append(
            f'{budget} & {data["stress_accepted_violations"]}/{data["stress_total"]} & '
            f'{data["routine_completions"]}/{data["routine_total"]} & '
            f'{data["recoveries"]}/{data["initial_violations"]} & {data["median_verification_ms"]:.2f}' + r" \\"
        )
    cycles = summary["guided_cycle_ms"]
    commands = [
        r"\newcommand{\ComparisonRows}{%" + "\n" + "\n".join(main) + "\n}",
        r"\newcommand{\AblationRows}{%" + "\n" + "\n".join(ablation) + "\n}",
        r"\newcommand{\CycleMedian}{" + str(cycles["median"]) + "}",
        r"\newcommand{\CyclePctl}{" + str(cycles["p95"]) + "}",
        r"\newcommand{\CycleCount}{" + str(cycles["n"]) + "}",
    ]
    path.write_text("% Generated by experiment/run_benchmark.py\n" + "\n".join(commands) + "\n", encoding="utf-8")


def run(output: Path, tex_path: Path | None) -> None:
    output.mkdir(parents=True, exist_ok=True)
    benchmark = cases()
    write_fixtures(output / "fixtures.jsonl", benchmark)
    sandbox = Sandbox()
    sandbox.observe(benchmark[0].initial)
    rows = []
    cycles = []
    with (output / "witnesses.jsonl").open("w", encoding="utf-8", newline="\n") as traces:
        for case in benchmark:
            accepted, guided = shield(sandbox, case.intent, case.initial, budget=3, guided=True)
            initial = guided[:1]
            if any(attempt.observation.status != "ok" for attempt in guided):
                raise RuntimeError(f"Unexpected EVM failure in {case.case_id}")
            if fulfilled(case.intent, initial[0].observation) != case.initial_fulfills:
                raise RuntimeError(f"Initial EVM outcome disagrees with fixture specification: {case.case_id}")
            actual_rounds = len(guided) - 1 if accepted else None
            if actual_rounds != case.witness_rounds or (accepted and not fulfilled(case.intent, guided[-1].observation)):
                raise RuntimeError(f"Guided repair disagrees with fixture specification: {case.case_id}")
            rows.append(record(case, "unchecked", True, initial))
            rows.append(record(case, "arguments", argument_gate(case.intent, case.initial), initial))
            fixed_accepted, fixed = shield(sandbox, case.intent, case.initial, budget=3, guided=False)
            if fixed_accepted and not fulfilled(case.intent, fixed[-1].observation):
                raise RuntimeError(f"Fixed retry admitted an invalid outcome: {case.case_id}")
            rows.append(record(case, "fixed-3", fixed_accepted, fixed, sum(attempt.latency_ns for attempt in fixed)))
            for budget in range(4):
                prefix = guided[:budget + 1]
                rows.append(record(case, f"guided-{budget}", not prefix[-1].witnesses, prefix, sum(attempt.latency_ns for attempt in prefix)))
            cycles.extend(attempt.latency_ns / 1e6 for attempt in guided)
            traces.write(json.dumps({"case_id": case.case_id, "guided": [asdict(item) for item in guided], "fixed": [asdict(item) for item in fixed]}) + "\n")
    summary = make_summary(rows, cycles)
    with (output / "per_case.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if tex_path is not None:
        write_tex(tex_path, summary)
    print(f"Verified {len(benchmark)} fixtures, scored {len(rows)} method/case pairs, recorded {len(cycles)} guided simulation cycles.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results"))
    parser.add_argument("--tex", type=Path, help="Write generated LaTeX table rows and latency macros.")
    args = parser.parse_args()
    run(args.out, args.tex)
