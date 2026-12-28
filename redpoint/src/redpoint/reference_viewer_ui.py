"""Optional visual registration selector used by the live controls panel."""
from copy import deepcopy
from functools import partial
import tkinter as tk
import json
import queue
import threading
import uuid
from pathlib import Path
from tkinter import ttk,filedialog,messagebox
from .reference_viewer import live,viewer_command
from .visual_identity import load_identity,register


class VisualOptions(ttk.Frame):
    def __init__(self,parent,workbench):
        super().__init__(parent);self.workbench=workbench;self.identity=None
        self.geometry_job=None;self.geometry_timer=None
        self.enabled=tk.BooleanVar(self,value=False)
        ttk.Checkbutton(self,text='Open Unreal for live flight',variable=self.enabled).pack(anchor='w')
        ttk.Button(self,text='Choose registered aircraft mesh...',command=self.choose).pack(fill='x')
        ttk.Button(self,text='Register aircraft STL...',command=self.register_mesh).pack(fill='x')
        self.geometry_button=ttk.Button(self,text='Generate selected reference aircraft',command=self.generate_geometry)
        self.geometry_button.pack(fill='x')
        self.cancel_geometry_button=ttk.Button(self,text='Cancel geometry generation',command=self.cancel_geometry,state='disabled')
        self.cancel_geometry_button.pack(fill='x')
        self.label=ttk.Label(self,text='No visual registration selected',wraplength=250);self.label.pack(fill='x')
        self.bind('<Destroy>',self.geometry_destroyed,add='+')

    def geometry_destroyed(self,event):
        if event.widget is not self:return
        self.cancel_geometry()
        # Keep shutdown alive until the owned worker has cancelled its child.
        if self.geometry_job is not None:self.geometry_job['thread'].join(timeout=6)
        if self.geometry_timer is not None:self.after_cancel(self.geometry_timer);self.geometry_timer=None

    def cancel_geometry(self):
        if self.geometry_job is not None:self.geometry_job['stop'].set()

    def generate_geometry(self):
        if self.workbench.task_active or self.geometry_job is not None:return
        destination=filedialog.askdirectory(parent=self,title='Choose a folder for a new reference geometry export')
        if not destination:return
        aircraft=self.workbench.reference_setup.get()['aircraft']
        output=Path(destination)/('redpoint-'+aircraft+'-'+uuid.uuid4().hex[:12])
        job=dict(aircraft=aircraft,output=output,stop=threading.Event(),result=queue.Queue(maxsize=1))
        def work():
            from .reference_geometry import export
            try:job['result'].put((True,export(aircraft,output,stop_event=job['stop'])))
            except Exception as exc:job['result'].put((False,str(exc)))
        self.geometry_job=job
        self.geometry_button.configure(state='disabled');self.cancel_geometry_button.configure(state='normal')
        self.label.configure(text=f'Generating {aircraft} geometry...')
        job['thread']=threading.Thread(target=work,name='redpoint-reference-geometry',daemon=False);job['thread'].start()
        self.geometry_timer=self.after(50,self.poll_geometry)

    def poll_geometry(self):
        self.geometry_timer=None;job=self.geometry_job
        if job is None:return
        try:success,result=job['result'].get_nowait()
        except queue.Empty:self.geometry_timer=self.after(50,self.poll_geometry);return
        self.geometry_job=None
        self.geometry_button.configure(state='normal');self.cancel_geometry_button.configure(state='disabled')
        if not success or job['stop'].is_set():
            self.label.configure(text='Geometry cancelled' if job['stop'].is_set() else 'Geometry export failed: '+result);return
        if self.workbench.task_active or self.workbench.reference_setup.get()['aircraft']!=job['aircraft']:
            self.label.configure(text=f"Geometry saved in {job['output']}; selection changed, registration not applied");return
        self.identity=result
        self.label.configure(text=f"Generated and registered: {job['aircraft']} (neutral geometry)")

    def choose(self):
        if self.workbench.task_active or self.geometry_job is not None:return
        path=filedialog.askopenfilename(parent=self,title='Reference visual registration',filetypes=[('Visual registration','*.json')])
        if not path:return
        try:
            identity=load_identity(path)
            viewer_command(self.workbench.scenario(),identity,self.workbench.reference_setup.get()['aircraft'])
        except (ValueError,OSError,KeyError,TypeError) as exc:
            messagebox.showerror('Visual registration',str(exc),parent=self);return
        self.identity=identity;self.label.configure(text=f"Registered mesh: {identity['aircraft']}")

    def register_mesh(self):
        if self.workbench.task_active or self.geometry_job is not None:return
        mesh=filedialog.askopenfilename(parent=self,title='Choose reference aircraft STL',filetypes=[('STL mesh','*.stl')])
        if not mesh:return
        aircraft=self.workbench.reference_setup.get()['aircraft']
        dialog=tk.Toplevel(self);dialog.title('Register reference aircraft');dialog.transient(self.winfo_toplevel())
        ttk.Label(dialog,text=f'Aircraft: {aircraft}\nUse this aircraft\'s mesh and its CG in STL structural coordinates (mm).\nThis registers appearance only; it does not change flight dynamics.').grid(row=0,column=0,columnspan=2,padx=8,pady=8)
        values=[]
        for row,label in enumerate(('CG X (mm)','CG Y (mm)','CG Z (mm)','Scale'),1):
            value=tk.StringVar(dialog,value='1' if row==4 else '');values.append(value)
            ttk.Label(dialog,text=label).grid(row=row,column=0,sticky='w',padx=8)
            ttk.Entry(dialog,textvariable=value).grid(row=row,column=1,padx=8)
        def save():
            if self.workbench.task_active:return
            try:
                if self.workbench.reference_setup.get()['aircraft']!=aircraft:raise ValueError('Aircraft changed; reopen registration')
                identity=register(aircraft,mesh,[float(v.get()) for v in values[:3]],float(values[3].get()))
                viewer_command(self.workbench.scenario(),identity,aircraft)
                path=filedialog.asksaveasfilename(parent=dialog,title='Save new visual registration',defaultextension='.json',filetypes=[('Visual registration','*.json')])
                if not path:return
                with Path(path).open('x',encoding='utf-8') as stream:json.dump(identity,stream,indent=2,allow_nan=False)
            except (ValueError,OSError) as exc:messagebox.showerror('Visual registration',str(exc),parent=dialog);return
            self.identity=identity;self.label.configure(text=f'Registered mesh: {aircraft}');dialog.destroy()
        ttk.Button(dialog,text='Save and select',command=save).grid(row=5,column=0,padx=8,pady=8)
        ttk.Button(dialog,text='Cancel',command=dialog.destroy).grid(row=5,column=1)

    def prepare(self,request,runtime):
        from .live_session import run
        if self.geometry_job is not None:raise ValueError('Wait for reference geometry generation or cancel it first')
        if not self.enabled.get():return run
        if self.identity is None:raise ValueError('Choose a visual registration before opening Unreal')
        viewer_command(runtime,self.identity,request['aircraft'])
        host=self.workbench.get_viewer_host() if hasattr(self.workbench,'get_viewer_host') else None
        return partial(live,runtime=deepcopy(runtime),identity=deepcopy(self.identity),on_viewer=host)
