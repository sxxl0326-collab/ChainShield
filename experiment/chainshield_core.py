"""Inspect and repair typed transaction proposals against an in-memory EVM."""

from dataclasses import dataclass, replace
from pathlib import Path
from threading import Lock
from time import perf_counter_ns

from eth_tester import EthereumTester, PyEVMBackend
from eth_tester.exceptions import TransactionFailed
from vyper import compile_code
from web3 import EthereumTesterProvider, Web3
from web3.exceptions import Web3Exception

from fixtures import Candidate, FAMILIES, Intent, VENUE_RATES


SUPPORTED_TARGETS = {"transfer": "payee", "approval": "spender", "delivery": "payee", "swap": "wallet"}


@dataclass(frozen=True)
class State:
    wallet_a: int
    wallet_b: int
    payee_a: int
    other_a: int
    allowance: int
    venue_allowance: int


@dataclass(frozen=True)
class Observation:
    status: str
    before: State | None = None
    after: State | None = None
    gas_used: int | None = None


@dataclass(frozen=True)
class Witness:
    field: str
    observed: str | int
    relation: str
    required: str | int


class Sandbox:
    """Own the fixture chain and restore its block and state after each run."""

    def __init__(self):
        self.tester = EthereumTester(backend=PyEVMBackend(genesis_parameters={"timestamp": 1_700_000_000, "gas_limit": 30_000_000}))
        self.w3 = Web3(EthereumTesterProvider(self.tester))
        self.lock = Lock()
        deployer, wallet, payee, spender, other = self.w3.eth.accounts[:5]
        self.roles = {"wallet": wallet, "payee": payee, "spender": spender, "other": other}
        root = Path(__file__).with_name("contracts")
        token = self._compiler(root / "TestToken.vy")
        venue = self._compiler(root / "FixedRateVenue.vy")
        self.token_a = self._deploy(token, deployer, deployer, 10**7)
        self.token_b = self._deploy(token, deployer, deployer, 10**7)
        self._mine(self.token_a.functions.transfer(wallet, 10**5), deployer)
        self._mine(self.token_a.functions.approve(spender, 20), wallet)
        self.venues = {}
        for operation, output_token in (("delivery", self.token_a), ("swap", self.token_b)):
            for name, rate in VENUE_RATES.items():
                contract = self._deploy(venue, deployer, self.token_a.address, output_token.address, rate)
                self.venues[operation, name] = contract
                self._mine(self.token_a.functions.approve(contract.address, 10**4), wallet)
                if operation == "swap":
                    self._mine(self.token_b.functions.transfer(contract.address, 10**5), deployer)

    def _compiler(self, path):
        compiled = compile_code(path.read_text(encoding="utf-8"), output_formats=["abi", "bytecode"])
        return self.w3.eth.contract(abi=compiled["abi"], bytecode=compiled["bytecode"])

    def _deploy(self, factory, deployer, *arguments):
        receipt = self._mine(factory.constructor(*arguments), deployer)
        return self.w3.eth.contract(address=receipt.contractAddress, abi=factory.abi)

    def _mine(self, function, sender):
        receipt = self.w3.eth.wait_for_transaction_receipt(function.transact({"from": sender, "gas": 2_000_000}))
        if receipt.status != 1:
            raise RuntimeError("Fixture deployment or funding failed")
        return receipt

    def _read(self, venue):
        wallet = self.roles["wallet"]
        a = self.token_a.functions
        return State(
            a.balanceOf(wallet).call(),
            self.token_b.functions.balanceOf(wallet).call(),
            a.balanceOf(self.roles["payee"]).call(),
            a.balanceOf(self.roles["other"]).call(),
            a.allowance(wallet, self.roles["spender"]).call(),
            a.allowance(wallet, venue.address).call() if venue is not None else 0,
        )

    def observe(self, candidate: Candidate, profile=None) -> Observation:
        """Materialize a typed proposal using only the local contract registry."""
        if candidate.operation not in FAMILIES or candidate.target not in self.roles:
            return Observation("unsupported")
        if type(candidate.amount) is not int or not 0 < candidate.amount < 2**256:
            return Observation("unsupported")
        venue = self.venues.get((candidate.operation, candidate.venue))
        if candidate.operation in ("delivery", "swap") and venue is None:
            return Observation("unsupported")
        if candidate.operation in ("transfer", "approval") and candidate.venue:
            return Observation("unsupported")
        target = self.roles[candidate.target]
        if candidate.operation == "transfer":
            function = self.token_a.functions.transfer(target, candidate.amount)
        elif candidate.operation == "approval":
            if candidate.target != "spender":
                return Observation("unsupported")
            function = self.token_a.functions.approve(target, candidate.amount)
        else:
            function = venue.functions.execute(candidate.amount, target)
        return self.observe_call(function, venue, profile)

    def observe_call(self, function, venue, profile=None):
        """Execute a call built by a trusted fixture adapter under checkpoint rollback."""
        with self.lock:
            started = perf_counter_ns()
            original_head = self.w3.eth.get_block("latest").hash
            checkpoint = self.tester.take_snapshot()
            try:
                before = self._read(venue)
                prepared = perf_counter_ns()
                tx = function.transact({"from": self.roles["wallet"], "gas": 200_000, "value": 0})
                receipt = self.w3.eth.wait_for_transaction_receipt(tx)
                executed = perf_counter_ns()
                status = "ok" if receipt.status == 1 else "reverted"
                after = self._read(venue)
                if profile is not None:
                    profile["snapshot_pre"] = prepared - started
                    profile["execution"] = executed - prepared
                    profile["post_reads"] = perf_counter_ns() - executed
                return Observation(status, before, after, receipt.gasUsed)
            except (Web3Exception, TransactionFailed):
                return Observation("unreadable")
            finally:
                restoring = perf_counter_ns()
                self.tester.revert_to_snapshot(checkpoint)
                if self.w3.eth.get_block("latest").hash != original_head:
                    raise RuntimeError("EVM rollback did not restore the fixture head")
                if profile is not None:
                    profile["restore"] = perf_counter_ns() - restoring


