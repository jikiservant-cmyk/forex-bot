"""Input checks shared by the local Windows connector and its tests."""


def validate_fields(path, login, server, symbol):
    path, login, server, symbol = (v.strip() for v in (path, login, server, symbol))
    if not path or not login.isascii() or not login.isdigit() or int(login) <= 0 or not server or not symbol:
        raise ValueError('Choose the MT5 terminal and enter a valid demo account number, server and symbol.')
    return {'terminal_path': path, 'login': int(login), 'server': server, 'symbol': symbol}
