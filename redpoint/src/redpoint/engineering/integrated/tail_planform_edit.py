"""Wing planform definitions, sizing drivers and edge constraints for a fin."""
from copy import deepcopy
import math


PLANFORM_KINDS = {'Straight':'straight', 'Delta':'delta', 'Double delta':'double_delta'}
SIZING_MODES = {'Hold panel area':'hold_area', 'Hold root chord':'root_chord',
                'Area and aspect ratio':'area', 'Root chord, tip chord and span':'dimensions'}
SWEEP_REFERENCES = {'Leading edge':0.,'Quarter chord':.25,'Trailing edge':1.}


def _positive(value, name):
    try:
        result=float(value)
    except (ValueError,TypeError) as exc:
        raise ValueError(f'geometry.vertical_tail.{name} must be numeric.') from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f'geometry.vertical_tail.{name} must be finite and positive.')
    return result


def resolved_tail(settings):
    """Return coherent analysis and direct dimensions without changing inputs."""
    tail=deepcopy(dict(settings))
    for flag in ('horizontal_te','align_aft_to_tail'):
        if not isinstance(tail.get(flag,False),bool):
            raise ValueError(f'geometry.vertical_tail.{flag} must be true or false.')
    mode=tail.get('sizing_mode','area')
    if mode=='area':
        area=_positive(tail['each_area_m2'],'each_area_m2')
        aspect=_positive(tail['aspect_ratio'],'aspect_ratio')
        taper=_positive(tail['taper_ratio'],'taper_ratio')
        span=math.sqrt(area*aspect)
        root=2*area/(span*(1+taper))
        tip=(_positive(tail.get('tip_chord_m'),'tip_chord_m')
             if tail.get('kind')=='double_delta' else root*taper)
    elif mode in {'dimensions','root_chord','hold_area'}:
        root=_positive(tail.get('root_chord_m'),'root_chord_m')
        tip=_positive(tail.get('tip_chord_m'),'tip_chord_m')
        span=_positive(tail.get('span_m'),'span_m')
        area=(_positive(tail['each_area_m2'],'each_area_m2') if mode=='hold_area'
              else span*(root+tip)/2)
        aspect=span*span/area
        taper=tip/root
    else:
        raise ValueError('Choose Hold panel area or Hold root chord for tail sizing.')
    if not all(math.isfinite(v) and v>0 for v in (root,tip,span,area,aspect,taper)):
        raise ValueError('Derived tail dimensions must be finite and positive; reduce the entered dimensions.')
    try:
        sweep=float(tail['quarter_chord_sweep_deg'])
        cant=float(tail.get('cant_deg',0.))
    except (ValueError,TypeError) as exc:
        raise ValueError('Tail sweep and cant must be numeric.') from exc
    if not math.isfinite(sweep) or abs(sweep)>=89:
        raise ValueError('geometry.vertical_tail.quarter_chord_sweep_deg must be finite and between -89 and 89 degrees.')
    if not math.isfinite(cant) or not 0<=cant<90:
        raise ValueError('Tail cant must be finite, at least zero and below 90 degrees.')
    tail.update(sizing_mode=mode,root_chord_m=root,tip_chord_m=tip,span_m=span,
                each_area_m2=area,aspect_ratio=aspect,taper_ratio=taper)
    # Retain the old area/AR/taper and direct-dimension definitions when loading
    # projects. New planforms use precisely the wing solver, with one panel's
    # area rather than the sum of left and right wings.
    kind=tail.get('kind','delta')
    if kind not in PLANFORM_KINDS.values():
        raise ValueError('Tail planform must be straight, delta or double_delta.')
    panel=None
    if kind!='delta' or mode in {'hold_area','root_chord'} or tail.get('horizontal_te'):
        panel=_panel(tail)
        if tail.get('horizontal_te'):
            panel=_locked_panel(tail,panel)
        tail.update(root_chord_m=panel.root_chord_m,tip_chord_m=panel.tip_chord_m,
            span_m=panel.semi_span_m,each_area_m2=panel.panel_area_m2,
            aspect_ratio=panel.panel_aspect_ratio,taper_ratio=panel.taper_ratio,
            quarter_chord_sweep_deg=panel.quarter_chord_sweep_deg)
    tail['kind']=kind
    panel=_panel(tail) if panel is None else panel
    tail['mean_aerodynamic_chord_m']=panel.mean_aerodynamic_chord_m
    return tail


def _panel(tail, span=None):
    try:
        return _raw_panel(tail,span)
    except ValueError as exc:
        message=str(exc).replace('geometry.wing.', 'geometry.vertical_tail.').replace('planform.', 'geometry.vertical_tail.').replace('wing tip', 'tail tip')
        raise ValueError(message) from exc


