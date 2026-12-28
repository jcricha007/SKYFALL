"""Mass budget and loading-case forms over shared captured assessment controls."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from .mass_sizing_ui import MassSizingPanel
from .mass_cases import (MassCasesAdapter, get_budget, set_budget, seed_budget, edit_item, remove_item,
                         validate_budget, read_cases_run, format_cases)


class MassCasesPanel(MassSizingPanel):
    tab_name = 'Mass Cases'
    adapter_type = MassCasesAdapter
    read_run = staticmethod(read_cases_run)
    format_report = staticmethod(format_cases)
    show_inventory = False

    def _build_inputs(self, row):
        ttk.Checkbutton(row, text='Reuse verified results', variable=self.reuse).pack(side='left', padx=4)
        self.configuration_picker.bind('<<ComboboxSelected>>', self._configuration_changed)
        ttk.Checkbutton(self, variable=self.confirm, text='I reviewed the whole-aircraft budget: no duplicate masses; positions use body axes, SI and PRISM nose origin.').pack(anchor='w', pady=5)
        ttk.Label(self, text='Dry items exclude the variable payload/fuel entered below. Nothing is added from design mass, engine specs or CoM layouts. Blank positions mean unknown CG.', wraplength=1000).pack(anchor='w')

    def _build_editor(self):
        row = ttk.Frame(self); row.pack(fill='x', pady=4)
        ttk.Button(row, text='Start dry-mass budget', command=self.create).pack(side='left')
        ttk.Label(row, text='Draft changes become project edits. Save Project to keep them. New variable items start unloaded in every case.').pack(side='left', padx=8)
        tables = ttk.Frame(self); tables.pack(fill='x')
        self.items = self._table(tables, 'Whole-aircraft items (dry mass; payload/fuel capacity)',
            [('name','Item',150),('category','Category',65),('mass','kg',65),('position','Body CG [m]',135)],
            [('Add',lambda: self.item_form()),('Edit',lambda: self.item_form(True)),('Delete',self.delete_item)])
        self.cases = self._table(tables, 'Independent loading cases',
            [('name','Case',140),('mass','Mass [kg]',75),('condition','Altitude / TAS / load',190)],
            [('Add',lambda: self.case_form()),('Edit',lambda: self.case_form(True)),('Delete',self.delete_case)])

    @staticmethod
    def _table(parent, title, columns, buttons):
        frame = ttk.LabelFrame(parent, text=title, padding=4); frame.pack(side='left', fill='both', expand=True, padx=2)
        table = ttk.Treeview(frame, columns=[x[0] for x in columns], show='headings', height=4, selectmode='browse')
        for key,label,width in columns: table.heading(key,text=label); table.column(key,width=width,stretch=True)
        table.pack(fill='x'); row = ttk.Frame(frame); row.pack(fill='x',pady=3)
        for label,command in buttons: ttk.Button(row,text=label,command=command).pack(side='left',padx=2)
        return table

    def _configuration_changed(self, event=None):
        self.confirm.set(False); self.refresh_saved()

    def _refresh_editor(self):
        for table in (self.items, self.cases):
            selected = table.selection()
            for child in table.get_children(): table.delete(child)
            table._previous_selection = selected
        budget = get_budget(self.get_project(), self.configuration.get())
        review_basis = (self.get_project()['engineering']['project_id'], self.configuration.get(), budget)
        if getattr(self, '_review_basis', None) != review_basis:
            self.confirm.set(False)
            self._review_basis = deepcopy(review_basis)
        if budget is None: return
        for item in budget['items']:
            pos = 'unknown' if item['position_m'] is None else ', '.join(f'{x:.4g}' for x in item['position_m'])
            self.items.insert('', 'end', iid=item['id'], values=(item['name'],item['category'],f"{item['mass_kg']:.6g}",pos))
        for case in budget['cases']:
            mass = sum(item['mass_kg'] if item['category']=='dry' else case['loads_kg'][item['id']] for item in budget['items'])
            self.cases.insert('', 'end', iid=case['id'], values=(case['name'],f'{mass:.6g}',f"{case['altitude_m']:g} m / {case['speed_m_s']:g} m/s / {case['load_factor']:g}"))
        for table in (self.items,self.cases):
            for identifier in table._previous_selection:
                if table.exists(identifier): table.selection_set(identifier)

    def _commit(self, budget, previous, configuration):
        if not self.can_write(): return False
        if get_budget(self.get_project(), configuration) != previous:
            raise ValueError('The budget changed while this form was open. Reopen the form to use current values.')
        updated = set_budget(self.get_project(), budget, configuration)
        self.confirm.set(False)
        self.set_project(updated, status='Mass budget edited; saved assessments are unchanged')
        self.refresh_saved()
        return True

    def create(self):
        if not self.can_write(): return
        try:
            configuration = self.configuration.get(); previous = get_budget(self.get_project(), configuration)
            if previous is not None: raise ValueError('This configuration already has a budget; edit its items and cases.')
            self._commit(seed_budget(self.get_project(),configuration), None, configuration)
        except Exception as exc: self._error(exc)

    def _selected(self, table, entries):
        selection = table.selection()
        if not selection: raise ValueError('Select an item/case first')
        return next(x for x in entries if x['id'] == selection[0])

    def _form(self, title, fields, initial, submit):
        dialog = tk.Toplevel(self); dialog.title(title); dialog.transient(self.winfo_toplevel()); dialog.grab_set()
        body = ttk.Frame(dialog);body.pack(fill='both',expand=True)
        canvas = tk.Canvas(body,highlightthickness=0,width=710,height=min(550,35*len(fields)))
        scrollbar = ttk.Scrollbar(body,orient='vertical',command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set);scrollbar.pack(side='right',fill='y');canvas.pack(fill='both',expand=True)
        form = ttk.Frame(canvas);canvas.create_window((0,0),window=form,anchor='nw')
        form.bind('<Configure>',lambda event:canvas.configure(scrollregion=canvas.bbox('all')))
        variables = {}
        for index, (key,label,choices) in enumerate(fields):
            ttk.Label(form,text=label,wraplength=340).grid(row=index,column=0,sticky='w',padx=10,pady=3)
            var = tk.StringVar(dialog,value=initial.get(key,'')); variables[key] = var
            widget = ttk.Combobox(form,textvariable=var,values=choices,state='readonly',width=35) if choices else ttk.Entry(form,textvariable=var,width=38)
            widget.grid(row=index,column=1,padx=10,pady=3)
        def apply():
            try:
                if submit({key:value.get() for key,value in variables.items()}): dialog.destroy()
            except Exception as exc: self._error(exc)
        row = ttk.Frame(dialog);row.pack(pady=8)
        ttk.Button(row,text='Apply to draft project',command=apply).pack(side='left',padx=4)
        ttk.Button(row,text='Cancel',command=dialog.destroy).pack(side='left',padx=4)
        return dialog

    def item_form(self, editing=False):
        if not self.can_write(): return
        try:
            configuration = self.configuration.get(); budget = get_budget(self.get_project(),configuration)
            if budget is None: raise ValueError('Start a dry-mass budget first')
            item = deepcopy(self._selected(self.items,budget['items'])) if editing else {
                'id':str(uuid4()),'name':'','category':'payload','mass_kg':1.0,'position_m':None}
            initial = {key:item[key] for key in ('name','category','mass_kg')}
            for index,key in enumerate(('x','y','z')): initial[key] = '' if item['position_m'] is None else item['position_m'][index]
            fields = [('name','Name',None),('category','Category',('dry','payload','fuel')),('mass_kg','Dry mass / payload or fuel capacity [kg]',None)]
            fields += [(key, f'Body {key} [m] (all blank = unknown)',None) for key in ('x','y','z')]
            def submit(values):
                coords = [values[key].strip() for key in ('x','y','z')]
                if any(coords) and not all(coords): raise ValueError('Supply all three coordinates or leave all blank')
                edited = {**item,'name':values['name'].strip(),'category':values['category'],'mass_kg':float(values['mass_kg']),
                    'position_m':[float(value) for value in coords] if all(coords) else None}
                return self._commit(edit_item(budget,edited),budget,configuration)
            return self._form('Edit mass item' if editing else 'Add mass item',fields,initial,submit)
        except Exception as exc: self._error(exc)

    def case_form(self, editing=False):
        if not self.can_write(): return
        try:
            configuration = self.configuration.get(); budget = get_budget(self.get_project(),configuration)
            if budget is None: raise ValueError('Start a dry-mass budget first')
            case = deepcopy(self._selected(self.cases,budget['cases'])) if editing else seed_budget(self.get_project(),configuration)['cases'][0]
            if not editing:
                case['name'] = '';case['loads_kg'] = {x['id']:0 for x in budget['items'] if x['category'] != 'dry'}
            initial = {key:case[key] for key in ('name','altitude_m','speed_m_s','load_factor')}; initial.update(case['loads_kg'])
            fields = [('name','Case name',None),('altitude_m','ISA altitude [m, 0–20000]',None),('speed_m_s','True airspeed [m/s, >0]',None),('load_factor','Positive lift load factor (0–20]',None)]
            fields += [(x['id'],f"{x['name']} [{x['category']}, kg, 0–{x['mass_kg']:g}]",None) for x in budget['items'] if x['category'] != 'dry']
            def submit(values):
                edited = {**case,'name':values['name'].strip(),'loads_kg':{x['id']:float(values[x['id']]) for x in budget['items'] if x['category'] != 'dry'},
                    **{key:float(values[key]) for key in ('altitude_m','speed_m_s','load_factor')}}
                result = deepcopy(budget)
                result['cases'] = [edited if x['id']==edited['id'] else x for x in result['cases']]
                if not editing: result['cases'].append(edited)
                validate_budget(result)
                return self._commit(result,budget,configuration)
            return self._form('Edit loading case' if editing else 'Add loading case',fields,initial,submit)
        except Exception as exc: self._error(exc)

    def delete_item(self):
        if not self.can_write(): return
        try:
            configuration=self.configuration.get();budget=get_budget(self.get_project(),configuration)
            item=self._selected(self.items,budget['items'])
            self._commit(remove_item(budget,item['id']),budget,configuration)
        except Exception as exc: self._error(exc)

    def delete_case(self):
        if not self.can_write(): return
        try:
            configuration=self.configuration.get();budget=get_budget(self.get_project(),configuration)
            case=self._selected(self.cases,budget['cases']);updated=deepcopy(budget)
            updated['cases']=[x for x in updated['cases'] if x['id']!=case['id']]
            self._commit(updated,budget,configuration)
        except Exception as exc: self._error(exc)

    def run(self):
        if self.busy() or not self.can_write(): return
        try:
            self.job = self.workspace.submit_mass_cases(self.get_project(),configuration=self.configuration.get(),
                confirm_budget=self.confirm.get(),use_cache=self.reuse.get())
            self.message.set('Running frozen loading cases; budget edits cannot change this captured request.')
            self._poll()
        except Exception as exc: self._error(exc)
