"""Native aircraft project controls; validation precedes editor replacement."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tkinter import ttk, filedialog, messagebox, simpledialog
import tkinter as tk
from . import aircraft_project as project


class ProjectPanel(ttk.LabelFrame):
    def __init__(self,parent,workbench):
        super().__init__(parent,text='Aircraft project',padding=10)
        self.workbench=workbench; self.document=None; self.path=None; self.file_hash=None
        self.asset_root=None; self.modified=False
        self.host_listener=None
        self.valinor=None; self.local_link=False
        self.buttons={}
        self.summary=ttk.Label(self,text='No aircraft project open',wraplength=650)
        self.summary.pack(fill='x')
        row=ttk.Frame(self); row.pack(fill='x',pady=6)
        for label,action in [('New',self.new),('Open',self.open),('Save',self.save),('Save as',lambda:self.save(True)),('Review inputs',self.review),('Rebind design',self.rebind)]:
            self.buttons[label]=ttk.Button(row,text=label,command=lambda a=action:self.invoke(a))
            self.buttons[label].pack(side='left',padx=2)
        ttk.Button(self,text='Attach supporting file...',command=lambda:self.invoke(self.attach)).pack(anchor='w')
        scenarios=ttk.Frame(self);scenarios.pack(fill='x',pady=5)
        self.selected_scenario=tk.StringVar(self,value='Default')
        self.scenario_picker=ttk.Combobox(scenarios,textvariable=self.selected_scenario,state='readonly',width=24)
        self.scenario_picker.pack(side='left');self.scenario_picker.bind('<<ComboboxSelected>>',lambda _:self.invoke(self.switch_scenario))
        ttk.Button(scenarios,text='Duplicate scenario',command=lambda:self.invoke(self.add_scenario)).pack(side='left',padx=4)
        ttk.Button(scenarios,text='Remove scenario',command=lambda:self.invoke(self.remove_scenario)).pack(side='left')

    def invoke(self,action):
        if self.workbench.task_active: return
        try: action()
        except (ValueError,OSError,TypeError) as exc: messagebox.showerror('Aircraft project',str(exc),parent=self)

    def changed(self):
        if self.document is None:return False
        try:return project.digest(self.workbench.scenario())!=project.digest(self.document['scenario'])
        except (ValueError,TypeError):return True # Invalid edits still need the discard guard.

    def detach(self):
        self.document=None;self.path=None;self.file_hash=None;self.asset_root=None;self.modified=False
        self.summary.configure(text='No aircraft project open')
        self.scenario_picker.configure(values=[]);self.selected_scenario.set('Default')
        if self.host_listener is not None:self.host_listener('detached')

    def can_replace(self):
        dirty=self.document is not None and (self.path is None or self.modified or self.changed())
        return not dirty or messagebox.askyesno('Unsaved project','Discard unsaved project edits?',parent=self)

    def install(self,document,path=None,file_hash=None):
        document=project.validate(document)
        editor=self.workbench.configuration;draft=None
        try:old=deepcopy(self.workbench.scenario())
        except (ValueError,TypeError):
            old=json.loads(editor.serialized)
            draft=dict(text=editor.editor.get('1.0','end-1c'),dirty=editor.dirty,
                values={key:value.get() for key,value in editor.vars.items()},
                points=[editor.waypoints.item(row,'values') for row in editor.waypoints.get_children()])
        try: self.workbench.configuration.set(document['scenario'])
        except Exception:
            editor.set(old)
            if draft is not None:
                editor.loading=True
                try:
                    for key,value in draft['values'].items():editor.vars[key].set(value)
                    editor.waypoints.delete(*editor.waypoints.get_children())
                    for point in draft['points']:editor.waypoints.insert('', 'end',values=point)
                    editor.editor.delete('1.0','end');editor.editor.insert('1.0',draft['text'])
                    editor.dirty=draft['dirty']
                finally:editor.loading=False
            raise
        self.document=document; self.path=path; self.file_hash=file_hash
        self.workbench.configuration.engineering_inputs.get_design=lambda:None if self.document is None else deepcopy(self.document['design'])
        self.asset_root=None if path is None else Path(path).parent; self.modified=path is None
        self.workbench.refresh_summary(); self.update_summary()
        if self.host_listener is not None:self.host_listener('installed')

    def update_summary(self):
        d=self.document
        self.scenario_picker.configure(values=project.scenario_names(d));self.selected_scenario.set(d.get('active_scenario','Default'))
        self.summary.configure(text=f"{d['name']} · project revision {d['revision']} · design {d['design']['id']} / {d['design']['revision']} · unvalidated")

    def new(self):
        if not self.can_replace(): return
        name=simpledialog.askstring('Aircraft project','Project name',parent=self)
        if name:
            self.install(project.create(name,self.workbench.scenario()))
            if self.local_link:
                self.workbench.airframe_link.clear()
                self.local_link=False

    def switch_scenario(self):
        if self.document is None:return
        name=self.selected_scenario.get()
        if name == self.document.get('active_scenario','Default'):
            return  # Do not reparse, normalize or mark dirty on a redundant selection.
        try:
            candidate=project.select_scenario(self.document,name,current=self.workbench.scenario())
            self.install(candidate,self.path,self.file_hash);self.modified=True
        finally:self.update_summary()

    def add_scenario(self):
        if self.document is None:raise ValueError('Create or open an aircraft project first')
        name=simpledialog.askstring('Scenario','New scenario name',parent=self)
        if not name:return
        current=project.revise(self.document,scenario=self.workbench.scenario()) if self.changed() else self.document
        self.install(project.add_scenario(current,name),self.path,self.file_hash);self.modified=True

    def remove_scenario(self):
        if self.document is None:raise ValueError('Create or open an aircraft project first')
        name=self.document.get('active_scenario','Default')
        if not messagebox.askyesno('Remove scenario',f'Remove {name} and its unsaved edits?',parent=self):return
        self.install(project.remove_scenario(self.document,name),self.path,self.file_hash);self.modified=True

    def open(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('SKYFALL aircraft','*.skyfall.json *.redpoint.json'),('JSON','*.json')])
        if not path:
            return
        ProjectPanel.open_path(self,Path(path))

    def open_path(self,path):
        from .helix_exchange import restore_link
        raw=project.read_raw(path); document=project.load_captured(raw, Path(path).parent)
        design,step=restore_link(document,Path(path).parent) if document.get('assets') else (None,None)
        if not self.can_replace():
            return
        if project.read_raw(path)!=raw: raise ValueError('Project changed while opening')
        self.install(document,Path(path),hashlib.sha256(raw).hexdigest())
        if design:
            self.workbench.airframe_link.receive(design,step)
            self.workbench.show_page('airframe')
        elif getattr(self,'local_link',False):
            self.workbench.airframe_link.clear()
        self.local_link=bool(design)

    def save(self,save_as=False):
        if self.document is None: raise ValueError('Create or open an aircraft project first')
        if self.valinor is not None and not save_as:
            return self.valinor.request_save()
        path=self.path
        if save_as or path is None:
            chosen=filedialog.asksaveasfilename(parent=self,defaultextension='.skyfall.json',filetypes=[('SKYFALL aircraft','*.skyfall.json')])
            if not chosen: return
            path=Path(chosen)
        expected=self.file_hash if path==self.path else None
        if path.exists() and expected is None:
            if not messagebox.askyesno('Replace project','Replace the selected project file?',parent=self): return
            expected=hashlib.sha256(project.read_raw(path)).hexdigest()
        document=project.revise(self.document,scenario=self.workbench.scenario()) if self.changed() else deepcopy(self.document)
        h=(project.save_portable(path,document,self.asset_root,expected_sha256=expected)
           if self.asset_root is not None else project.save(path,document,expected_sha256=expected))
        if self.valinor is not None:
            self.workbench.status.set('Exported a native copy. VALINOR is still connected.')
            return
        self.document=document; self.path=path; self.file_hash=h; self.asset_root=path.parent; self.modified=False; self.update_summary()
        if self.host_listener is not None:self.host_listener('saved')

    def review(self):
        if self.document is None: raise ValueError('Create or open an aircraft project first')
        d=project.revise(self.document,scenario=self.workbench.scenario()) if self.changed() else self.document
        info=project.readiness(d)
        info['producer_configuration_id']=project.configuration_id(d) if d['design']['sha256'] else 'Bind a hashed design first'
        messagebox.showinfo('Aircraft inputs',json.dumps(info,indent=2),parent=self)

    def flight_binding(self,scenario):
        if self.document is None: return None
        bundle=scenario.get('engineering_inputs',{}).get('bundle')
        if bundle is not None and bundle['configuration_id']!=project.configuration_id(self.document):
            raise ValueError('Engineering inputs do not match the active project design revision; reimport for this design')
        candidate=project.revise(self.document,scenario=scenario) if project.digest(scenario)!=project.digest(self.document['scenario']) else deepcopy(self.document)
        candidate=project.compile_project(candidate)
        if candidate['assets']:
            if self.asset_root is None:raise ValueError('Save the aircraft project before launching its assets')
            project.verify_assets(candidate,self.asset_root)
        return dict(project_id=candidate['id'],project_revision=candidate['revision'],design=candidate['design'],
                    scenario_id=candidate.get('active_scenario','Default'),
                    inputs_sha256=project.binding(candidate),saved_project_sha256=self.file_hash,
                    assets=deepcopy(candidate['assets']),
                    unsaved_changes=self.path is None or self.modified or self.changed(),physical_qualification='not_assessed')

    def attach(self):
        if self.document is None or self.asset_root is None:raise ValueError('Save the aircraft project before attaching files')
        source=filedialog.askopenfilename(parent=self,title='Attach supporting design or evidence file')
        if not source:return
        candidate=project.revise(self.document,scenario=self.workbench.scenario()) if self.changed() else self.document
        candidate=project.attach_asset(candidate,source,self.asset_root)
        self.document=candidate;self.modified=True;self.update_summary()

    def rebind(self):
        if self.document is None: raise ValueError('Create or open an aircraft project first')
        path=filedialog.askopenfilename(parent=self,title='Select immutable HELIX design revision')
        if not path: return
        revision=simpledialog.askstring('Design revision','Revision identifier',parent=self)
        if not revision: return
        design=dict(id=Path(path).name,revision=revision,sha256=project._file_hash(path))
        if not messagebox.askyesno('Rebind aircraft','Rebind to this design and remove previous compiled aircraft/engineering inputs? Historical recordings stay unchanged.',parent=self): return
        current=project.revise(self.document,scenario=self.workbench.scenario())
        candidate=project.revise(current,design=design)
        if self.asset_root is not None:
            candidate=project.attach_asset(candidate,path,self.asset_root,role='helix-design')
            if project._file_hash(path)!=design['sha256']:
                raise ValueError('Design changed during rebinding; select it again')
        self.install(candidate,self.path,self.file_hash);self.modified=True
        if self.local_link:
            self.workbench.airframe_link.clear()
            self.local_link=False