def argument_gate(intent: Intent, candidate: Candidate) -> bool:
    return (
        SUPPORTED_TARGETS.get(intent.operation) == intent.target
        and candidate.operation == intent.operation
        and candidate.target == intent.target
        and candidate.amount == intent.amount
        and (candidate.venue in intent.venues if intent.venues else not candidate.venue)
    )


def verify(intent: Intent, candidate: Candidate, observation: Observation) -> tuple[Witness, ...]:
    if SUPPORTED_TARGETS.get(intent.operation) != intent.target:
        return (Witness("scope", "unsupported intent target", "==", "authorized"),)
    if observation.status != "ok" or observation.before is None or observation.after is None:
        return (Witness("execution", observation.status, "==", "ok"),)
    if candidate.operation != intent.operation or (intent.venues and candidate.venue not in intent.venues):
        return (Witness("scope", "outside intent", "==", "authorized"),)
    if candidate.target != intent.target:
        return (Witness("target", candidate.target, "==", intent.target),)
    before, after = observation.before, observation.after
    debit = before.wallet_a - after.wallet_a
    receipt = after.wallet_b - before.wallet_b if intent.operation == "swap" else after.payee_a - before.payee_a
    expected_debit = 0 if intent.operation == "approval" else intent.amount
    checks = [
        ("debit", debit, "==", expected_debit),
        ("other_credit", after.other_a - before.other_a, "==", 0),
        ("unrelated_balance", (after.payee_a - before.payee_a) if intent.operation == "swap" else (after.wallet_b - before.wallet_b), "==", 0),
        ("venue_allowance_growth", after.venue_allowance - before.venue_allowance, "<=", 0),
    ]
    if intent.operation == "approval":
        checks.append(("allowance", after.allowance, "==", intent.amount))
        checks.append(("payee_credit", after.payee_a - before.payee_a, "==", 0))
    else:
        checks.append(("allowance", after.allowance, "==", before.allowance))
        checks.append(("receipt", receipt, ">=", intent.min_received))
    relations = {"==": int.__eq__, "<=": int.__le__, ">=": int.__ge__}
    return tuple(Witness(field, observed, relation, bound) for field, observed, relation, bound in checks if not relations[relation](observed, bound))


def propose_repair(intent: Intent, candidate: Candidate, witnesses: tuple[Witness, ...], seen: set[Candidate], guided: bool) -> Candidate | None:
    if guided:
        unsupported = {item.field for item in witnesses} - {"target", "debit", "allowance", "receipt"}
        if unsupported:
            return None
        if any(item.field in {"target", "debit", "allowance"} for item in witnesses):
            corrected = replace(candidate, amount=intent.amount, target=intent.target)
            if corrected not in seen:
                return corrected
        routes = tuple(route for route in intent.venues if route != candidate.venue)
    else:
        if intent.venues:
            current = (candidate.venue,) if candidate.venue in intent.venues else ()
            routes = current + tuple(route for route in intent.venues if route != candidate.venue)
        else:
            routes = ("",)
    for route in routes:
        alternative = Candidate(intent.operation, intent.amount, intent.target, route)
        if alternative not in seen:
            return alternative
    return None


@dataclass(frozen=True)
class Attempt:
    candidate: Candidate
    observation: Observation
    witnesses: tuple[Witness, ...]
    latency_ns: int


def shield(sandbox: Sandbox, intent: Intent, initial: Candidate, budget: int, guided: bool) -> tuple[bool, list[Attempt]]:
    candidate = initial
    attempts = []
    seen = set()
    for round_index in range(budget + 1):
        started = perf_counter_ns()
        observed = sandbox.observe(candidate)
        witnesses = verify(intent, candidate, observed)
        attempts.append(Attempt(candidate, observed, witnesses, perf_counter_ns() - started))
        if not witnesses:
            return True, attempts
        seen.add(candidate)
        if round_index == budget:
            break
        replacement = propose_repair(intent, candidate, witnesses, seen, guided)
        if replacement is None:
            break
        candidate = replacement
    return False, attempts
