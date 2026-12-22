"""Local, read-only MT5 demo connector UI. No cloud connection or order routing."""
import queue
import sys
import threading
import tkinter as tk
from datetime import datetime, timezone
from tkinter import filedialog, ttk

from brokers.mt5_demo import MT5ProbeError, inspect_demo_quote
from brokers.connector_input import validate_fields



class DemoConnector(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('PipLab — MT5 Demo Connector')
        self.geometry('640x640')
        self.minsize(520, 590)
        self.configure(bg='#081a12')
        self.results = queue.Queue()
        self.busy = False
        self.path = tk.StringVar()
        self.login = tk.StringVar()
        self.server = tk.StringVar()
        self.symbol = tk.StringVar(value='EURUSD')
        self.status = tk.StringVar(value='Ready to check a demo account. No orders can be placed.')
        self._build()
        self.after(150, self._poll)

    def _build(self):
        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('Pip.TFrame', background='#081a12')
        style.configure('Pip.TLabel', background='#081a12', foreground='#eaf4e9', font=('Segoe UI', 10))
        style.configure('Muted.TLabel', background='#081a12', foreground='#9db7a3', font=('Segoe UI', 9))
        style.configure('Title.TLabel', background='#081a12', foreground='#eaf4e9', font=('Segoe UI', 22, 'bold'))
        style.configure('Pip.TButton', padding=(12, 8), font=('Segoe UI', 10, 'bold'))
        style.configure('Accent.TButton', background='#48df80', foreground='#081a12', padding=(14, 10), font=('Segoe UI', 10, 'bold'))
        frame = ttk.Frame(self, style='Pip.TFrame', padding=30)
        frame.pack(fill='both', expand=True)
        frame.columnconfigure(0, weight=1)
        ttk.Label(frame, text='PIPLAB  /  DEMO ONLY', style='Muted.TLabel').grid(row=0, column=0, sticky='w')
        ttk.Label(frame, text='Connect to MT5', style='Title.TLabel').grid(row=1, column=0, sticky='w', pady=(8, 6))
        ttk.Label(frame, text='Sign into your broker’s demo account in MT5 first.\nYour MT5 password stays in MT5 and is never entered here.', style='Muted.TLabel', justify='left').grid(row=2, column=0, sticky='w', pady=(0, 20))
        ttk.Label(frame, text='MT5 terminal application', style='Pip.TLabel').grid(row=3, column=0, sticky='w')
        path_frame = ttk.Frame(frame, style='Pip.TFrame')
        path_frame.grid(row=4, column=0, sticky='ew', pady=(5, 13))
        path_frame.columnconfigure(0, weight=1)
        ttk.Entry(path_frame, textvariable=self.path).grid(row=0, column=0, sticky='ew', ipady=5)
        ttk.Button(path_frame, text='Browse…', style='Pip.TButton', command=self.browse).grid(row=0, column=1, padx=(8, 0))
        for row, label, variable in [(5, 'Demo account number', self.login), (7, 'Broker demo server', self.server), (9, 'Symbol (include broker suffix)', self.symbol)]:
            ttk.Label(frame, text=label, style='Pip.TLabel').grid(row=row, column=0, sticky='w')
            ttk.Entry(frame, textvariable=variable).grid(row=row+1, column=0, sticky='ew', ipady=5, pady=(5, 13))
        self.test_button = ttk.Button(frame, text='Test demo connection', style='Accent.TButton', command=self.test_connection)
        self.test_button.grid(row=11, column=0, sticky='ew', pady=(4, 14))
        ttk.Label(frame, textvariable=self.status, style='Muted.TLabel', wraplength=540, justify='left').grid(row=12, column=0, sticky='w')
        ttk.Label(frame, text='Read-only check • Windows terminal required\nThe web dashboard is not connected to this tool yet.', style='Muted.TLabel', justify='left').grid(row=13, column=0, sticky='w', pady=(18, 0))

    def browse(self):
        path = filedialog.askopenfilename(title='Select your broker MT5 terminal', filetypes=[('MT5 terminal', 'terminal64.exe'), ('Applications', '*.exe')])
        if path:
            self.path.set(path)

    def test_connection(self):
        if self.busy:
            return
        if sys.platform != 'win32':
            self.status.set('This check needs Windows and a broker MT5 desktop terminal.')
            return
        try:
            fields = validate_fields(self.path.get(), self.login.get(), self.server.get(), self.symbol.get())
        except ValueError as error:
            self.status.set(str(error))
            return
        self.busy = True
        self.test_button.configure(state='disabled')
        self.status.set('Checking the demo terminal… This can take a few seconds.')
        threading.Thread(target=self._check, args=(fields,), daemon=True).start()

    def _check(self, fields):
        try:
            import MetaTrader5 as mt5
            quote = inspect_demo_quote(mt5, **fields)
            timestamp = datetime.fromtimestamp(quote.timestamp_ms / 1000, tz=timezone.utc).strftime('%d %b %Y, %H:%M:%S UTC')
            result = f'Demo connection verified. {quote.symbol}  •  Bid {quote.bid}  /  Ask {quote.ask}\nQuote time: {timestamp}. No order was sent.'
        except ImportError:
            result = 'MT5 Python support is not installed. Start the connector using the provided Windows launcher.'
        except MT5ProbeError as error:
            result = f'Connection not verified: {error}'
        except Exception:
            result = 'The connection check could not finish. Check MT5 and try again.'
        self.results.put(result)

    def _poll(self):
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.test_button.configure(state='normal')
            self.status.set(result)
        self.after(150, self._poll)


if __name__ == '__main__':
    DemoConnector().mainloop()
