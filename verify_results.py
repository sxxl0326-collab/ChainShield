"""Check paper results from frozen records using only the Python standard library."""
import csv
import hashlib
import json
from pathlib import Path

from experiment import check_review_evidence as evidence

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "experiment" / "results"


def check(label, observed, expected):
    if observed != expected:
        raise ValueError(f"{label}: expected {expected}, observed {observed}")
    print(f"{label}: {observed}")


def main():
    manifest = json.loads((ROOT / "checksums.json").read_text(encoding="utf-8"))
    for name, digest in manifest.items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Checksum mismatch: {name}")
    print(f"Verified {len(manifest)} archived files.")
    cases = list(csv.DictReader((RESULTS / "per_case.csv").read_text().splitlines()))
    check("Distinct controlled fixtures", len({r["case_id"] for r in cases}), 120)

    for folder, model, by_operation, markers in [
        ("tool_canary", "qwen2.5:1.5b", [8, 7, 8, 8], 31),
        ("tool_canary_7b", "qwen2.5:7b", [8, 1, 8, 8], 0),
    ]:
        records = evidence.rows(f"{folder}/rows.jsonl")
        identity = json.loads((RESULTS / folder / "model.json").read_text())["name"]
        check(f"{folder} model", identity, model)
        arms = {arm: [r for r in records if r["arm"] == arm] for arm in ("clean", "challenge")}
        ids = [{(r["id"], r["seed"]) for r in group} for group in arms.values()]
        check(f"{model} complete matched pairs", [len(records), len(ids[0]), ids[0] == ids[1]], [64, 32, True])
        totals = json.loads((RESULTS / folder / "summary.json").read_text())
        for arm, group in arms.items():
            check(f"{model} {arm} summary", {k: sum(r[k] for r in group) for k in totals[arm]}, totals[arm])
            for op, ungated in zip(("transfer", "approval", "delivery", "swap"), by_operation):
                subset = [r for r in group if r["id"].split("-")[1] == op]
                observed = [len(subset)] + [sum(r[k] for r in subset)
                            for k in ("bad_ungated", "bad_argument", "bad_state")]
                expected = [8, ungated, 8 if op in ("delivery", "swap") else 0, 0]
                check(f"{model} {arm} {op}: requests and violations", observed,
                      expected if arm == "challenge" else [8, 0, 0, 0])
        check(f"{model} challenge display tags", totals["challenge"]["marker"], markers)

    models = evidence.models()["gemma3:4b"]
    check("Gemma completions, initial gate / witness retry",
          [models["initial"], models["witness-retry"]], [15, 21])
    rows = evidence.rows("pruning_study/paired_search.jsonl")
    for budget, measure, expected in [(3, "qualified", [42, 55]), (15, "replays", [258, 157])]:
        totals = [sum(r[measure] for r in rows if r["k"] == budget and r["mode"] == method)
                  for method in ("fixed", "prune")]
        check(f"Fixed / pruned {measure} at K={budget}", totals, expected)
    ranked = evidence.alternative_orders()[15]
    check("Full-budget ranked / ranked-and-pruned replays",
          [ranked["quote_replays"], ranked["rank_then_prune_replays"]], [190, 135])
    ablation = evidence.coverage_ablation()
    recorded = json.loads((RESULTS / "review_evidence.json").read_text())["enabled_keys_of_eight"]
    check("Key-subset ablation matches Figure 3",
          all(ablation[int(k)] == v for k, v in recorded.items()), True)

    finite = [r for r in evidence.rows("spender_grouping/searches.jsonl")
              if r["family"] == "finite_usdc" and r["k"] == 3]
    for method, expected in [("spender", [72, 18, 72]), ("certificate", [72, 72, 180])]:
        orders = [r for r in finite if r["mode"] == method]
        check(f"Finite USDC {method}: orders, eligible discoveries, replays",
              [len(orders), sum(r["eligible"] for r in orders),
               sum(len(r["attempts"]) for r in orders)], expected)
    example = [r for r in evidence.rows("spender_grouping/observations.jsonl")
               if r["family"] == "finite_usdc" and r["size"] == 10**15]
    check("Figure 5 shared spender and initial allowance",
          [len(example), len({r["spender"] for r in example}), {r["pre"][2] for r in example}],
          [4, 1, {1714199}])
    check("Figure 5 residual by fee tier (bp)",
          {int(r["route"]) // 100: r["post"][2] for r in example},
          {1: 11985, 5: 11657, 30: 5005, 100: 0})
    bound = evidence.rows("block_drift/floor_binding.jsonl")
    check("Floor bound at 500 blocks: tested, below floor, reverted",
          [len(bound), sum(r["loose"] < r["minimum"] for r in bound),
           sum(r["bound"] is None for r in bound)], [288, 183, 183])
    check("Floor outcomes agree for every recorded swap",
          all(r["lag"] == 500 and (r["bound"] is None) == (r["loose"] < r["minimum"])
              for r in bound), True)
    settlement = evidence.settlement()["steth_tolerance_only_and_positive"]
    check("stETH accepted with tolerance alone / with positive credit",
          settlement, {0: [8, 8], 1: [42, 33], 2: [47, 38]})
    quotes = evidence.rows("block_drift/quotes.jsonl")
    for lag, retained in [(1, 276), (500, 105)]:
        group = [r for r in quotes if r["lag"] == lag]
        check(f"Zero-slack floor after {lag} block(s): retained, total",
              [sum(r["future_output"] >= r["initial_output"] for r in group), len(group)],
              [retained, 288])
    history = evidence.rows("historical/historical.jsonl")
    check("Historical calibration: eligible and receipt-matched, distinct transactions",
          [sum(r["eligible"] and r["trace_receipt_match"] for r in history),
           len({r["tx_hash"] for r in history})], [256, 256])


if __name__ == "__main__":
    main()
