import unittest
from brokers.connector_input import validate_fields


class ConnectorInputTests(unittest.TestCase):
    def test_valid_input_is_normalized(self):
        self.assertEqual(validate_fields(' C:/mt5.exe ', ' 12345 ', ' Demo-Server ', ' EURUSD '),
                         {'terminal_path':'C:/mt5.exe', 'login':12345, 'server':'Demo-Server', 'symbol':'EURUSD'})

    def test_invalid_fields_are_rejected(self):
        for args in [('', '12', 'demo', 'EURUSD'), ('mt5', '-1', 'demo', 'EURUSD'),
                     ('mt5', '١٢', 'demo', 'EURUSD'), ('mt5', '0', 'demo', 'EURUSD'),
                     ('mt5', '12', '', 'EURUSD'), ('mt5', '12', 'demo', '')]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_fields(*args)