def _raw_panel(tail, span=None):
    from ..wing_sizing import build_planform
    span=tail['span_m'] if span is None else span
    d=tail.get('double_delta',{})
    explicit=tail.get('kind')=='double_delta' and d.get('chord_mode')=='explicit'
    # The explicit definition has its own four chords; solve a safe scaffold
    # before replacing those stations with the wing's explicit-chord solver.
    panel=build_planform(2*tail['each_area_m2'],span,kind=tail.get('kind','delta'),
        sizing_mode='root_chord' if explicit or tail['sizing_mode'] in {'root_chord','dimensions'} else 'area',
        root_chord_m=(span*100+tail['tip_chord_m']+1 if explicit else tail['root_chord_m']),
        tip_chord_m=tail['tip_chord_m'],sweep_deg=tail['quarter_chord_sweep_deg'],sweep_reference='quarter_chord',
        inboard_sweep_deg=d.get('inboard_sweep_deg',55),outboard_sweep_deg=d.get('outboard_sweep_deg',25),
        break_fraction=d.get('break_fraction',.5))
    if explicit:
        from .geometry import _explicit_double_delta
        panel=_explicit_double_delta(panel,d)
    if min(panel.root_chord_m,panel.tip_chord_m)<=0:
        raise ValueError('Tail root and tip chords must be positive. Increase area/root chord, or reduce span/tip chord.')
    return panel


def _locked_panel(tail,panel):
    """Solve span while retaining the area/root driver, like wing Horizontal TE."""
    error='Perpendicular tail TE cannot be maintained with these chords and sweeps. Adjust sweep/chords or release the TE lock.'
    def residual(p):
        from .geometry import _planform_stations
        stations=_planform_stations(p)
        return stations[-1][2]-stations[0][2]
    def finish(p):
        from .geometry import _planform_stations
        edges=[s[2] for s in _planform_stations(p)]
        if max(edges)-min(edges)>1e-8:raise ValueError(error)
        return p
    if abs(residual(panel))<1e-10:return finish(panel)
    if tail.get('kind')=='straight':raise ValueError(error)
    # Search valid spans, retaining the closest bracket to the current span.
    rows=[]
    for i in range(-100,101):
        span=tail['span_m']*2**(i/12)
        try:
            trial=_panel(tail,span);value=residual(trial)
        except ValueError:continue
        if abs(value)<1e-10:return finish(trial)
        rows.append((span,value))
    brackets=[(a,b) for a,b in zip(rows,rows[1:]) if a[1]*b[1]<0]
    if not brackets:raise ValueError(error)
    (lo,fl),(hi,fh)=min(brackets,key=lambda pair:abs((pair[0][0]+pair[1][0])/2-tail['span_m']))
    for _ in range(55):
        mid=(lo+hi)/2;trial=_panel(tail,mid);fm=residual(trial)
        if abs(fm)<1e-11:return finish(trial)
        if fl*fm<=0:hi=mid
        else:lo,fl=mid,fm
    raise ValueError(error)


def tail_stations(settings):
    """The one station definition used by drawing, skin, controls and export."""
    from .geometry import _planform_stations
    tail=resolved_tail(settings)
    return _planform_stations(_panel(tail))


def change_tail_sizing(project, mode):
    if mode not in SIZING_MODES.values():
        raise ValueError('Choose area sizing or direct root/tip chords and span.')
    candidate=deepcopy(project)
    tail=resolved_tail(project['geometry']['vertical_tail'])
    tail['sizing_mode']=mode
    candidate['geometry']['vertical_tail']=tail
    return candidate


def sweep_angles(settings):
    tail=resolved_tail(settings)
    quarter=math.tan(math.radians(float(tail['quarter_chord_sweep_deg'])))
    delta=(tail['tip_chord_m']-tail['root_chord_m'])/tail['span_m']
    return {name:math.degrees(math.atan(quarter+(fraction-.25)*delta))
            for name,fraction in SWEEP_REFERENCES.items()}


def change_tail_sweep(project, reference, angle):
    angle=float(angle)
    if reference not in SWEEP_REFERENCES or not math.isfinite(angle) or abs(angle)>=89:
        raise ValueError('Tail sweep must be finite and between -89 and 89 degrees.')
    candidate=deepcopy(project)
    tail=resolved_tail(project['geometry']['vertical_tail'])
    if tail.get('horizontal_te'):
        if reference=='Trailing edge':
            if abs(angle)>1e-10:raise ValueError('Release Perpendicular TE before changing trailing-edge sweep.')
            return candidate
        quarter=(math.tan(math.radians(angle))*.75 if reference=='Leading edge'
                 else math.tan(math.radians(angle)))
        candidate['geometry']['vertical_tail']['quarter_chord_sweep_deg']=math.degrees(math.atan(quarter))
        return candidate
    delta=(tail['tip_chord_m']-tail['root_chord_m'])/tail['span_m']
    quarter=math.tan(math.radians(angle))-(SWEEP_REFERENCES[reference]-.25)*delta
    candidate['geometry']['vertical_tail']['quarter_chord_sweep_deg']=math.degrees(math.atan(quarter))
    return candidate
