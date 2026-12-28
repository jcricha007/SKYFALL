"""Explicit calibration and focus-scoped joystick control for live reference flights."""
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from .joystick import Axis,WinMM,Controller,AXES,CONTROLS,save_calibration,load_calibration,discover_devices


class JoystickPanel(ttk.LabelFrame):
    def __init__(self,parent):
        super().__init__(parent,text='Joystick',padding=4)
        self.live=parent;self.controller=None;self.bindings=None;self.device_id=0;self.timer=None
        self.status=tk.StringVar(self,value='Calibrate before enabling')
        row=ttk.Frame(self);row.pack(fill='x')
        ttk.Button(row,text='Calibrate',command=self.configure_device).pack(side='left')
        ttk.Button(row,text='Enable',command=self.arm).pack(side='left')
        ttk.Button(row,text='Release',command=self.release).pack(side='left')
        ttk.Button(row,text='Find devices',command=self.find_devices).pack(side='left')
        profiles=ttk.Frame(self);profiles.pack(fill='x')
        ttk.Button(profiles,text='Load calibration',command=self.load_profile).pack(side='left')
        ttk.Button(profiles,text='Save calibration',command=self.save_profile).pack(side='left')
        ttk.Label(self,textvariable=self.status,wraplength=240).pack(fill='x')
        self.bind('<Destroy>',self.destroyed,add='+')

    def find_devices(self):
        self.release()
        try:
            report=discover_devices()
            text='\n'.join(f"ID {item['capabilities']['device_id']}: {item['capabilities']['name']} / axes {', '.join(item['capabilities']['axes'])}" for item in report['devices'])
            self.status.set(text or f"No readable joystick in {report['driver_slots']} driver slots; check the device and Windows driver")
        except OSError as exc:self.status.set(str(exc))

    def load_profile(self):
        self.release()
        path=filedialog.askopenfilename(parent=self,title='Load joystick calibration',filetypes=[('Calibration','*.json')])
        if not path:return
        try:device_id,bindings=load_calibration(path)
        except (OSError,ValueError) as exc:messagebox.showerror('Calibration',str(exc),parent=self);return
        self.device_id=device_id;self.bindings=bindings
        self.status.set('Loaded; verify device ID and travel in Calibrate, then Enable')

    def save_profile(self):
        if self.bindings is None:self.status.set('Calibrate before saving');return
        path=filedialog.asksaveasfilename(parent=self,title='Save joystick calibration as a new file',defaultextension='.json',filetypes=[('Calibration','*.json')])
        if not path:return
        try:save_calibration(path,self.device_id,self.bindings)
        except (OSError,ValueError) as exc:messagebox.showerror('Calibration',str(exc),parent=self);return
        self.status.set('Calibration saved; input authority is unchanged')

    def destroyed(self,event):
        if event.widget is self:
            self.release()
            if self.timer is not None:self.after_cancel(self.timer);self.timer=None

    def release(self):
        if self.controller:self.controller.release()
        self.controller=None;self.status.set('Joystick released; enable to reconnect')

    def arm(self):
        if not self.live.owned or not self.live.workbench.task_active:
            self.status.set('Start a live reference flight first');return
        if self.bindings is None:self.status.set('Calibrate before enabling');return
        self.release();self.live.keys.clear()
        try:
            self.controller=Controller(WinMM(self.device_id),self.bindings,self.live.inputs,glider=self.live.glider)
            self.controller.arm();self.status.set('Enabled; leaving this application releases input')
            if self.timer is None:self.tick()
        except (OSError,ValueError) as exc:self.release();self.status.set(str(exc))

    def tick(self):
        self.timer=None
        if self.controller is None:return
        try:
            base=dict(trim=self.live.trim.get(),flaps=self.live.flaps.get(),throttle=self.live.throttle.get())
            if not self.live.owned or not self.live.workbench.task_active or not self.controller.poll(focused=self.focus_displayof() is not None,base=base):
                self.release();self.live.authority.set('Scheduled controls');return
            self.live.authority.set('Paused - joystick inputs queued' if self.live.paused else 'Joystick controls')
        except (OSError,ValueError,KeyError) as exc:
            self.release();self.status.set(str(exc));self.live.authority.set('Scheduled controls');return
        self.timer=self.after(20,self.tick)

    def configure_device(self):
        self.release()
        dialog=tk.Toplevel(self);dialog.title('Joystick calibration');dialog.transient(self.winfo_toplevel())
        device=tk.StringVar(dialog,value=str(self.device_id));ttk.Label(dialog,text='Windows joystick ID (0–15)').grid(row=0,column=0,columnspan=2)
        ttk.Spinbox(dialog,from_=0,to=15,textvariable=device,width=5).grid(row=0,column=2)
        ttk.Label(dialog,text='Read at each travel extreme and enter measured min/max. Center sticks and read again.\nVerify direction using invert. Unmapped axes use the scheduled controls.').grid(row=1,column=0,columnspan=7,pady=5)
        raw=tk.StringVar(dialog,value='Device values have not been read');ttk.Label(dialog,textvariable=raw).grid(row=2,column=0,columnspan=7)
        def read():
            try:raw.set(str(WinMM(int(device.get())).read()))
            except (ValueError,OSError) as exc:raw.set(str(exc))
        ttk.Button(dialog,text='Read current values',command=read).grid(row=3,column=0,columnspan=7)
        for col,label in enumerate(('Control','Axis','Min','Center','Max','Dead zone','Invert')):ttk.Label(dialog,text=label).grid(row=4,column=col)
        fields={}
        for row,control in enumerate(CONTROLS,5):
            existing=(self.bindings or {}).get(control)
            values=[tk.StringVar(dialog,value=value) for value in
                    ((existing.axis,str(existing.minimum),str(existing.center),str(existing.maximum),str(existing.deadzone)) if existing else ('none','','','','.05'))]
            invert=tk.BooleanVar(dialog,value=existing.invert if existing else False);fields[control]=(values,invert)
            ttk.Label(dialog,text=control).grid(row=row,column=0)
            ttk.Combobox(dialog,textvariable=values[0],values=('none',)+AXES,state='readonly',width=6).grid(row=row,column=1)
            for col,value in enumerate(values[1:],2):ttk.Entry(dialog,textvariable=value,width=10).grid(row=row,column=col)
            ttk.Checkbutton(dialog,variable=invert).grid(row=row,column=6)
        def apply():
            try:
                device_id=int(device.get());reader=WinMM(device_id);reader.read()
                bindings={key:Axis(values[0].get(),*(float(v.get()) for v in values[1:]),invert=invert.get())
                          for key,(values,invert) in fields.items() if values[0].get()!='none'}
                Controller(reader,bindings,self.live.inputs) # validate duplicates before publication
                self.bindings=bindings;self.device_id=device_id
            except (OSError,ValueError) as exc:messagebox.showerror('Calibration',str(exc),parent=dialog);return
            self.status.set('Calibration ready; Enable during flight');dialog.destroy()
        ttk.Button(dialog,text='Use calibration',command=apply).grid(row=9,column=0,columnspan=4,pady=8)
        ttk.Button(dialog,text='Cancel',command=dialog.destroy).grid(row=9,column=4,columnspan=3)
