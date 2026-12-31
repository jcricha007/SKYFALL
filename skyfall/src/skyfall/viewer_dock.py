"""Optional Windows child-window hosting for the process owned by a viewer session.

SetParent requires explicit child styles and compatible DPI awareness:
https://learn.microsoft.com/windows/win32/api/winuser/nf-winuser-setparent
No window is found by name and no foreign process is terminated here.
"""
import ctypes
from ctypes import wintypes as w
import queue
import sys
import threading
import time
from .branding import BACKGROUND
import tkinter as tk
from tkinter import ttk
import json
from pathlib import Path


def prepare_process():
    """Called only by the standalone entry point, before its first Tk window."""
    if sys.platform!='win32':return
    api=ctypes.WinDLL('shcore')
    api.SetProcessDpiAwareness.argtypes=[ctypes.c_int];api.SetProcessDpiAwareness.restype=ctypes.c_long
    api.SetProcessDpiAwareness(2) # Same per-monitor mode used by Unreal 5.7.
    # An existing host/manifest can already own this choice. Never reset it.


def poll_window_receipt(api, request, now):
    """Let Tk poll again briefly while Unreal holds the receipt for writing."""
    try:
        handle = api.reported_window(request["receipt"], request["process"])
    except PermissionError as exc:
        # pathlib may expose only EACCES for a sharing violation on Windows.
        if getattr(exc, "winerror", None) not in (None, 32, 33):
            raise
        if now >= request.setdefault("receipt_retry_until", min(now + 1., request["deadline"])):
            raise
        return None
    request.pop("receipt_retry_until", None)
    return handle


