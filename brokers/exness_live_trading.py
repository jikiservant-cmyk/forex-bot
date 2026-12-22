"""Experimental separately gated real-account adapter; never used for demo.

Live mutations can lose real money. Provider interoperability is unverified.
Callers must persist an intent before invoking any mutation and reconcile it.
"""
from brokers.exness_demo import ExnessError, trusted_origin
from brokers.exness_demo_trading import DemoTradingClient


class LiveTradingClient(DemoTradingClient):
    """The shared transport calls this hook before EVERY read or mutation.

    In contrast to the demo adapter, the account must explicitly report the
    exact identity and boolean false for is_demo. Unknown values fail closed.
    """
    def _demo_access(self, client):
        account = self.account_id
        discovery = self._get(client, self.gateway, '/v1/trading/access-point?account_id=' + account)
        if discovery.get('account_id') != account:
            raise ExnessError('Discovery account mismatch')
        access = trusted_origin(discovery.get('access_point'))
        details = self._get(client, access, '/v1/configuration/accounts/' + account + '/account')
        if details.get('account_id') != account or details.get('is_demo') is not False:
            raise ExnessError('Account is not confirmed as real')
        return access

    def recent_candles(self, instrument, timeframe):
        # Read-only use of shared validation; self._demo_access verifies real.
        result = super().recent_candles(instrument, timeframe)
        result['source'] = 'exness_live_bid'
        return result
