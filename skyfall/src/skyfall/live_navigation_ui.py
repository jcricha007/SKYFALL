"""Tk-only presentation for the desktop's bounded read-only pose feed."""
import json
import time
from .branding import NAVY, ACCENT, TEXT
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .live_navigation import PoseFeed, LiveReceiver
from .radio_navigation import load_profile


class LiveCockpit:
    def __init__(self, parent, profile, on_close, *, embedded=False):
        self.state = LiveReceiver(profile)
        self.on_close = on_close
        self.embedded = embedded
        if embedded:
            self.window = ttk.Frame(parent)
            self.window.pack(fill="both", expand=True)
        else:
            self.window = tk.Toplevel(parent)
            self.window.title('SKYFALL cockpit')
            self.window.geometry('900x720')
        self.status = tk.StringVar(value='MISSING · waiting for telemetry')
        self.nav, self.adf, self.obs = [tk.StringVar(value='0') for _ in range(3)]
        self.gps = tk.StringVar(value='')
        ttk.Label(self.window, text='SIMULATED FLIGHT INSTRUMENTS').pack()
        ttk.Label(self.window, textvariable=self.status).pack()
        ttk.Label(self.window, text='Airspeed type unspecified. QNH/slip/turn instruments unavailable. '+profile['frame_note'], wraplength=870).pack()
        ttk.Label(self.window, text=' | '.join(f"{s['ident']} {s['frequency_khz']} kHz ({s['kind']}, {'SYNTHETIC' if s['synthetic'] else 'declared'})" for s in profile['stations']), wraplength=870).pack()
        controls = ttk.Frame(self.window); controls.pack(fill='x', padx=10, pady=8)
        for label, variable in [('NAV kHz', self.nav), ('ADF kHz', self.adf), ('OBS mag °', self.obs)]:
            ttk.Label(controls, text=label).pack(side='left')
            ttk.Entry(controls, textvariable=variable, width=10).pack(side='left')
        ttk.Combobox(controls, textvariable=self.gps, values=['']+[f['ident'] for f in profile['fixes']], state='readonly', width=15).pack(side='left')
        ttk.Button(controls, text='Tune / direct-to', command=self.tune).pack(side='left')
        ttk.Button(controls, text='Stop observing', command=self.close).pack(side='left')
        panel = ttk.Frame(self.window); panel.pack(fill='x', padx=10, pady=8)
        self.readouts = {}
        for index, label in enumerate(('ROLL / PITCH', 'HEADING TRUE / MAG', 'MSL / ABOVE HOME',
                                       'AIRSPEED CHANNEL', 'GROUND / VERTICAL SPEED', 'AUTOPILOT OBSERVED')):
            box = ttk.LabelFrame(panel, text=label); box.grid(row=index//3, column=index%3, sticky='nsew', padx=4, pady=4)
            panel.columnconfigure(index%3, weight=1)
            value = tk.StringVar(value='UNAVAILABLE'); self.readouts[label] = value
            ttk.Label(box, textvariable=value, font=('Consolas', 12), wraplength=270).pack(padx=8, pady=8)
        self.indicators = tk.Canvas(self.window, height=100, bg=NAVY, highlightthickness=0)
        self.indicators.pack(fill='x', padx=12)
        self.nav_text = tk.StringVar(value='NAV / ADF / GPS: UNAVAILABLE')
        ttk.Label(self.window, textvariable=self.nav_text, font=('Consolas', 11), wraplength=870).pack(fill='x', padx=12, pady=8)
        ttk.Label(self.window, text='Diagnostics (read-only; no controller coupling)').pack(anchor='w', padx=12)
        self.output = tk.Text(self.window, height=6, state='disabled', font=('Consolas', 9), wrap='none')
        self.output.pack(fill='both', expand=True, padx=10, pady=8)
        if not embedded:
            self.window.protocol('WM_DELETE_WINDOW', self.close)
        self.window.bind('<Destroy>', self.destroyed, add='+')

    def tune(self):
        try:
            self.state.tune(nav_khz=float(self.nav.get()), adf_khz=float(self.adf.get()),
                            obs_deg=float(self.obs.get()), gps_ident=self.gps.get() or None)
        except ValueError as exc:
            messagebox.showerror('Live receiver tune', str(exc), parent=self.window)

    def refresh(self, batch, now, *, active, stopped, autopilot):
        if self.state.closed:
            return
        self.state.accept(batch)
        snapshot = self.state.snapshot(now, active=active, stopped=stopped, autopilot=autopilot)
        self.status.set(snapshot['telemetry_state'].upper()+' · '+snapshot['source'])
        self.render_panel(snapshot)
        self.output.configure(state='normal'); self.output.delete('1.0', 'end')
        self.output.insert('end', json.dumps(snapshot, indent=2, allow_nan=False))
        self.output.configure(state='disabled')

    def render_panel(self, snapshot):
        current = snapshot['current_instruments']
        for value in self.readouts.values(): value.set('UNAVAILABLE')
        self.indicators.delete('all')
        if current is None:
            self.nav_text.set('NAV / ADF / GPS: UNAVAILABLE · '+snapshot['telemetry_state'].upper())
            return
        def fmt(value, unit=''):
            return '—' if value is None else f'{value:.1f}{unit}'
        i, nav, adf, gps = (current[k] for k in ('instruments', 'nav', 'adf', 'gps'))
        self.readouts['ROLL / PITCH'].set(f"{fmt(i['roll_deg'], '°')} / {fmt(i['pitch_deg'], '°')}")
        self.readouts['HEADING TRUE / MAG'].set(f"{fmt(i['heading_true_deg'], '°')} / {fmt(i['heading_magnetic_deg'], '°')}")
        self.readouts['MSL / ABOVE HOME'].set(f"{fmt(i['altitude_msl_m'], ' m')} / {fmt(i['height_above_home_m'], ' m')}")
        self.readouts['AIRSPEED CHANNEL'].set(fmt(i['airspeed_channel_mps'], ' m/s')+
            (' TAS' if snapshot['source'] == 'cayley-reference' else ' (kind unspecified)'))
        self.readouts['GROUND / VERTICAL SPEED'].set(f"{fmt(i['groundspeed_mps'], ' m/s')} / {fmt(i['vertical_speed_mps'], ' m/s')}")
        ap = snapshot['autopilot_observation'] or {}
        self.readouts['AUTOPILOT OBSERVED'].set(ap.get('text', 'UNAVAILABLE') if ap.get('confirmed_live') else 'NO LIVE HEARTBEAT')
        for index, (name, valid, value) in enumerate((('NAV CDI', nav['valid'], nav['dots']),
                ('GLIDESLOPE', nav['gs_valid'], nav['gs_dots']), ('GPS CDI', gps['valid'], gps.get('dots')))):
            width = max(1, self.indicators.winfo_width()) / 3
            x = width * (index + .5)
            dot_spacing = min(20, max(4, (width - 30) / 10))
            self.indicators.create_text(x, 15, text=name, fill='white')
            self.indicators.create_line(x-5*dot_spacing, 52, x+5*dot_spacing, 52, fill='gray')
            for tick in range(-5, 6):
                self.indicators.create_line(x+tick*dot_spacing, 48, x+tick*dot_spacing, 56, fill='gray')
            if valid and value is not None:
                px = x+value*dot_spacing
                self.indicators.create_line(px, 32, px, 74, fill=ACCENT, width=3)
            else:
                self.indicators.create_text(x, 82, text='FLAG / UNAVAILABLE', fill=TEXT)
        self.nav_text.set(
            f"NAV {nav.get('ident') or '—'} {'VALID' if nav['valid'] else 'FLAG'} "
            f"{nav.get('to_from') or ''} · DME {fmt(nav['dme_nm'], ' NM')}"+
            (' · SYNTHETIC' if nav.get('synthetic') else '')+'\n'+
            f"ADF {adf.get('ident') or '—'} {'VALID' if adf['valid'] else 'FLAG'} · relative {fmt(adf['relative_deg'], '°')}\n"+
            f"GPS {gps.get('ident') or '—'} {'VALID' if gps['valid'] else 'FLAG'} · distance {fmt(gps.get('distance_nm'), ' NM')} · XTK {fmt(gps.get('cross_track_nm'), ' NM')}")

    def destroyed(self, event):
        if event.widget == self.window:
            self.state.close()
            self.on_close(self)

    def close(self):
        if not self.state.closed:
            self.state.close()
            self.window.destroy()


class LiveNavigationController:
    def __init__(self, root):
        self.root = root
        self.feed = PoseFeed()
        self.window = None
        self.host = None
        root.bind('<Destroy>', self.destroyed, add='+')

    def open(self):
        if self.window is not None:
            if self.host is None:
                self.window.window.lift()
                return
        path = filedialog.askopenfilename(title='Choose navigation profile matching the flight origin', filetypes=[('Navigation profile', '*.json')], parent=self.root)
        if not path:
            return
        try:
            profile = load_profile(path)
            if self.window is not None:
                self.window.close()
            self.feed.drain()  # Reopening never reuses already queued poses.
            self.window = LiveCockpit(self.host if self.host is not None else self.root,
                                      profile, self.closed, embedded=self.host is not None)
        except (OSError, ValueError) as exc:
            messagebox.showerror('Live observer', str(exc), parent=self.root)

    def closed(self, window):
        if self.window is window:
            self.window = None

    def tick(self, *, active, stopped, autopilot=None):
        batch = self.feed.drain()
        if self.window is not None:
            self.window.refresh(batch, time.monotonic(), active=active, stopped=stopped, autopilot=autopilot)

    def destroyed(self, event):
        if event.widget == self.root:
            self.close()

    def close(self):
        if self.window is not None:
            self.window.close()