class Windows:
    def __init__(self):
        if sys.platform!='win32':raise OSError('Embedded Unreal is available on Windows only')
        self.api=ctypes.WinDLL('user32',use_last_error=True)
        declarations={
            'GetWindowThreadProcessId':([w.HWND,ctypes.POINTER(w.DWORD)],w.DWORD),
            'IsWindow':([w.HWND],w.BOOL),'IsWindowVisible':([w.HWND],w.BOOL),
            'GetParent':([w.HWND],w.HWND),'SetParent':([w.HWND,w.HWND],w.HWND),
            'GetWindowLongPtrW':([w.HWND,ctypes.c_int],ctypes.c_ssize_t),
            'SetWindowLongPtrW':([w.HWND,ctypes.c_int,ctypes.c_ssize_t],ctypes.c_ssize_t),
            'GetWindowDpiAwarenessContext':([w.HWND],ctypes.c_void_p),
            'AreDpiAwarenessContextsEqual':([ctypes.c_void_p,ctypes.c_void_p],w.BOOL),
            'GetClientRect':([w.HWND,ctypes.POINTER(w.RECT)],w.BOOL),
            'SetWindowPos':([w.HWND,w.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,w.UINT],w.BOOL),
        }
        for name,(args,result) in declarations.items():
            function=getattr(self.api,name);function.argtypes=args;function.restype=result

    def pid(self,handle):
        pid=w.DWORD()
        if not self.api.GetWindowThreadProcessId(handle,ctypes.byref(pid)):return None
        return pid.value

    def reported_window(self,path,process):
        try:
            with Path(path).open('rb') as stream:raw=stream.read(4097)
        except FileNotFoundError:return None
        if len(raw)>4096:raise ValueError('Viewer window receipt exceeds 4 KiB')
        try:document=json.loads(raw)
        except json.JSONDecodeError:return None # The owned writer may still be flushing.
        if (not isinstance(document,dict) or set(document)!={'schema_version','kind','pid','handle'} or
                type(document['schema_version']) is not int or document['schema_version']!=1 or
                document['kind']!='redpoint-viewer-window' or type(document['pid']) is not int or
                document['pid']!=process.pid or not isinstance(document['handle'],str) or
                not document['handle'].isascii() or not document['handle'].isdigit() or len(document['handle'])>20):
            raise ValueError('Viewer window receipt identity mismatch')
        handle=int(document['handle'])
        if not 0<handle<2**(ctypes.sizeof(ctypes.c_void_p)*8) or not self.owns(handle,process):
            raise ValueError('Viewer window is not owned by the launched process')
        return handle

    def owns(self,handle,process):
        return process.poll() is None and self.api.IsWindow(handle) and self.pid(handle)==process.pid

    def _change(self,name,*args):
        ctypes.set_last_error(0);result=getattr(self.api,name)(*args);error=ctypes.get_last_error()
        if not result and error:raise ctypes.WinError(error)
        return result

    def attach(self,handle,parent,process):
        if not self.owns(handle,process):raise RuntimeError('Viewer window ownership changed')
        contexts=[self.api.GetWindowDpiAwarenessContext(value) for value in (handle,parent)]
        if not all(contexts) or not self.api.AreDpiAwarenessContextsEqual(*contexts):
            raise RuntimeError('Viewer and workbench DPI modes differ; use the external viewer or restart standalone SKYFALL')
        previous=dict(parent=self.api.GetParent(handle),style=self.api.GetWindowLongPtrW(handle,-16),extended=self.api.GetWindowLongPtrW(handle,-20))
        try:
            style=(previous['style']&~(0x80000000|0x00cf0000))|0x40000000|0x10000000
            self._change('SetWindowLongPtrW',handle,-16,style)
            self._change('SetWindowLongPtrW',handle,-20,previous['extended']&~0x00040000)
            self._change('SetParent',handle,parent)
            if self.api.GetParent(handle)!=parent:raise RuntimeError('Viewer parent could not be verified')
        except BaseException:
            self.restore(handle,process,previous);raise
        return previous

    def resize(self,handle,parent,process):
        if not self.owns(handle,process):return False
        rect=w.RECT()
        if not self.api.GetClientRect(parent,ctypes.byref(rect)):raise ctypes.WinError(ctypes.get_last_error())
        from .profile_capture import viewport
        width, height = viewport() or (max(1,rect.right),max(1,rect.bottom))
        if not self.api.SetWindowPos(handle,None,0,0,width,height,0x0034):
            raise ctypes.WinError(ctypes.get_last_error()) # NOZORDER | NOACTIVATE | FRAMECHANGED
        return True

    def restore(self,handle,process,previous):
        if not self.owns(handle,process):return
        self._change('SetParent',handle,previous['parent'])
        self._change('SetWindowLongPtrW',handle,-16,previous['style'])
        self._change('SetWindowLongPtrW',handle,-20,previous['extended'])


