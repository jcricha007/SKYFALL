"""Read-only 3D replay from verified captured wireframe and CG trajectory."""
from copy import deepcopy
import tkinter as tk
from tkinter import ttk

import numpy as np
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg,NavigationToolbar2Tk
from matplotlib.figure import Figure

from .conventions.frames import convert_frame
from .integrated.geometry_preview import configure_reference_view
from .six_dof import rotation_matrix


def ned_to_enu(points):
    points=np.asarray(points,dtype=float)
    return points[..., [1,0,2]]*np.array([1.,1.,-1.])


def captured_body_curves(details):
    geometry=details['request']['geometry'];cg=np.array(details['report']['source_mass']['mass_properties']['center_of_mass_m'])
    curves=[]
    for curve in geometry['curves']:
        points=convert_frame(curve['points'],geometry['frame'],'body_frd')-cg
        if curve.get('closed') and len(points)>1 and not np.array_equal(points[0],points[-1]):
            points=np.vstack([points,points[0]])
        curves.append(points)
    return curves


def pose_curves(details,index):
    samples=details['report']['samples']
    if type(index) is not int or not 0<=index<len(samples):raise ValueError('Replay sample index is out of range')
    sample=samples[index];rotation=rotation_matrix(sample['orientation_wxyz']);position=np.array(sample['cg_position_ned_m'])
    return [ned_to_enu(points@rotation.T+position) for points in captured_body_curves(details)]


class SixDOFReplay(tk.Toplevel):
    def __init__(self,parent,details):
        super().__init__(parent);self.details=deepcopy(details);self.title('PRISM — captured 6-DOF 3D replay');self.geometry('1200x820')
        self.message=tk.StringVar(self);report=self.details['report']
        ttk.Label(self,text=f"{report['configuration']['name']} | numerical status: {report['numerics']['status']} | captured wireframe, no live geometry",wraplength=1000).pack(anchor='w',padx=10,pady=6)
        if 'force_model' in report:
            ttk.Label(self,text='Declared force providers; captured assumptions are not aircraft-calibrated.').pack(anchor='w',padx=10)
        if 'tracking' in report:
            ttk.Label(self,text=f"Terminal attitude tracking: {report['tracking']['status']} | attitude-only; no position/altitude control").pack(anchor='w',padx=10)
        ttk.Label(self,text='Local East / North / Up display; positions are the aggregate CG. Scrubbing preserves camera and zoom. Ground/contact is not modeled.',wraplength=1000).pack(anchor='w',padx=10)
        self.figure=Figure(figsize=(10,6));self.axes=self.figure.add_subplot(111,projection='3d')
        configure_reference_view(self.axes)  # Preserve the application's clean, unboxed 3D viewport.
        self.canvas=FigureCanvasTkAgg(self.figure,master=self);self.canvas.get_tk_widget().pack(fill='both',expand=True)
        NavigationToolbar2Tk(self.canvas,self).update()
        self.path=ned_to_enu([s['cg_position_ned_m'] for s in report['samples']]);self.axes.plot(*self.path.T,color='#3577ad',alpha=.7)
        self.marker,=self.axes.plot([],[],[],'o',color='#ca3c3c')
        self.lines=[self.axes.plot(*points.T,color='#343a40',linewidth=.7)[0] for points in pose_curves(self.details,0)]
        radius=max((np.linalg.norm(p,axis=1).max() for p in captured_body_curves(self.details) if len(p)),default=1.)
        low=self.path.min(axis=0)-radius;high=self.path.max(axis=0)+radius;center=(low+high)/2;half=max(float((high-low).max()/2),.5)*1.05
        self.axes.set_xlim(center[0]-half,center[0]+half);self.axes.set_ylim(center[1]-half,center[1]+half);self.axes.set_zlim(center[2]-half,center[2]+half)
        self.axes.set_box_aspect((1,1,1));self.axes.view_init(elev=25,azim=-60)
        controls=ttk.Frame(self,padding=8);controls.pack(fill='x')
        self.index=tk.DoubleVar(self,value=0);self.slider=ttk.Scale(controls,from_=0,to=len(report['samples'])-1,variable=self.index,command=self._scrub)
        self.slider.pack(side='left',fill='x',expand=True);ttk.Label(controls,textvariable=self.message,width=48).pack(side='left',padx=8)
        self.show_sample(0)

    def _scrub(self,value):self.show_sample(int(round(float(value))))

    def show_sample(self,index):
        curves=pose_curves(self.details,index)
        for line,points in zip(self.lines,curves):line.set_data_3d(*points.T)
        self.marker.set_data_3d(*self.path[index:index+1].T)
        point=self.path[index]
        self.message.set(f"t = {self.details['report']['samples'][index]['time_s']:.3f} s | CG E/N/U: {point[0]:.2f}, {point[1]:.2f}, {point[2]:.2f} m")
        self.canvas.draw_idle()
