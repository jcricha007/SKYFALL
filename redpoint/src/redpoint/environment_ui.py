"""Explicit opt-in environment authoring, saved in the native scenario."""
from copy import deepcopy
import gc
import json
import queue
import threading
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from .aircraft_definition import digest
from .flight_environment import default_environment, validate_environment
from .model import resolve


class EnvironmentEditor(ttk.Frame):
    def __init__(self,parent,get_scenario,set_scenario):
        super().__init__(parent,padding=12)
        self.get_scenario,self.set_scenario=get_scenario,set_scenario
        self.base=None
        self.weather_review=None
        self.weather_pending=False
        self.weather_generation=0
        self.weather_import_generation=None
        self.weather_poll=None
        self.bind("<Destroy>",self._destroyed,add="+")
        ttk.Label(self,text='Weather, sensors and physical terrain',style='Section.TLabel').pack(anchor='w')
        ttk.Label(self,text='N/E/D wind in m/s; positive down. Terrain heights are metres above simulation home.\n'
                  'Synthetic turbulence is unqualified. Sensor effects apply to JSON IMU/airspeed; sloped contact stops the run.',
                  wraplength=850).pack(anchor='w',pady=8)
        row=ttk.Frame(self);row.pack(fill='x')
        for label,callback in (('Apply environment',self.apply),('Disable environment',self.disable),
                               ('Import terrain grid…',self.terrain),('Reload scenario',self.reload)):
            ttk.Button(row,text=label,command=callback).pack(side='left',padx=(0,6))
        weather_row=ttk.Frame(self);weather_row.pack(fill='x',pady=(6,0))
        self.weather_import_button=ttk.Button(weather_row,text='Import historical weather...',command=self.weather)
        self.weather_import_button.pack(side='left',padx=(0,6))
        self.weather_cancel_button=ttk.Button(weather_row,text='Cancel import',command=self.cancel_weather,state='disabled')
        self.weather_cancel_button.pack(side='left',padx=(0,6))
        self.weather_remove_button=ttk.Button(weather_row,text='Remove historical weather',command=self.remove_weather)
        self.weather_remove_button.pack(side='left')
        self.weather_review_button=ttk.Button(weather_row,text='Review archived hours...',command=self.review_weather)
        self.weather_review_button.pack(side='left',padx=6)
        self.status=tk.StringVar(self);ttk.Label(self,textvariable=self.status,wraplength=850).pack(anchor='w',pady=8)
        host=ttk.Frame(self);host.pack(fill='both',expand=True)
        self.editor=tk.Text(host,wrap='none',undo=True,height=12)
        scroll=ttk.Scrollbar(host,orient='vertical',command=self.editor.yview)
        self.editor.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right',fill='y');self.editor.pack(fill='both',expand=True)

    def populate(self,scenario):
        self.weather_generation+=1
        self.base=digest(scenario)
        self.editor.delete('1.0','end')
        self.editor.insert('1.0',json.dumps(scenario.get('flight_environment') or default_environment(),indent=2))
        self.status.set('Environment active; save the scenario to retain edits.' if scenario.get('flight_environment')
                        else 'Environment inactive. Review settings and Apply to enable.')
        historical=(scenario.get('flight_environment') or {}).get('historical_weather')
        if historical is not None:
            self.weather_status(historical)

    def _destroyed(self,event):
        if event.widget is self:
            self.weather_generation+=1
            if self.weather_poll is not None:
                self.after_cancel(self.weather_poll)
                self.weather_poll=None

    def cancel_weather(self):
        self.weather_generation+=1
        self.weather_cancel_button.configure(state='disabled')
        self.status.set('Weather import discarded. Draft and scenario unchanged; pending file read may finish in the background.')

    def guarded(self,action):
        try: action()
        except (ValueError,OSError,TypeError,KeyError) as exc:messagebox.showerror('Flight environment',str(exc),parent=self)

    def apply(self):
        def action():
            if self.weather_pending and self.weather_import_generation==self.weather_generation:
                raise ValueError('Wait for the pending weather file read or cancel import before applying the environment.')
            scenario=self.get_scenario()
            if digest(scenario)!=self.base:raise ValueError('Scenario changed; reload before applying this environment draft.')
            result=deepcopy(scenario)
            result['flight_environment']=validate_environment(json.loads(self.editor.get('1.0','end')))
            resolve(result);self.set_scenario(result)
        self.guarded(action)

    def disable(self):
        self.weather_generation+=1
        def action():
            scenario=deepcopy(self.get_scenario());scenario.pop('flight_environment',None);self.set_scenario(scenario)
        self.guarded(action)

    def reload(self):self.guarded(lambda:self.populate(self.get_scenario()))

    def terrain(self):
        path=filedialog.askopenfilename(parent=self,filetypes=[('Relative-height terrain JSON','*.json')])
        if not path:return
        def action():
            if Path(path).stat().st_size>1_000_000:raise ValueError('Terrain grid exceeds 1 MB')
            document=json.loads(self.editor.get('1.0','end'))
            document['terrain']=json.loads(Path(path).read_text(encoding='utf-8-sig'))
            validate_environment(document)
            self.editor.delete('1.0','end');self.editor.insert('1.0',json.dumps(document,indent=2))
            self.status.set('Terrain draft imported. Review its source and relative heights, then Apply environment.')
        self.guarded(action)

    def weather_status(self,snapshot):
        from .historical_weather import conditions, LIMITATIONS
        values=conditions(snapshot); request=snapshot['request']; raw=snapshot['response']
        self.status.set(f"ERA5 {values['sample_utc']} requested {request['latitude']}, {request['longitude']}; "
            f"grid {raw['latitude']}, {raw['longitude']} at {raw['elevation']} m. "
            f"N/E/D wind {values['wind_ned_mps'][0]:.2f}/{values['wind_ned_mps'][1]:.2f}/0 m/s; "
            f"ISA offset {values['temperature_offset_c']:+.2f} C; sea-level pressure {values['pressure_sl_pa']/100:.1f} hPa. "
            f"Replaces manual atmosphere and steady wind. {LIMITATIONS} Review and Apply.")

    def weather(self):
        if self.weather_pending:return
        path=filedialog.askopenfilename(parent=self,filetypes=[('Frozen ERA5 weather snapshot','*.json')])
        if not path:return
        def action():
            scenario=deepcopy(self.get_scenario())
            original_scenario=digest(scenario)
            original_text=self.editor.get('1.0','end')
            document=json.loads(original_text)
            generation=self.weather_generation
            self.weather_import_generation=generation
            result=queue.Queue(maxsize=1)
            self.weather_pending=True
            self.weather_import_button.configure(state='disabled')
            self.weather_cancel_button.configure(state='normal')
            self.status.set('Reading and validating weather in the background. Draft and scenario unchanged.')

            def work():
                try:
                    from .historical_weather import load, attach
                    snapshot=load(path)
                    attach(scenario,snapshot)
                    document['historical_weather']=snapshot
                    validate_environment(document)
                    result.put((snapshot,json.dumps(document,indent=2),None))
                except Exception as exc:
                    result.put((None,None,str(exc)))

            def poll():
                self.weather_poll=None
                try:
                    snapshot,text,error=result.get_nowait()
                except queue.Empty:
                    self.weather_poll=self.after(50,poll)
                    return
                self.weather_pending=False
                self.weather_import_button.configure(state='normal')
                self.weather_cancel_button.configure(state='disabled')
                if generation!=self.weather_generation:return
                def finish():
                    if (self.editor.get('1.0','end')!=original_text or
                            digest(self.get_scenario())!=original_scenario):
                        self.status.set('Weather import discarded because the draft or scenario changed. Import again.')
                        return
                    if error:
                        self.status.set('Weather import failed. Draft and scenario unchanged.')
                        raise ValueError(error)
                    self.editor.delete('1.0','end');self.editor.insert('1.0',text)
                    self.weather_status(snapshot)
                self.guarded(finish)

            # Tk wrapper cycles must be collected on the GUI thread, not the worker.
            gc.collect()
            threading.Thread(target=work,daemon=True,name='redpoint-weather-import').start()
            self.weather_poll=self.after(50,poll)
        self.guarded(action)

    def remove_weather(self):
        self.weather_generation+=1
        def action():
            document=json.loads(self.editor.get('1.0','end'))
            document.pop('historical_weather',None)
            self.editor.delete('1.0','end');self.editor.insert('1.0',json.dumps(document,indent=2))
            self.status.set('Historical weather removed from draft. Apply to restore manual atmosphere and scenario wind.')
        self.guarded(action)

    def review_weather(self):
        """Inspect the retained day; stage one sample, never start a network request."""
        def action():
            from .historical_weather import conditions, select_hour, LIMITATIONS
            document=json.loads(self.editor.get('1.0','end'))
            snapshot=document.get('historical_weather')
            if snapshot is None:
                raise ValueError('Import historical weather before reviewing archived hours.')
            conditions(snapshot)
            original=digest(document)
            if self.weather_review is not None and self.weather_review.winfo_exists():
                self.weather_review.destroy()
            dialog=tk.Toplevel(self);self.weather_review=dialog
            dialog.title('Archived ERA5 day: choose one frozen hour')
            dialog.transient(self.winfo_toplevel())
            body=ttk.Frame(dialog,padding=12);body.pack(fill='both',expand=True)
            request=snapshot['request'];raw=snapshot['response'];hourly=raw['hourly']
            ttk.Label(body,text=f"{request['start_date']} UTC | requested {request['latitude']}, {request['longitude']} | "
                f"grid {raw['latitude']}, {raw['longitude']} at {raw['elevation']} m",wraplength=900).pack(anchor='w')
            ttk.Label(body,text=LIMITATIONS,wraplength=900).pack(anchor='w',pady=8)
            columns=('utc','temperature','pressure','speed','direction','north','east')
            table=ttk.Treeview(body,columns=columns,show='headings',height=12,selectmode='browse')
            self.weather_hours=table
            for key,label in zip(columns,('UTC hour','2 m temp C','MSL hPa','10 m m/s','FROM deg','North m/s','East m/s')):
                table.heading(key,text=label);table.column(key,width=110,anchor='e')
            scroll=ttk.Scrollbar(body,orient='vertical',command=table.yview)
            table.configure(yscrollcommand=scroll.set)
            scroll.pack(side='right',fill='y');table.pack(fill='both',expand=True)
            for hour in range(24):
                speed=hourly['wind_speed_10m'][hour];angle=math.radians(hourly['wind_direction_10m'][hour])
                wind=(-speed*math.cos(angle),-speed*math.sin(angle))
                table.insert('', 'end',iid=str(hour),values=(f'{hour:02}:00',
                    f"{hourly['temperature_2m'][hour]:.2f}", f"{hourly['pressure_msl'][hour]:.1f}",
                    f"{hourly['wind_speed_10m'][hour]:.2f}", f"{hourly['wind_direction_10m'][hour]:.1f}",
                    f'{wind[0]:.2f}', f'{wind[1]:.2f}'))
            selected=str(snapshot['selected_hour_utc']);table.selection_set(selected);table.see(selected)
            def stage():
                def update():
                    if digest(json.loads(self.editor.get('1.0','end')))!=original:
                        raise ValueError('Environment draft changed; close and reopen archived hours.')
                    selection=table.selection()
                    if not selection:raise ValueError('Select an archived UTC hour.')
                    candidate=select_hour(snapshot,int(selection[0]))
                    updated=deepcopy(document);updated['historical_weather']=candidate
                    validate_environment(updated)
                    self.editor.delete('1.0','end');self.editor.insert('1.0',json.dumps(updated,indent=2))
                    self.weather_status(candidate)
                    dialog.destroy()
                self.guarded(update)
            buttons=ttk.Frame(body);buttons.pack(fill='x',pady=(8,0))
            self.weather_stage_button=ttk.Button(buttons,text='Use selected hour in draft',command=stage)
            self.weather_stage_button.pack(side='left')
            ttk.Button(buttons,text='Cancel',command=dialog.destroy).pack(side='left',padx=8)
        self.guarded(action)
