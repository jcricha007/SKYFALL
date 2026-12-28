"""Read-only, stopped-recording cockpit. Tk owns UI; loaders use a worker."""
from __future__ import annotations

import json
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .radio_navigation import Receiver, load_profile, load_recording


class Cockpit:
    def __init__(self, parent, poses, profile, source, *, initial=None):
        self.poses, self.profile = poses, profile
        self.window = tk.Toplevel(parent)
        self.window.title('REDPOINT recording cockpit · read-only')
        self.window.geometry('880x720')
        self.index = tk.IntVar(value=0)
        self.nav, self.adf, self.obs = tk.StringVar(value='0'), tk.StringVar(value='0'), tk.StringVar(value='0')
        self.gps = tk.StringVar(value='')
        if initial:
            self.nav.set(str(initial['nav_khz'])); self.adf.set(str(initial['adf_khz']))
            self.obs.set(str(initial['obs_deg'])); self.gps.set(initial['gps_ident'] or '')
        self.receiver = Receiver(profile)
        self.previous_index = None
        self.previous_settings = None
        self.playing = False
        self.timer = None
        ttk.Label(self.window, text='STOPPED RECORDING · NO CONTROL OUTPUT · NOT FOR REAL NAVIGATION', wraplength=840).pack()
        ttk.Label(self.window, text=source, wraplength=840).pack()
        ttk.Label(self.window, text='Operator-declared station frame: '+profile['frame_note'], wraplength=840).pack()
        ttk.Label(self.window, text=' | '.join(f"{s['ident']} {s['frequency_khz']} kHz ({s['kind']}, {'SYNTHETIC' if s['synthetic'] else 'declared'})" for s in profile['stations']), wraplength=840).pack()
        controls = ttk.Frame(self.window); controls.pack(fill='x', padx=12, pady=10)
        for title, variable in [('NAV kHz', self.nav), ('ADF kHz', self.adf), ('OBS magnetic °', self.obs)]:
            ttk.Label(controls, text=title).pack(side='left')
            ttk.Entry(controls, textvariable=variable, width=10).pack(side='left', padx=4)
        ttk.Label(controls, text='GPS direct-to').pack(side='left')
        ttk.Combobox(controls, textvariable=self.gps, values=['']+[f['ident'] for f in profile['fixes']], state='readonly', width=12).pack(side='left')
        ttk.Button(controls, text='Tune / direct-to', command=self.retune).pack(side='left', padx=4)
        self.scale = tk.Scale(self.window, from_=0, to=len(poses)-1, orient='horizontal', variable=self.index,
                              command=self.scrub, label='Recorded sample (scrubbing starts a new receiver epoch)')
        self.scale.pack(fill='x', padx=12)
        ttk.Button(self.window, text='Play / pause at recorded timestamps', command=self.toggle).pack()
        self.output = tk.Text(self.window, wrap='none', font=('Consolas', 10), state='disabled')
        self.output.pack(fill='both', expand=True, padx=12, pady=10)
        self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self.destroyed, add='+')
        self.show(0)

    def settings(self):
        return dict(nav_khz=float(self.nav.get()), adf_khz=float(self.adf.get()),
                    obs_deg=float(self.obs.get()), gps_ident=self.gps.get() or None)

    def show(self, index):
        try:
            settings = self.settings()
            if self.previous_index is None or index != self.previous_index+1 or settings != self.previous_settings:
                self.receiver = Receiver(self.profile)
            result = self.receiver.update(self.poses[index], **settings)
            self.previous_index, self.previous_settings = index, settings
            text = json.dumps(result, indent=2, allow_nan=False)
        except ValueError as exc:
            text = str(exc)
            self.playing = False
        self.output.configure(state='normal'); self.output.delete('1.0', 'end')
        self.output.insert('end', text); self.output.configure(state='disabled')

    def retune(self):
        self.previous_index = None
        self.show(self.index.get())

    def scrub(self, value):
        index = int(float(value))
        if index != self.previous_index:
            if self.playing:
                self.toggle()
            self.show(index)

    def toggle(self):
        if self.playing:
            self.playing = False
            if self.timer is not None:
                self.window.after_cancel(self.timer); self.timer = None
        else:
            self.playing = True
            self.schedule()

    def schedule(self):
        index = self.index.get()
        if not self.playing or index >= len(self.poses)-1:
            self.playing = False
            return
        delay = self.poses[index+1].t-self.poses[index].t
        self.timer = self.window.after(max(1, round(delay*1000)), self.advance)

    def advance(self):
        self.timer = None
        if not self.playing:
            return
        index = self.index.get()+1
        self.index.set(index)
        self.show(index)
        self.schedule()

    def destroyed(self, event):
        if event.widget == self.window:
            self.playing = False
            if self.timer is not None:
                try: self.window.after_cancel(self.timer)
                except tk.TclError: pass
                self.timer = None

    def close(self):
        self.window.destroy()


def open_cockpit(workbench):
    if workbench.task_active:
        messagebox.showinfo('Recording cockpit', 'Wait for the active task to finish first.')
        return
    source = filedialog.askopenfilename(title='Choose stopped poses.jsonl recording', filetypes=[('Pose recording', '*.jsonl')])
    if not source:
        return
    profile = filedialog.askopenfilename(title='Choose declared local navigation profile', filetypes=[('Navigation profile', '*.json')])
    if not profile:
        return
    # Bound input size and sample count in the loader. Never block Tk parsing
    # recordings. Each dialog owns its result queue and drops results on Close.
    owner = tk.Toplevel(workbench.root)
    owner.title('Loading recording cockpit')
    ttk.Label(owner, text='Loading bounded recording… Close to cancel.').pack(padx=20, pady=20)
    pending = queue.Queue(maxsize=1)
    def load():
        try: pending.put((load_recording(source), load_profile(profile), None))
        except Exception as exc: pending.put((None, None, str(exc)))
    threading.Thread(target=load, daemon=True, name='redpoint-cockpit-reader').start()
    timer = [None]
    def destroyed(event):
        if event.widget == owner and timer[0] is not None:
            try: owner.after_cancel(timer[0])
            except tk.TclError: pass
            timer[0] = None
    owner.bind('<Destroy>', destroyed, add='+')
    def poll():
        timer[0] = None
        if not owner.winfo_exists():
            return
        try: poses, settings, error = pending.get_nowait()
        except queue.Empty:
            timer[0] = owner.after(50, poll); return
        owner.destroy()
        if error:
            messagebox.showerror('Recording cockpit', error)
        else:
            Cockpit(workbench.root, poses, settings, source)
    timer[0] = owner.after(50, poll)
