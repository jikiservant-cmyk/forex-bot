"""Private, local Exness demo account diagnostic. No account data is stored."""
import os
import sys
from brokers.exness_demo import ExnessError, check_demo


def main():
    names = ('EXNESS_GATEWAY_URL', 'EXNESS_DEMO_ACCOUNT_ID', 'EXNESS_API_KEY', 'EXNESS_PRIVATE_KEY')
    values = [os.environ.get(name, '') for name in names]
    if not all(values):
        print('Missing required Exness diagnostic environment variables; see README.', file=sys.stderr)
        return 1
    try:
        check_demo(*values)
    except ExnessError as error:
        print(str(error), file=sys.stderr)
        return 1
    print('Exness demo account verified. Read-only diagnostic; no trades sent.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
