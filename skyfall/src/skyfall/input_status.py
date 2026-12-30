"""Summarize the data actually applied to the configured native aircraft."""
import json
from .branding import ACCENT, MUTED, NAVY, TEXT
import tkinter as tk
from tkinter import ttk

from .helix_properties import configuration, identity


def stale_binding(scenario, document, design):
    current = identity(document)
    if not current:
        return False
    bundle = scenario.get('engineering_inputs', {}).get('bundle')
    return bool((design and design.get('sha256') and current != design) or
                (bundle and bundle['configuration_id'] != configuration(current)))


def source_rows(scenario, document, design, fields, values):
    stale = stale_binding(scenario, document, design)
    model = scenario.get('aircraft_definition') or {}
    inputs = scenario.get('engineering_inputs', {}).get('bundle', {}).get('inputs', {})
    sources = model.get('sources', {})
    labels = {'calculated': 'Calculated', 'measured': 'Measured', 'assumed': 'Estimated'}
    rows = []

    def group(name, key, detail, *, domain=None):
        item = inputs.get(domain, {})
        mapped = key in item
        source = item['source'] if mapped else sources.get(key, {})
        state = labels.get(source.get('status'), 'Estimated')
        owner = 'Native definition' if model else 'Scenario baseline'
        if mapped:
            owner = {'structures': 'Structures', 'aero': 'Aerodynamics', 'cad': 'CAD'}[domain]
            text = source['reference']
            for producer in ('HELIX', 'WHISPER', 'ANVIL'):
                if producer in text:
                    owner = producer
                    break
            if key == 'reference' and owner == 'HELIX':
                state = 'Calculated'
            if stale:
                state = 'Outdated'
        elif stale and design and model:
            state = 'Outdated'
        rows.append((name, owner, state, detail))

    def field(name, key, unit):
        link = fields.get(key)
        value = str(values.get(key, '—'))
        if link and link['mode'] == 'helix' and str(link['value']) == value:
            owner, state = 'HELIX', 'Linked'
        elif link or key in values.get('edited', ()):
            owner, state = 'Scenario', 'Manual'
        else:
            owner, state = 'Scenario', 'Configured'
        rows.append((name, owner, state, value + ' ' + unit))

    mass = model.get('mass')
    if mass:
        domain = 'structures' if 'mass' in inputs.get('structures', {}) else 'cad'
        group('Mass', 'mass', f"{mass['mass_kg']:.5g} kg", domain=domain)
        group('Center of gravity', 'mass', ', '.join(f'{x:.4g}' for x in mass['cg_structural_m']) + ' m',
              domain=domain)
        group('Inertia', 'mass', 'Body axes about CG · kg m²', domain=domain)
    else:
        field('Mass', 'mass', 'kg')
        group('CG and inertia', 'mass', 'Baseline mass distribution')
    refs = model.get('reference')
    detail = (f"{refs['b_m']:.4g} m span · {refs['S_m2']:.4g} m² · {refs['cbar_m']:.4g} m chord"
              if refs else 'Baseline dimensions')
    group('Wing references', 'reference', detail, domain='cad')
    group('Aerodynamics', 'aerodynamics', 'Tables and derivatives', domain='aero')
    if model.get('coefficient_maps'):
        group('Coefficient maps', 'coefficient_maps', ', '.join(sorted(model['coefficient_maps'])), domain='aero')
    if model:
        group('Static thrust', 'propulsion', str(values.get('thrust', '—')) + ' N')
    else:
        field('Static thrust', 'thrust', 'N')
    field('Launch speed', 'exit', 'm/s')
    group('Controls', 'controls', 'Control response')
    group('Ground contacts', 'ground_contacts', 'Contact points')
    for domain, item in inputs.items():
        if 'evidence' in item and set(item) <= {'evidence', 'source', 'configuration_id'}:
            rows.append((domain.title(), 'Saved evidence', 'Outdated' if stale else 'Evidence only',
                         'No flight model changes'))
    return rows


class InputStatus(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.summary = tk.StringVar(self)
        ttk.Label(self, textvariable=self.summary, style='Section.TLabel', wraplength=810).pack(anchor='w', pady=(0, 8))
        bar = ttk.Frame(self)
        bar.pack(side='bottom', fill='x', pady=(10, 0))
        ttk.Button(bar, text='Engineering inputs', command=app.airframe.inputs).pack(side='left')
        ttk.Button(bar, text='Airframe', command=lambda: app.show_page('airframe')).pack(side='left', padx=8)
        ttk.Button(bar, text='Refresh', command=self.refresh).pack(side='right')
        ttk.Label(self, text='Source labels describe the available data. Flight accuracy remains unvalidated.',
                  style='Muted.TLabel').pack(side='bottom', anchor='w', pady=(6, 0))
        host = ttk.Frame(self)
        host.pack(fill='both', expand=True)
        columns = ('Input', 'Source', 'Status', 'Applied value or scope')
        self.table = ttk.Treeview(host, columns=columns, show='headings', height=6)
        scroll = ttk.Scrollbar(host, command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.table.pack(fill='both', expand=True)
        for name, width in zip(columns, (162, 154, 122, 332)):
            self.table.heading(name, text=name, anchor='w')
            self.table.column(name, width=width, anchor='w')
        for state, color in [('Estimated', MUTED), ('Outdated', TEXT),
                             ('Calculated', ACCENT), ('Manual', TEXT)]:
            self.table.tag_configure(state, foreground=color)
        self.table.tag_configure("Outdated", background=NAVY)

    def refresh(self):
        app = self.app
        form = app.configuration
        doc = app.airframe_link.document
        bridge = getattr(app, '_skyfall_design_bridge', None)
        fields = bridge.links.fields if bridge else {}
        self.table.delete(*self.table.get_children())
        if form.editor.get('1.0', 'end').strip() != form.serialized.strip():
            self.summary.set('Load or discard the pending JSON edits to inspect the active inputs.')
            return
        scenario = json.loads(form.serialized)
        values = {key: form.vars[key].get() for key in ('mass', 'thrust', 'exit')}
        values['edited'] = {k for k, v in values.items() if form.initial_values.get(k) != v}
        design = (app.aircraft_project.document or {}).get('design')
        if stale_binding(scenario, doc, design):
            self.summary.set('Outdated aircraft inputs • Select a baseline for this HELIX revision and review again.')
        elif scenario.get('engineering_inputs'):
            self.summary.set('Applied inputs • ' + ('HELIX ' + doc['revision'][:12] if doc else 'Saved configuration'))
        else:
            self.summary.set('Configured aircraft • No reviewed engineering bundle applied')
        for row in source_rows(scenario, doc, design, fields, values):
            self.table.insert('', 'end', values=row, tags=(row[2],))
