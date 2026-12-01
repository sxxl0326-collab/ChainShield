# ChainShield

**State-Diff Verification and Bounded Repair for LLM-Generated Ethereum Transactions**  
Paper authors (in order): Xiaoling Sun, Chengyan Li (corresponding author), Hechun Zhang and Yubo Zhao. Sun, Li and Zhao are at Beijing University of Technology. Zhang is at Capital University of Economics and Business.

ChainShield checks a proposed transaction before signing. It replays the candidate against a fixed Ethereum state, compares observed balance and allowance changes with a confirmed policy, and records which condition failed. During bounded route search, the verifier can skip another candidate when the adapter certifies that it also fails that predicate at the same checkpoint under the same policy. Equal margins suffice, but equal numerical values are not required. Without a certificate the wallet replays the alternative. The rate-and-fee fixture checks the stronger equality condition for its own keys.

## Reproduce a result in one command

From the repository root, run:

```sh
python verify_results.py
```

This offline check uses only the Python 3.11 standard library. It verifies the SHA-256 manifest and recomputes headline results from archived records. For example, it counts 42 versus 55 eligible-route discoveries in 64 catalogs at three retries, and 258 versus 157 logical replays at full budget. The command exits with a nonzero status on a mismatch.

## Run the verifier on a fresh EVM

Create a Python 3.11 virtual environment, activate it, then run:

```sh
python -m pip install -r experiment/requirements.in
python -m unittest discover -s experiment -p test_chainshield.py -v
python experiment/run_benchmark.py --out build/benchmark
python experiment/run_pruning_study.py --out build/pruning
python experiment/run_quote_study.py --out build/quotes
```

The tests deploy the Vyper fixtures to an in-process Py-EVM chain. One test spends 100 units against a minimum receipt of 98, observes a receipt of 90, restores the checkpoint and verifies the alternative venue. These commands require no wallet, RPC endpoint or model account. An exact Windows/Python 3.11 environment is also recorded in [the original package lock](experiment/requirements-lock-win-py311.txt). The benchmark writes fresh measurements under `build/`.

## Find the evidence for a claim

| Paper result | Where to inspect it | Interpretation |
| --- | --- | --- |
| RQ1 · violations under challenged tool output, Table 4 | [Qwen2.5 1.5B](experiment/results/tool_canary/rows.jsonl) · [Qwen2.5 7B](experiment/results/tool_canary_7b/rows.jsonl) · [controlled fixtures](experiment/results/per_case.csv) | Each model has 32 clean and 32 matched challenge records. On challenges, the ungated / argument / state-diff counts are 31 / 16 / 0 and 25 / 16 / 0, respectively. The display-tag counts are 31 and 0. |
| RQ2 · repair of model proposals | [initial proposals](experiment/results/model_study/model_attempts.jsonl) · [retries](experiment/results/model_followup/model_attempts.jsonl) · [model intervals](experiment/results/model_intervals.csv) | The original cohort contains 32 requests per model. Retry arms include only the initially rejected requests. Separate repeated-seed cohorts are in `repeated_models/` and `repeated_14b/` under `experiment/results/`. |
| RQ3 · catalog search, Figure 3 | [per-catalog records](experiment/results/pruning_study/paired_search.jsonl) · [ranking and key-subset analysis](experiment/check_review_evidence.py) | At full budget, ranking alone uses 190 replays and ranking with pruning uses 135. The ranking signal comes from the synthetic adapter's registered rates. |
| RQ3 · deployed V3 pools, Figure 4 | [observations](experiment/results/spender_grouping/observations.jsonl) · [search orderings](experiment/results/spender_grouping/searches.jsonl) | The finite-USDC setting reorders 12 observations at three trade sizes. Spender grouping finds an eligible route in 18/72 orderings. Without a residual certificate the verifier replays candidates, finding one in 72/72 at the same cost as fixed search (180 replays). |
| RQ3 · finite-approval example, Figure 5 | [tier observations](experiment/results/spender_grouping/observations.jsonl) · [figure source](paper/figures/boundary_panel.tex) | For 0.001 WETH exact output, the four tiers leave 11,985, 11,657, 5,005 and 0 USDC base units. Only the 100-bp tier meets the zero cap. |
| RQ4 · archived quotes, Figure 6 | [quotes by anchor and lag](experiment/results/block_drift/quotes.jsonl) · [anchor-bootstrap intervals](experiment/results/block_drift/summary.json) | At zero slack, 276/288 quotes meet the original floor after one block and 105/288 after 500. The denominator is 24 anchors × 4 paths × 3 input sizes. The outcome is quote retention. |
| Settlement calibration and rounding | [historical transaction index](experiment/results/historical/historical.jsonl) · [stETH observations](experiment/results/steth_history/observations.jsonl) | All 256 sampled WETH/DAI transfers or approvals match the calibration policy. A two-base-unit tolerance admits 47/47 stETH transfers, or 38/47 when strictly positive credit is also required. |

