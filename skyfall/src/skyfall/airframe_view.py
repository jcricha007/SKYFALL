"""Interactive orthographic view of the checked HELIX display mesh."""
import math
import queue
import threading
from .branding import ACCENT, GRID
import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageDraw, ImageTk

from .theme import INSET, MUTED, FONT

VIEWS = {'Iso': (-32, 24), 'Top': (0, 90), 'Side': (0, 0), 'Front': (-90, 0)}


def render(triangles, size, yaw, pitch, zoom, wire, moving=False):
    width, height = size
    a, b = map(math.radians, (yaw, pitch))
    right = np.array((math.cos(a), math.sin(a), 0))
    up = np.array((-math.sin(a)*math.sin(b), math.cos(a)*math.sin(b), math.cos(b)))
    rotation = np.array((right, -up, np.cross(right, up)), dtype=np.float32)
    world = triangles[::max(1, len(triangles)//4500)] if moving else triangles
    xyz = (world.reshape(-1, 3) @ rotation.T).reshape(-1, 3, 3)
    lo, hi = xyz.min(axis=(0, 1)), xyz.max(axis=(0, 1))
    xyz -= (hi + lo) / 2
    scale = .86 * zoom * min(width/max(hi[0]-lo[0], 1e-6), height/max(hi[1]-lo[1], 1e-6))
    image = Image.new('RGB', size, INSET)
    draw = ImageDraw.Draw(image)
    for x in range(width//2 % 40, width, 40):
        draw.line((x, 0, x, height), GRID)
    for y in range(height//2 % 40, height, 40):
        draw.line((0, y, width, y), GRID)
    flat = (xyz[:, :, :2] * scale + [width/2, height/2]).reshape(-1, 6)
    if moving or wire:
        for poly in flat.tolist():
            draw.polygon(poly, outline=ACCENT if moving else MUTED)
    else:
        normals = np.cross(xyz[:, 1]-xyz[:, 0], xyz[:, 2]-xyz[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-10)
        # Screen Y points down, reversing the projected triangle winding.
        illumination = (.56 - .43 * (normals @ [-.35, -.54, .76])).clip(.33, 1)
        colors = (illumination[:, None] * [212, 226, 240]).astype('uint8')
        order = xyz[:, :, 2].mean(axis=1).argsort()
        order = order[normals[order, 2] < 0]
        for poly, rgb in zip(flat[order].tolist(), colors[order].tolist()):
            draw.polygon(poly, fill=tuple(rgb))
    return image


def _paint(mail, token, *args):
    try:
        mail.put((token, render(*args), None))
    except Exception as exc:
        mail.put((token, None, str(exc)))


class AirframeView(ttk.Frame):
    def __init__(self, parent, workbench):
        super().__init__(parent)
        self.app = workbench
        self.link = workbench.airframe_link
        self.link.changed = self.refresh
        self.mail = queue.Queue()
        self.pending = self.timer = None
        self.generation = 0
        self.running = self.moving = False
        self.yaw, self.pitch = VIEWS['Iso']
        self.zoom = 1.
        self.wire = tk.BooleanVar(self)
        self.info = tk.StringVar(self)
        self.details = tk.StringVar(self)
        self.message = tk.StringVar(self)
        self.binding = tk.StringVar(self)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        bar = ttk.Frame(self)
        bar.grid(row=0, column=0, sticky='ew', pady=(0, 8))
        for label in VIEWS:
            ttk.Button(bar, text=label, width=5, command=lambda v=label: self.view(v)).pack(side='left', padx=(0, 4))
        ttk.Checkbutton(bar, text='Wireframe', variable=self.wire, command=self.request).pack(side='left', padx=5)
        ttk.Button(bar, text='Fit', width=4, command=lambda: self.magnify(0)).pack(side='right')
        self.canvas = tk.Canvas(self, width=1, height=1, bg=INSET, highlightthickness=0)
        self.canvas.grid(row=1, column=0, sticky='nsew')
        self.canvas.bind('<Configure>', self.request)
        self.canvas.bind('<Map>', self.request)
        self.canvas.bind('<ButtonPress-1>', self.start)
        self.canvas.bind('<B1-Motion>', self.drag)
        self.canvas.bind('<ButtonRelease-1>', self.end)
        self.canvas.bind('<Double-Button-1>', lambda e: self.view('Iso'))
        self.canvas.bind('<MouseWheel>', lambda e: self.magnify(1.15 if e.delta > 0 else 1/1.15))
        self.canvas.bind('<Button-4>', lambda e: self.magnify(1.15))
        self.canvas.bind('<Button-5>', lambda e: self.magnify(1/1.15))
        self.bind('<Destroy>', self.destroyed, add='+')
        ttk.Label(self, text='Drag to orbit    /    Scroll to zoom    /    Double-click to reset',
                  style='Muted.TLabel').grid(row=2, column=0, sticky='w', pady=(7, 0))
        panel = self.panel = ttk.Frame(self, padding=(16, 0, 0, 0))
        panel.grid(row=0, column=1, rowspan=3, sticky='ns')
        ttk.Label(panel, text='HELIX DESIGN', style='Muted.TLabel').pack(anchor='w')
        ttk.Label(panel, textvariable=self.info, style='Section.TLabel', wraplength=255).pack(anchor='w', pady=(3, 8))
        ttk.Label(panel, textvariable=self.details, wraplength=255).pack(anchor='w')
        ttk.Label(panel, textvariable=self.message, style='Muted.TLabel', wraplength=255).pack(anchor='w', pady=8)
        ttk.Separator(panel).pack(fill='x', pady=6)
        self.use_visual = tk.BooleanVar(self, value=True)
        self.visual_toggle = ttk.Checkbutton(panel, text='Use HELIX mesh in Unreal',
                                             variable=self.use_visual)
        self.visual_toggle.pack(anchor='w', pady=(0, 6))
        self.actions = ttk.Frame(panel)
        self.actions.pack(fill='x')
        editor = self.app.configuration.engineering_inputs
        editor.shared_document = lambda: self.link.document
        editor.commit_link = self.commit_link
        self.review_button = ttk.Button(self.actions, text='Review HELIX properties',
                                        style='Accent.TButton', command=self.review_properties)
        self.review_button.pack(fill='x', pady=3)
        ttk.Button(self.actions, text='Review engineering inputs', command=self.inputs).pack(fill='x', pady=3)
        ttk.Button(self.actions, text='Aircraft setup', command=lambda: self.app.show_page('aircraft')).pack(fill='x', pady=3)
        ttk.Label(panel, textvariable=self.binding, style='Muted.TLabel',
                  wraplength=250).pack(anchor='w', pady=8)
        self.refresh()

    def show_binding(self):
        import json
        from .input_status import stale_binding
        scenario = json.loads(self.app.configuration.serialized)
        design = (self.app.aircraft_project.document or {}).get('design')
        if stale_binding(scenario, self.link.document, design):
            self.binding.set('Outdated inputs • Check Input status before using this mesh.')
        elif scenario.get('engineering_inputs'):
            self.binding.set('Reviewed inputs applied. Check Input status for baseline values.')
        else:
            self.binding.set('Visual only • Review properties to update the flight model.')

    def review_properties(self):
        self.inputs()
        self.app.configuration.engineering_inputs.review(linked=True)

    def commit_link(self, candidate, design):
        from .aircraft_project import create
        panel = self.app.aircraft_project
        if panel.document and panel.document['design'] == design:
            self.app.configuration.set(candidate)
            self.app.refresh_summary()
            self.show_binding()
        else:
            if not panel.can_replace():
                return False
            name = self.info.get() or 'HELIX aircraft'
            panel.install(create(name, candidate, design_id=design['id'],
                                 design_revision=design['revision'], design_sha256=design['sha256']))
            self.app.scenario_path = None
        return True

    def inputs(self):
        self.app.show_page('scenario')
        self.app.configuration.tabs.select(self.app.configuration.engineering_inputs)

    def refresh(self):
        self.moving = False
        self.first_frame = self.generation + 1
        doc = self.link.document
        name = (doc['project'].get('project') or {}).get('name') if doc else None
        self.info.set(str(name or ('Linked aircraft' if doc else 'No shared design'))[:60])
        rows = []
        if doc:
            rows.append('Revision   ' + doc['revision'][:12])
            for key, label, unit in [('span_m', 'Span', 'm'), ('chord_m', 'Chord', 'm'), ('area_m2', 'Area', 'm²')]:
                value = doc['references'].get(key)
                if type(value) in (float, int):
                    rows.append(f'{label}   {value:.4g} {unit}')
        self.details.set('\n'.join(rows))
        self.message.set(self.link.status)
        self.show_binding()
        if self.app.current_page == 'sources':
            self.app.input_status.refresh()
        self.review_button.configure(state='normal' if doc else 'disabled')
        self.visual_toggle.configure(state='normal' if doc else 'disabled')
        self.canvas.delete('all')
        self.request()

    def view(self, name):
        self.yaw, self.pitch = VIEWS[name]
        self.magnify(0)

    def magnify(self, factor):
        self.zoom = min(8., max(.25, self.zoom * factor)) if factor else 1.
        self.request()

    def start(self, event):
        self.anchor = event.x, event.y

    def drag(self, event):
        if not hasattr(self, 'anchor'):
            return
        self.moving = True
        self.yaw += (event.x - self.anchor[0]) * .5
        self.pitch = max(-90, min(90, self.pitch + (event.y - self.anchor[1]) * .5))
        self.start(event)
        self.request()

    def end(self, event):
        self.moving = False
        self.request()

    def request(self, event=None):
        self.generation += 1
        self.pending = None
        if not self.canvas.winfo_ismapped():
            return
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        if self.link.asset is None:
            self.canvas.delete('all')
            self.canvas.create_text(w/2, h/2, text=self.link.status, fill=MUTED, width=max(1, w-60),
                                    justify='center', font=(FONT, 11))
            return
        self.pending = (self.generation, self.link.asset.triangles, (w, h),
                        self.yaw, self.pitch, self.zoom, self.wire.get(), self.moving)
        if not self.running:
            self.paint()

    def paint(self):
        self.timer = None
        if self.running:
            try:
                token, frame, error = self.mail.get_nowait()
            except queue.Empty:
                self.timer = self.after(16, self.paint)
                return
            self.running = False
            if error:
                self.message.set(error)
            elif token == self.generation or (self.moving and token >= self.first_frame):
                self.image = ImageTk.PhotoImage(frame, master=self.canvas)
                self.canvas.delete('all')
                self.canvas.create_image(0, 0, image=self.image, anchor='nw')
        if self.pending:
            args, self.pending = self.pending, None
            self.running = True
            threading.Thread(target=_paint, args=(self.mail, *args), daemon=True).start()
            self.timer = self.after(16, self.paint)

    def destroyed(self, event):
        if event.widget is self and self.timer:
            self.after_cancel(self.timer)
