"""Retain Tk initialization failures without retrying application startup."""
import argparse
import gc
import hashlib
import json
from pathlib import Path
import sys
import threading
import tkinter as tk


def runtime_files():
    root=Path(sys.base_prefix)/'tcl'
    records=[]
    libraries = [(f"tcl{tk.TclVersion}", ("init.tcl", "auto.tcl")),
                 (f"tk{tk.TkVersion}", ("tk.tcl", "ttk/*.tcl"))]
    for library, patterns in libraries:
        for pattern in patterns:
            paths = sorted((root / library).glob(pattern)) if "*" in pattern else [root / library / pattern]
            for path in paths:
                row={'path':str(path)}
                try:
                    raw=path.read_bytes();row.update(bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest())
                except OSError as exc:row['error']=str(exc)
                records.append(row)
    return records


def check(output,attempts=20):
    if threading.current_thread() is not threading.main_thread():raise RuntimeError('Run Tk checks on the main thread')
    if type(attempts) is not int or not 1<=attempts<=100:raise ValueError('Choose 1-100 initialization attempts')
    # Reserve the result before opening a window; never overwrite prior evidence.
    with Path(output).open('x',encoding='utf-8') as stream:
        report=dict(schema_version=1,kind='redpoint-tk-runtime-check',python=sys.executable,
            base_prefix=sys.base_prefix,tcl=tk.TclVersion,tk=tk.TkVersion,attempts=[],
            files_before=runtime_files(),status='running',
            scope='Plain Tk initialization only, without REDPOINT widgets; no application startup retries or runtime repair')
        def checkpoint():
            stream.seek(0);json.dump(report,stream,indent=2,allow_nan=False);stream.truncate();stream.flush()
        checkpoint()
        try:
            for index in range(attempts):
                root=None;entry={'index':index,'status':'passed'}
                try:
                    root=tk.Tk();root.withdraw();root.update_idletasks()
                    entry['runtime_patchlevel']=root.tk.call('info','patchlevel')
                    entry['tcl_library']=root.tk.call('info','library')
                except tk.TclError as exc:
                    entry.update(status='failed',error=str(exc),files_at_failure=runtime_files())
                finally:
                    if root is not None:
                        try:root.destroy()
                        except tk.TclError as exc:entry.update(status='failed',cleanup_error=str(exc))
                    root=None;gc.collect()
                report['attempts'].append(entry);checkpoint()
            report['files_after']=runtime_files()
            report['status']='failed' if any(x['status']=='failed' for x in report['attempts']) else 'passed'
        except BaseException as exc:
            report.update(status='interrupted',error=str(exc));raise
        finally:checkpoint()
    return report


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--attempts',type=int,default=20)
    args = parser.parse_args(argv)
    try:
        report = check(args.output, args.attempts)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"Tk check could not complete: {exc}\n")
    print(json.dumps({'status':report['status'],'attempts':len(report['attempts']),
        'failures':sum(x['status']=='failed' for x in report['attempts']),'output':str(args.output)}))
    return 0 if report['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
