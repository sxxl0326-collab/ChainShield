import unittest
from dataclasses import replace

from chainshield_core import Observation, Sandbox, argument_gate, shield, verify
from fixtures import Candidate, cases


class ChainShieldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sandbox = Sandbox()
        cls.fixtures = {case.case_id: case for case in cases()}

    def test_swap_witness_records_amount_and_bound(self):
        case = self.fixtures["stress-swap-01"]
        self.assertTrue(argument_gate(case.intent, case.initial))
        rejected, trace = shield(self.sandbox, case.intent, case.initial, 0, True)
        self.assertFalse(rejected)
        witness, = trace[0].witnesses
        self.assertEqual((witness.field, witness.observed, witness.required), ("receipt", 90, 98))
        accepted, trace = shield(self.sandbox, case.intent, case.initial, 1, True)
        self.assertTrue(accepted)
        self.assertEqual(trace[1].candidate.venue, "standard")
        self.assertEqual(trace[0].observation.before.wallet_a, trace[1].observation.before.wallet_a)

    def test_approval_uses_final_allowance(self):
        case = self.fixtures["stress-approval-01"]
        observed = self.sandbox.observe(case.initial)
        self.assertEqual(observed.before.allowance, 20)
        self.assertEqual(observed.after.allowance, 180)
        witness, = verify(case.intent, case.initial, observed)
        self.assertEqual((witness.field, witness.observed, witness.required), ("allowance", 180, 100))

    def test_zero_receipt_and_exhausted_alternatives_block(self):
        case = self.fixtures["stress-swap-15"]
        accepted, trace = shield(self.sandbox, case.intent, case.initial, 3, True)
        self.assertFalse(accepted)
        self.assertEqual(len(trace), 3)
        first, = trace[0].witnesses
        self.assertEqual((first.field, first.observed), ("receipt", 0))

    def test_revert_restores_state_and_blocks(self):
        case = self.fixtures["routine-transfer-01"]
        head = self.sandbox.w3.eth.get_block("latest").hash
        impossible = Candidate("transfer", 10**7, "payee")
        observed = self.sandbox.observe(impossible)
        self.assertEqual(observed.status, "reverted")
        witness, = verify(case.intent, impossible, observed)
        self.assertEqual(witness.field, "execution")
        self.assertEqual(self.sandbox.w3.eth.get_block("latest").hash, head)

    def test_registered_projection_rejects_other_swap_recipient(self):
        case = self.fixtures["routine-swap-01"]
        intent = replace(case.intent, target="payee")
        proposal = replace(case.initial, target="payee")
        self.assertFalse(argument_gate(intent, proposal))
        witness, = verify(intent, proposal, self.sandbox.observe(proposal))
        self.assertEqual(witness.field, "scope")

    def test_swap_predicates_isolate_unexpected_effects(self):
        case = self.fixtures["routine-swap-01"]
        observed = self.sandbox.observe(case.initial)
        self.assertFalse(verify(case.intent, case.initial, observed))
        perturbations = {
            "debit": {"wallet_a": observed.after.wallet_a - 1},
            "receipt": {"wallet_b": observed.before.wallet_b + case.intent.min_received - 1},
            "other_credit": {"other_a": observed.before.other_a + 1},
            "allowance": {"allowance": observed.before.allowance + 1},
            "venue_allowance_growth": {"venue_allowance": observed.before.venue_allowance + 1},
            "unrelated_balance": {"payee_a": observed.before.payee_a + 1},
        }
        for expected, values in perturbations.items():
            with self.subTest(expected=expected):
                mutated = replace(observed, after=replace(observed.after, **values))
                witness, = verify(case.intent, case.initial, mutated)
                self.assertEqual(witness.field, expected)

    def test_evidence_missing_fails_closed_and_floor_is_inclusive(self):
        case = self.fixtures["routine-swap-01"]
        observed = self.sandbox.observe(case.initial)
        for incomplete in (Observation("unreadable"), replace(observed, after=None)):
            witness, = verify(case.intent, case.initial, incomplete)
            self.assertEqual(witness.field, "execution")
        exact = replace(observed, after=replace(observed.after, wallet_b=observed.before.wallet_b + case.intent.min_received))
        self.assertFalse(verify(case.intent, case.initial, exact))


if __name__ == "__main__":
    unittest.main()
