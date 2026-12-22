"""Input and simulator plan checks for the bounded Lab."""

from unittest import TestCase

from pydantic import ValidationError

from backend.lab_chain import OperationRejected, raw_amount
from backend.lab_schemas import Campaign
from simulator.scenarios import SCENARIOS, build_plan


class LabValidationTest(TestCase):
    def test_exact_token_parsing(self):
        self.assertEqual(raw_amount("0.000000000000000001", 18), 1)
        self.assertEqual(raw_amount("25.125", 18), 25_125 * 10**15)
        self.assertEqual(raw_amount(str(2**256 - 1), 0), 2**256 - 1)
        for raw, decimals in [("0", 18), ("1.001", 2), (str(2**256), 0)]:
            with self.subTest(raw=raw), self.assertRaises(OperationRejected):
                raw_amount(raw, decimals)

    def test_all_scenarios_and_mixed_plan_limits(self):
        campaign = Campaign(
            kind="campaign", scenarios=list(SCENARIOS), count=3, seed=42
        )
        plan = build_plan(
            campaign.seed,
            campaign.scenarios,
            campaign.count,
            ("a", "b", "c"),
            ("0x0000000000000000000000000000000000000001",),
            18,
            500 * 10**18,
        )
        self.assertEqual(len(plan), campaign.planned)
        self.assertEqual({action.scenario for action in plan}, set(SCENARIOS))
        for choices, count in [
            (["S4"], 2),
            (["S3"], 1),
            (["S6"], 1),
            (["S1", "S1"], 3),
            (list(SCENARIOS), 8),
        ]:
            with (
                self.subTest(choices=choices, count=count),
                self.assertRaises(ValidationError),
            ):
                Campaign(kind="campaign", scenarios=choices, count=count, seed=42)