class ViewerDock(ttk.Frame):
    """Tk owns embedding; worker threads exchange bounded requests only."""
    def __init__(self,parent,*,api=None,persistent=False):
        super().__init__(parent);self.api=api;self.requests=queue.Queue(maxsize=1)
        self.persistent = persistent
        self.pending=None;self.current=None;self.closed=threading.Event();self.timer=None
        self.status=tk.StringVar(self,value='Embedded reference viewer')
        toolbar=ttk.Frame(self);toolbar.pack(fill='x')
        ttk.Label(toolbar,textvariable=self.status).pack(side='left')
        if not persistent:
            ttk.Button(toolbar,text='Show instruments',command=self.grid_remove).pack(side='right')
        self.surface=tk.Frame(self,background=BACKGROUND);self.surface.pack(fill='both',expand=True)
        self.surface.bind('<Configure>',self.resize,add='+');self.bind('<Destroy>',self.destroyed,add='+')
        self.timer=self.after(30,self.poll)

    def attach(self,process,stop,receipt):
        """Worker call. Success means verified window parenting, not rendered poses."""
        if self.closed.is_set() or stop.is_set():raise InterruptedError('Viewer hosting cancelled')
        request=dict(process=process,stop=stop,receipt=receipt,done=threading.Event(),cancel=threading.Event(),deadline=time.monotonic()+(600 if self.persistent else 120))
        try:self.requests.put_nowait(request)
        except queue.Full:raise RuntimeError('Another viewer attachment is pending')
        while not request['done'].wait(.05):
            if self.closed.is_set() or stop.is_set() or time.monotonic()>request['deadline']:
                request['cancel'].set();raise InterruptedError('Viewer hosting cancelled') if stop.is_set() or self.closed.is_set() else TimeoutError('Viewer window did not become available')
        if 'error' in request:raise RuntimeError(request['error'])
        return dict(mode='embedded-windows',window=request['handle'],pid=process.pid,verification='parent and process ownership; rendering not assessed')

    def poll(self):
        self.timer=None
        try:
            if self.current is not None and self.current['process'].poll() is not None:
                self.current=None;self.status.set('Viewer session ended')
                if not self.persistent:self.grid_remove()
            if self.pending is None:
                try:self.pending=self.requests.get_nowait()
                except queue.Empty:pass
            request=self.pending
            if request is not None:
                try:
                    if request['cancel'].is_set() or request['stop'].is_set():raise InterruptedError('Viewer hosting cancelled')
                    if request['process'].poll() is not None:raise RuntimeError('Viewer exited before embedding')
                    if time.monotonic()>request['deadline']:raise TimeoutError('Viewer window did not become available')
                    if self.current is not None:raise RuntimeError('An owned viewer is already embedded')
                    if self.api is None:self.api=Windows()
                    handle=poll_window_receipt(self.api, request, time.monotonic())
                    if handle is not None:
                        if not self.persistent:self.grid(row=0,column=0,sticky='nsew',padx=(0,14))
                        self.tkraise();self.update_idletasks()
                        previous=self.api.attach(handle,self.surface.winfo_id(),request['process'])
                        self.current={**request,'handle':handle,'previous':previous}
                        if not self.api.resize(handle,self.surface.winfo_id(),request['process']):
                            raise RuntimeError('Viewer exited while embedding')
                        if request['cancel'].is_set() or request['stop'].is_set() or time.monotonic()>request['deadline']:
                            raise InterruptedError('Viewer hosting cancelled during attachment')
                        request['handle']=handle;request['done'].set();self.pending=None
                        self.status.set('Embedded viewer - C / 1-4: cameras; H: HUD')
                except Exception as exc:
                    if self.current is not None and self.current['process'] is request['process']:
                        try:self.api.restore(self.current['handle'],request['process'],self.current['previous'])
                        except (OSError,RuntimeError):pass
                        self.current=None
                    request['error']=str(exc);request['done'].set();self.pending=None;request['stop'].set()
                    self.status.set('Embedding failed: '+str(exc))
        finally:
            if not self.closed.is_set():self.timer=self.after(30,self.poll)

    def resize(self,event=None):
        current=self.current
        if current is not None:
            try:self.api.resize(current['handle'],self.surface.winfo_id(),current['process'])
            except (OSError,RuntimeError) as exc:current['stop'].set();self.status.set('Viewer resize failed: '+str(exc))

    def destroyed(self,event):
        if event.widget is not self:return
        self.closed.set()
        if self.timer is not None:self.after_cancel(self.timer);self.timer=None
        for request in (self.pending,self.current):
            if request is not None:request['stop'].set();request['cancel'].set()
        if self.current is not None:
            try:self.api.restore(self.current['handle'],self.current['process'],self.current['previous'])
            except (OSError,RuntimeError):pass # Session owner still stops its exact child.


def prepare_command(command,output):
    command=list(command)
    if len(command)<2:raise ValueError('Configure the native viewer before embedding')
    from .viewer_metrics import viewer_manifest
    capability=viewer_manifest(command)
    if not capability.is_file() or json.loads(capability.read_text()).get('window_receipt_version')!=1:
        raise ValueError('Rebuild the SKYFALL viewer for explicit owned-window hosting')
    if any(arg.lower().startswith('-redpointwindowreceipt=') for arg in command):
        raise ValueError('Remove the manually supplied viewer window receipt argument')
    path=Path(output).resolve()/'viewer-window.json'
    if path.exists() or path.is_symlink():raise FileExistsError('Viewer window receipt already exists')
    return command+['-RedpointWindowReceipt='+str(path)],path
