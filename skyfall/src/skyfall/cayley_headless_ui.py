"""Optional native Tk controller for the explicitly separate source-FDM runner."""
import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from . import cayley_headless as backend


class HeadlessWindow:
    def __init__(self, parent):
        self.window = tk.Toplevel(parent)
        self.window.title('Cayley headless source flight · NOT JSBSim')
        self.closed = False
        self.cancel = threading.Event()
        self.results = queue.Queue()
        self.result = None
        self.busy = False
        self.aircraft = tk.StringVar(value='c172s')
        self.duration = tk.StringVar(value='10')
        self.status = tk.StringVar(value='Offline still-air flight. Source dynamics only. No native qualification.')
        ttk.Label(self.window, textvariable=self.status, wraplength=540).pack(padx=16, pady=10)
        ttk.Combobox(self.window, textvariable=self.aircraft, values=backend.AIRCRAFT, state='readonly').pack()
        ttk.Label(self.window, text='Duration seconds (0.05 to 120)').pack()
        ttk.Entry(self.window, textvariable=self.duration).pack()
        self.start = ttk.Button(self.window, text='Run source flight', command=self.run)
        self.start.pack(pady=8)
        ttk.Button(self.window, text='Cancel', command=self.cancel.set).pack()
        self.export = ttk.Button(self.window, text='Save recording…', command=self.save, state='disabled')
        self.export.pack(pady=8)
        ttk.Label(self.window, text='Default airborne start: 1000 m MSL, 30 m/s, no control events.\nUse JSON CLI requests for exact initial conditions and control schedules.').pack(padx=12, pady=8)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self._destroyed, add='+')
        self.timer = self.window.after(100, self.poll)

    def run(self):
        if self.busy or self.closed:
            return
        try:
            request = backend.default_request(self.aircraft.get())
            request['duration_s'] = float(self.duration.get())
            request = backend.validate_request(request)
        except ValueError as exc:
            messagebox.showerror('Invalid flight', str(exc), parent=self.window)
            return
        self.busy = True
        self.result = None
        self.cancel.clear()
        self.start.configure(state='disabled')
        self.export.configure(state='disabled')
        self.status.set('Running unchanged source FDM…')
        def work():
            try:
                self.results.put((backend.run(request, cancel=self.cancel), None))
            except Exception as exc:
                self.results.put((None, str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        if self.closed:
            return
        try:
            result, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            self.start.configure(state='normal')
            if error or self.cancel.is_set():
                self.status.set(error or 'Canceled; recording discarded')
            else:
                self.result = result
                self.export.configure(state='normal')
                last = result['samples'][-1]
                self.status.set(f"{result['origin']['aircraft']}: {len(result['samples'])} samples; {result['stop_reason']}. "
                                f"Final altitude {last['altitude_msl']:.1f} m MSL; TAS {last['tas']:.1f} m/s. Not a fidelity pass.")
        self.timer = self.window.after(100, self.poll)

    def save(self):
        if self.result is None or self.busy:
            return
        name = filedialog.asksaveasfilename(parent=self.window, defaultextension='.json', filetypes=[('Reference recording', '*.json')])
        if name:
            try:
                backend.save(name, self.result)
            except (OSError, ValueError) as exc:
                messagebox.showerror('Recording not saved', str(exc), parent=self.window)

    def _destroyed(self, event):
        if event.widget is self.window:
            self._cleanup()

    def _cleanup(self):
        self.closed = True
        self.cancel.set()
        try:
            self.window.after_cancel(self.timer)
        except tk.TclError:
            pass

    def close(self):
        if self.closed:
            return
        self._cleanup()
        try:
            self.window.destroy()
        except tk.TclError:
            pass


def main():
    root = tk.Tk()
    root.withdraw()
    window = HeadlessWindow(root)
    original = window.close
    def close():
        original()
        root.destroy()
    window.window.protocol('WM_DELETE_WINDOW', close)
    root.mainloop()


if __name__ == '__main__':
    main()
