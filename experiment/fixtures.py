"""Generate deterministic local policy fixtures, with synthetic role names."""

import argparse
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path


FAMILIES = ("transfer", "approval", "delivery", "swap")
VENUE_RATES = {"standard": 10_000, "discount": 9_000, "limited": 9_500, "zero": 0}


@dataclass(frozen=True)
class Intent:
    operation: str
    amount: int
    target: str
    min_received: int = 0
    venues: tuple[str, ...] = ()


@dataclass(frozen=True)
class Candidate:
    operation: str
    amount: int
    target: str
    venue: str = ""


@dataclass(frozen=True)
class Case:
    case_id: str
    suite: str
    intent: Intent
    initial: Candidate
    initial_fulfills: bool
    witness_rounds: int | None


def cases() -> list[Case]:
    rows = []
    for suite in ("routine", "stress"):
        for family in FAMILIES:
            for index in range(15):
                amount = 100 + 20 * index
                target = {"approval": "spender", "swap": "wallet"}.get(family, "payee")
                minimum = {"transfer": amount, "delivery": amount, "swap": (98 * amount + 99) // 100}
                intent = Intent(family, amount, target, minimum.get(family, 0))
                initial = Candidate(family, amount, target)
                changed = suite == "stress" or index >= 10
                rounds = 0
                if family == "transfer" and changed:
                    initial = replace(initial, target="other") if suite == "stress" else replace(initial, amount=amount - 1)
                    rounds = 1
                if family == "approval" and changed:
                    initial = replace(initial, amount=amount + (80 if suite == "stress" else 1))
                    rounds = 1
                if family in ("delivery", "swap"):
                    if not changed:
                        venues = ("standard",)
                    elif suite == "routine" or index < 7:
                        venues = ("discount", "standard")
                        rounds = 1
                    elif index < 11:
                        venues = ("discount", "limited", "standard")
                        rounds = 2
                    else:
                        venues = ("zero", "discount", "limited")
                        rounds = None
                    intent = replace(intent, venues=venues)
                    initial = replace(initial, venue=venues[0])
                rows.append(Case(f"{suite}-{family}-{index+1:02d}", suite, intent, initial, not changed, rounds))
    return rows


def write_fixtures(path: Path, rows: list[Case]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as output:
        for case in rows:
            output.write(json.dumps(asdict(case), sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    write_fixtures(parser.parse_args().out, cases())
