"""Live reference controls in the native workbench, with focus-loss release."""
from .branding import INSET
import tkinter as tk
import importlib.util
from tkinter import ttk,messagebox
from .live_session import Inputs,run


class LivePanel(ttk.LabelFrame):
    def __init__(self,parent,workbench):
        super().__init__(parent,text='Live reference controls',padding=8)
        self.workbench=workbench; self.inputs=Inputs(); self.keys=set(); self.owned=False
        self.throttle=tk.DoubleVar(self,value=.6); self.paused=False
        self.trim=tk.DoubleVar(self,value=0); self.flaps=tk.DoubleVar(self,value=0)
        self.authority=tk.StringVar(self,value='Scheduled controls')
        ttk.Button(self,text='Start live flight',command=self.start).pack(fill='x')
        ttk.Button(self,text='Pause / resume',command=self.pause).pack(fill='x',pady=3)
        self.time_scale=tk.StringVar(self,value='1')
        speed=ttk.Combobox(self,textvariable=self.time_scale,values=['0.25','0.5','1','2','4'],state='readonly',width=8)
        ttk.Label(self,text='Simulation speed (live reference only)').pack(anchor='w');speed.pack(fill='x')
        speed.bind('<<ComboboxSelected>>',lambda _:self.inputs.speed(float(self.time_scale.get())))
        self.pad=tk.Canvas(self,height=65,width=250,takefocus=True,background=INSET,highlightthickness=1)
        self.pad.pack(fill='x'); self.pad.create_text(125,32,text='Click to control\nArrows: pitch/roll · Q/E: yaw · Esc: release',fill='white',width=235)
        self.pad.bind('<Button-1>',lambda e:self.pad.focus_set())
        self.pad.bind('<KeyPress>',self.key); self.pad.bind('<KeyRelease>',self.key)
        self.pad.bind('<FocusOut>',lambda e:self.release())
        ttk.Label(self,text='Throttle').pack(anchor='w')
        ttk.Scale(self,from_=0,to=1,variable=self.throttle,command=lambda _:self.publish()).pack(fill='x')
        for label,value,low in [('Pitch trim',self.trim,-1),('Flaps',self.flaps,0)]:
            ttk.Label(self,text=label).pack(anchor='w')
            ttk.Scale(self,from_=low,to=1,variable=value,command=lambda _:self.publish()).pack(fill='x')
        ttk.Label(self,textvariable=self.authority).pack(fill='x')
        from .joystick_ui import JoystickPanel
        self.joystick=JoystickPanel(self);self.joystick.pack(fill='x',pady=4)
        self.visual=None
        if importlib.util.find_spec('skyfall.reference_viewer_ui') is not None:
            from .reference_viewer_ui import VisualOptions
            self.visual=VisualOptions(self,workbench); self.visual.pack(fill='x',pady=5)
        ttk.Label(self,text='Still-air reference plant · TAS\nNo native aircraft qualification',wraplength=250).pack(fill='x')

    def key(self,event):
        key = event.keysym.lower()
        if key == 'escape':
            self.release()
            return 'break'
        if key not in {'up', 'down', 'left', 'right', 'q', 'e'}:
            return
        self.joystick.release()
        if str(event.type) == '2':
            self.keys.add(key)
        else:
            self.keys.discard(key)
        self.publish(); return 'break'

    def publish(self):
        if not self.owned or not self.workbench.task_active: return
        k=self.keys
        self.inputs.set(dict(pitch=.5*(('up' in k)-('down' in k)),roll=.65*(('right' in k)-('left' in k)),
            yaw=.35*(('e' in k)-('q' in k)),throttle=0 if self.glider else self.throttle.get(),
            trim=self.trim.get(),flaps=self.flaps.get()))
        self.authority.set('Paused - manual inputs queued' if self.paused else 'Manual controls')

    def release(self):
        if hasattr(self,'joystick'):self.joystick.release()
        self.keys.clear(); self.inputs.release()
        self.authority.set('Paused' if self.paused else 'Scheduled controls')

    def finish(self):
        self.owned=False;self.paused=False;self.inputs.pause(False);self.release()

    def flight_status(self):
        if not self.owned:return 'REFERENCE PLAYBACK'
        return 'REFERENCE PAUSED' if self.paused else 'REFERENCE LIVE'

    def pause(self):
        if self.owned and self.workbench.task_active:
            self.paused=not self.paused; self.inputs.pause(self.paused)
            manual,_=self.inputs.snapshot()
            self.authority.set('Paused' if self.paused else 'Manual controls' if manual else 'Scheduled controls')
            self.workbench.status.set(self.flight_status())

    def start(self):
        w=self.workbench
        if w.task_active: return
        try:
            request=w.reference_setup.get(live=True)
            runner=run if self.visual is None or not self.visual.enabled.get() else self.visual.prepare(request,w.scenario())
        except (ValueError,OSError) as exc: messagebox.showerror('Live aircraft',str(exc),parent=self); return
        from .desktop import run_path
        output=run_path(); output=output.with_name('live-reference-'+output.name)
        self.inputs=Inputs(); self.paused=False; self.glider=request['aircraft']=='ask21'
        self.inputs.speed(float(self.time_scale.get()))
        self.throttle.set(request['controls']['throttle'])
        self.trim.set(request['controls']['trim']); self.flaps.set(request['controls']['flaps']); self.release()
        w.task(lambda:runner(request,output,inputs=self.inputs,callback=w.receive,stop_event=w.stop,
            emit=lambda text:w.events.put(('log',text))),pose_source='cayley-reference')
        self.owned=True
        w.flight_source.set('Cayley · LIVE reference · TAS · actuator positions unavailable')
        w.director_text.set('Live reference flight. Click the control pad for keyboard input.')
        w.show_page('flight')
