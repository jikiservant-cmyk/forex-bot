import unittest
from brokers.live_risk import check_entry_snapshot
from brokers.exness_demo import ExnessError


class LiveRiskTests(unittest.TestCase):
    def setUp(self):
        self.policy={'LIVE_MIN_EQUITY':'100', 'LIVE_MIN_FREE_MARGIN':'50', 'LIVE_MAX_MARGIN_PERCENT':'20'}
        self.snapshot={'positions':[], 'orders':[], 'account_state':{'equity':'100', 'free_margin':'50', 'used_margin':'20'}}
    def test_explicit_policy_and_valid_state(self):
        check_entry_snapshot(self.snapshot,self.policy)
    def test_missing_config_and_invalid_data_fail_closed(self):
        for policy in ({}, {**self.policy,'LIVE_MAX_MARGIN_PERCENT':'101'}, {**self.policy,'LIVE_MIN_EQUITY':'NaN'}):
            with self.assertRaises(ExnessError):check_entry_snapshot(self.snapshot,policy)
        for snap in ({}, {'positions':[], 'orders':[], 'account_state':{}}, {**self.snapshot,'positions':[{}]},
                     {**self.snapshot,'orders':[{}]}, {**self.snapshot,'account_state':{'equity':'99','free_margin':'50','used_margin':'0'}},
                     {**self.snapshot,'account_state':{'equity':'100','free_margin':'49','used_margin':'0'}},
                     {**self.snapshot,'account_state':{'equity':'100','free_margin':'50','used_margin':'20.01'}},
                     {**self.snapshot,'account_state':{'equity':'nan','free_margin':'50','used_margin':'0'}}):
            with self.subTest(snap=snap),self.assertRaises(ExnessError):check_entry_snapshot(snap,self.policy)