Additional records cover [24 composed calls](experiment/results/composed_routes.json), [four paired RPC caching trials](experiment/results/checkpoint_cache.json), [288 execution-time floor checks](experiment/results/block_drift/floor_binding.jsonl) and the [adapter function audit](experiment/results/adapter_audit.json). The canary directories include model manifests, scoring records and observed summaries. Pair clean and challenge records by request ID and seed.

## Figures and data provenance

The six vector figures, in manuscript order, are [system overview](paper/figures/system_map.pdf), [worked example](paper/figures/architecture.pdf), [catalog search](paper/figures/pruning_budget.pdf), [V3 grouping](paper/figures/spender_comparison.pdf), [finite-approval example](paper/figures/finite_allowance.pdf), and [quote drift](paper/figures/block_drift.pdf). To regenerate Figures 1–4 and 6 in a working copy:

```sh
python -m pip install -r paper/figures/requirements.txt
python paper/figures/draw_publication.py
```

For Figure 5, run `tectonic finite_allowance.tex` from `paper/figures/`. The wrapper typesets the same TikZ source as the paper. The Python figure script writes PDF, SVG and PNG into `paper/figures/`. These overwrite local figure outputs. The paper used Windows fonts. Font substitution on other systems can change layout; the checked-in PDFs preserve the submitted typography. Run the checksum check on a clean checkout when comparing the archived bytes.

Historical calibration uses the [pinned Intent2Tx dataset](https://huggingface.co/datasets/Intent2Tx/web3_intents_to_ethereum_transactions/tree/4d32d20c9e3363a1433e66fa658e948e73341aa8). The [sampling manifest](experiment/results/historical/manifest.json) records the source digest and sampling strata. To recollect observations, download the pinned single-step JSONL and use an archive provider that supports historical tracing. The stETH sample covers blocks 20,000,000–20,002,047. The commands below write new records in `build/`:

```sh
python experiment/run_historical.py hf_single_step_intent2tx.jsonl --out build/history
python experiment/check_steth_transfers.py --out build/steth
```

The public tool and model records contain scoring fields needed for the reported comparisons. Model inference and fork studies can be inspected through their recorded outputs; the fresh-run commands above cover the local EVM studies and the two historical collectors. The historical index identifies observations by transaction hash. Upstream data and model weights are obtained from their respective providers.

## Cite this software

The software citation retains the two authors credited in v1.0.0, Xiaoling Sun and Chengyan Li. The four-author byline above applies to the paper. Use the repository's **Cite this repository** menu or [CITATION.cff](CITATION.cff). For reproducible comparisons, record the release tag and commit SHA with your results.

## Permissions

The authors have made this artifact publicly accessible for inspection and verification. They reserve all rights in their original code and materials. Please contact the authors before reusing, modifying or redistributing those materials beyond rights provided by applicable law or GitHub's terms. Third-party software and upstream datasets remain subject to their own terms.
