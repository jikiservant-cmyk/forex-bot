"""No seeded data is exposed by the application."""
import unittest
from paper import PaperReplay, Candle, empty_dashboard


class EmptyDashboardTests(unittest.TestCase):
    def test_empty_state_has_no_fabricated_financial_data(self):
        self.assertEqual(empty_dashboard(), {'available': False, 'status': 'no_data', 'history': [], 'trades': []})

    def test_replay_requires_explicit_data_and_balance(self):
        with self.assertRaises(TypeError):
            PaperReplay()
        with self.assertRaises(ValueError):
            PaperReplay([], 100)
        with self.assertRaises(ValueError):
            PaperReplay([Candle('2026-01-01', 1, 1, 1, 1)] * 25, 0)
