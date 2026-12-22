import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from brokers.mt5_demo import MT5ProbeError, inspect_demo_quote


class MT5DiagnosticTests(unittest.TestCase):
    NOW = 1_800_000_000_000

    def setUp(self):
        self.mt5 = Mock()
        self.mt5.ACCOUNT_TRADE_MODE_DEMO = 0
        self.mt5.initialize.return_value = True
        self.mt5.terminal_info.return_value = SimpleNamespace(connected=True)
        self.mt5.account_info.return_value = SimpleNamespace(trade_mode=0, login=12345, server='Broker-Demo')
        self.mt5.symbol_info_tick.return_value = SimpleNamespace(bid=1.1234, ask=1.1236, time_msc=self.NOW - 1000)
        self.args = {'terminal_path': r'C:\\MT5\\terminal64.exe', 'login': 12345,
                     'server': 'Broker-Demo', 'symbol': 'EURUSD', 'now_ms': self.NOW}

    def probe(self):
        return inspect_demo_quote(self.mt5, **self.args)

    def test_valid_demo_quote_read_only(self):
        result = self.probe()
        self.assertEqual(result.symbol, 'EURUSD')
        self.assertEqual(result.bid, 1.1234)
        self.assertEqual(self.mt5.account_info.call_count, 2)
        self.mt5.order_send.assert_not_called()
        self.mt5.shutdown.assert_called_once()

    def test_real_and_contest_accounts_are_rejected(self):
        for mode in (1, 2, None):
            with self.subTest(mode=mode):
                self.mt5.account_info.return_value.trade_mode = mode
                with self.assertRaisesRegex(MT5ProbeError, 'not a demo'):
                    self.probe()
                self.mt5.symbol_info_tick.assert_not_called()
                self.mt5.order_send.assert_not_called()

    def test_mismatched_account_is_rejected_before_data(self):
        self.mt5.account_info.return_value.login = 99999
        with self.assertRaisesRegex(MT5ProbeError, 'does not match'):
            self.probe()
        self.mt5.symbol_info_tick.assert_not_called()

    def test_switching_account_during_read_is_rejected(self):
        demo = SimpleNamespace(trade_mode=0, login=12345, server='Broker-Demo')
        real = SimpleNamespace(trade_mode=2, login=12345, server='Broker-Demo')
        self.mt5.account_info.side_effect = [demo, real]
        with self.assertRaisesRegex(MT5ProbeError, 'not a demo'):
            self.probe()
        self.mt5.shutdown.assert_called_once()

    def test_missing_connection_and_initialize_failure(self):
        self.mt5.initialize.return_value = False
        with self.assertRaisesRegex(MT5ProbeError, 'initialize'):
            self.probe()
        self.mt5.shutdown.assert_called_once()
        self.mt5.initialize.return_value = True
        self.mt5.terminal_info.return_value.connected = False
        with self.assertRaisesRegex(MT5ProbeError, 'not connected'):
            self.probe()

    def test_bad_and_stale_quotes_fail_closed(self):
        for bid, ask, timestamp in [(float('nan'), 1, self.NOW), (1.2, 1.1, self.NOW),
                                     (0, 1, self.NOW), (1, 2, self.NOW - 30001),
                                     (1, 2, self.NOW + 5001)]:
            with self.subTest(bid=bid, ask=ask, timestamp=timestamp):
                self.mt5.symbol_info_tick.return_value = SimpleNamespace(bid=bid, ask=ask, time_msc=timestamp)
                with self.assertRaises(MT5ProbeError):
                    self.probe()
        self.mt5.order_send.assert_not_called()

    def test_upstream_exception_is_redacted(self):
        self.mt5.symbol_info_tick.side_effect = RuntimeError('sensitive broker secret')
        with self.assertRaises(MT5ProbeError) as error:
            self.probe()
        self.assertNotIn('sensitive', str(error.exception))
        self.mt5.shutdown.assert_called_once()

    def test_missing_symbol(self):
        self.mt5.symbol_info_tick.return_value = None
        with self.assertRaisesRegex(MT5ProbeError, 'No quote'):
            self.probe()


if __name__ == '__main__':
    unittest.main()
