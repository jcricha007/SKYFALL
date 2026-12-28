"""Bounded, C2 nose/body/tail master profile shared by preview and CAD.

Each axial segment is a degree-seven Bezier polynomial. Smooth uses fullness
adjustment; concave, convex and linear retain their named curvature at the
opening and blend C2 into the body shoulder. Tail end blends remain unchanged.
Cross-sections follow Base planform without overshooting the body dimensions.
"""
from dataclasses import asdict, dataclass
from functools import lru_cache
import math
from .fuselage_sections import base_planform
from .tail_outlet import tail_outlet_diameter_m


DEFAULT_ENVELOPE = {
    "nose_length_m": 0.6,
    "body_length_m": 0.9,
    "outlet_diameter_m": 0.06,
    "outlet_mode": "manual",
    "outlet_offset_m": 0.0,
    "nose_fullness": 0.5,
    "nose_profile": "smooth",
    "nose_shape_strength": 0.5,
    "tail_fullness": 0.5,
    "tail_profile": "smooth",
    "tail_shape_strength": 0.5,
    "station_count": 49,
}


def blend_controls(fullness):
    """Increasing, bounded controls; 0.5 is degree-elevated quintic easing."""
    bias = 2 * fullness - 1
    a, b = 2/7, 5/7
    if bias >= 0:
        a, b = a + bias*(1-a), b + bias*(1-b)
    else:
        a, b = a*(1+bias), b*(1+bias)
    return (0., 0., 0., a, b, 1., 1., 1.)


def bezier(controls, t):
    work = list(controls)
    for count in range(len(work)-1, 0, -1):
        for i in range(count):
            work[i] = (1-t)*work[i] + t*work[i+1]
    return work[0]


def _elevate(controls, degree=7):
    """Raise Bezier degree exactly, retaining a linear axial parameter."""
    controls = tuple(controls)
    while len(controls) <= degree:
        n = len(controls)
        controls = (controls[0], *(i/n*controls[i-1]+(1-i/n)*controls[i]
                                  for i in range(1,n)), controls[-1])
    return controls


def nose_blend_segments(profile, fullness, strength, a=.15, b=.85, *, blend_opening=False):
    """Named curvature from the inlet to a C2 shoulder; optional tail end blend."""
    if profile == "smooth":
        return ((0., 1., blend_controls(fullness)),)
    # Convex expands early; concave expands late. Strength zero is linear.
    bias = strength if profile == "convex" else -strength if profile == "concave" else 0.
    def g(t):
        return t+bias*t*(1-t)
    def derivative(t):
        return 1+bias*(1-2*t)
    second = -2*bias
    h = a
    start = (0.,0.,0.,g(a)-2*h*derivative(a)/5+h*h*second/20,
             g(a)-h*derivative(a)/5,g(a))
    middle = (g(a),g(a)+(b-a)*derivative(a)/2,g(b))
    h = 1-b
    end = (g(b),g(b)+h*derivative(b)/5,
           g(b)+2*h*derivative(b)/5+h*h*second/20,1.,1.,1.)
    if blend_opening:
        return ((0.,a,_elevate(start)), (a,b,_elevate(middle)), (b,1.,_elevate(end)))
    # An inlet is an open edge, not a join to a constant-radius section.
    # Forcing a flat tangent here reverses convex curvature near the lip.
    opening = (g(0.), g(0.)+b*derivative(0.)/2, g(b))
    return ((0.,b,_elevate(opening)), (b,1.,_elevate(end)))


@dataclass(frozen=True)
class FuselageEnvelope:
    length_m: float
    width_m: float
    height_m: float
    inlet_diameter_m: float
    outlet_diameter_m: float
    nose_length_m: float
    body_length_m: float
    nose_fullness: float
    tail_fullness: float
    base_planform: str = "circle"
    nose_profile: str = "smooth"
    nose_shape_strength: float = 0.5
    tail_profile: str = "smooth"
    tail_shape_strength: float = 0.5
    bay_start_m: float | None = None
    bay_length_m: float = 0.
    bay_width_m: float = 0.
    bay_height_m: float = 0.

    def __post_init__(self):
        base_planform({"base_planform":self.base_planform})
        for name in ("nose_profile", "tail_profile"):
            value = getattr(self,name)
            if not isinstance(value,str) or value not in {"smooth", "concave", "convex", "linear"}:
                raise ValueError(f"Smooth fuselage {name} must be smooth, concave, convex, or linear.")
        for name, value in asdict(self).items():
            if name in {"base_planform", "nose_profile", "tail_profile"} or (name == "bay_start_m" and value is None):
                continue
            if not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError(f"Smooth fuselage {name} must be finite and numeric.")
        for name in ("length_m", "width_m", "height_m", "inlet_diameter_m", "outlet_diameter_m"):
            if getattr(self, name) <= 0:
                raise ValueError(f"Smooth fuselage {name} must be positive.")
        if any(v < 1e-4 and not math.isclose(v,1e-4,rel_tol=1e-10)
               for v in (self.nose_length_m,self.tail_length_m)):
            raise ValueError("Smooth fuselage needs nose and tail lengths of at least 0.0001 m; nose + body must be shorter than fuselage length.")
        if self.body_length_m < 0 or 0 < self.body_length_m < 1e-4:
            raise ValueError("Smooth fuselage body length must be zero or at least 0.0001 m.")
        if max(self.inlet_diameter_m, self.outlet_diameter_m) > min(self.width_m, self.height_m):
            raise ValueError("Smooth fuselage maximum width and height must contain the inlet and outlet diameters.")
        if not all(0 <= v <= 1 for v in (self.nose_fullness, self.tail_fullness)):
            raise ValueError("Smooth fuselage nose/tail fullness must be from 0 through 1.")
        for name in ("nose_shape_strength", "tail_shape_strength"):
            if not 0 <= getattr(self,name) <= 1:
                raise ValueError(f"Smooth fuselage {name} must be from 0 through 1.")
        if self.bay_start_m is not None:
            if (self.bay_start_m < self.nose_length_m+self.body_length_m+1e-4-1e-12
                    or self.bay_length_m < 1e-4
                    or self.bay_start_m+self.bay_length_m > self.length_m-1e-4+1e-12):
                raise ValueError("Aft engine bay needs positive length and at least 0.0001 m of transition after the constant-width body and before the outlet.")
            if not (0 < self.bay_width_m <= self.width_m and 0 < self.bay_height_m <= self.height_m):
                raise ValueError("Aft engine bay width/height must be positive and no larger than maximum fuselage width/height.")
            if self.outlet_diameter_m > min(self.bay_width_m, self.bay_height_m):
                raise ValueError("Aft engine bay width/height must contain the tail outlet diameter.")

    @property
    def tail_length_m(self):
        return self.length_m-self.nose_length_m-self.body_length_m

    @property
    def joins_m(self):
        return tuple(sorted({self.nose_length_m, self.nose_length_m+self.body_length_m,
                             *(() if self.bay_start_m is None else (self.bay_start_m, self.bay_start_m+self.bay_length_m))}))

    @lru_cache(maxsize=128)
    def segments(self):
        middle = (self.width_m/2, self.height_m/2)
        inlet = (self.inlet_diameter_m/2,)*2
        segments = [(a*self.nose_length_m, b*self.nose_length_m,
                     tuple((self.nose_length_m*(a+(b-a)*i/7),
                            inlet[0]+t*(middle[0]-inlet[0]),
                            inlet[1]+t*(middle[1]-inlet[1])) for i,t in enumerate(controls)))
                    for a,b,controls in nose_blend_segments(self.nose_profile,self.nose_fullness,self.nose_shape_strength)]
        definitions = []
        end_body = self.nose_length_m+self.body_length_m
        if self.body_length_m:
            definitions.append((self.nose_length_m, end_body, middle, middle, .5))
        outlet = (self.outlet_diameter_m/2,)*2
        if self.bay_start_m is not None:
            bay = (self.bay_width_m/2, self.bay_height_m/2)
            end_bay = self.bay_start_m+self.bay_length_m
            definitions.extend(((end_body, self.bay_start_m, middle, bay, .5),
                                (self.bay_start_m, end_bay, bay, bay, .5),
                                (end_bay, self.length_m, bay, outlet, .5)))
            for a,b,start,stop,fullness in definitions:
                segments.append((a,b,tuple((a+(b-a)*i/7,
                    start[0]+t*(stop[0]-start[0]), start[1]+t*(stop[1]-start[1]))
                    for i,t in enumerate(blend_controls(fullness)))))
            return tuple(segments)
        tail = []
        if self.tail_profile == "smooth":
            # Retain the original smooth tail definition exactly for saved designs.
            definitions.append((end_body, self.length_m, middle, outlet, 1-self.tail_fullness))
        else:
            # Reflect the nose family: convex retains width; concave tapers earlier.
            x1 = end_body+.15*self.tail_length_m
            x2 = end_body+.85*self.tail_length_m
            # Derive blends from the represented knots, rather than ideal fractions.
            # Near a very short aft end, adding an offset loses a few low bits;
            # matching those exact intervals keeps the shared CAD skin C2.
            a = (self.length_m-x2)/self.tail_length_m
            b = (self.length_m-x1)/self.tail_length_m
            blends = reversed(nose_blend_segments(self.tail_profile,self.tail_fullness,self.tail_shape_strength,a,b,blend_opening=True))
            for (start,stop),(_,_,controls) in zip(((end_body,x1),(x1,x2),(x2,self.length_m)),blends):
                tail.append((start,stop,tuple((start+(stop-start)*i/7,
                             outlet[0]+t*(middle[0]-outlet[0]),outlet[1]+t*(middle[1]-outlet[1]))
                             for i,t in enumerate(reversed(controls)))))
        return tuple(segments) + tuple((a, b, tuple((a+(b-a)*i/7, r0[0]+t*(r1[0]-r0[0]), r0[1]+t*(r1[1]-r0[1]))
                    for i, t in enumerate(blend_controls(fullness))))
                    for a,b,r0,r1,fullness in definitions) + tuple(tail)

    def radii(self, x_m):
        if not 0 <= x_m <= self.length_m:
            raise ValueError("Smooth fuselage station lies outside its length.")
        for a,b,controls in self.segments():
            if x_m <= b:
                t = (x_m-a)/(b-a)
                return tuple(bezier([row[i] for row in controls], t) for i in (1,2))
        raise ValueError("Smooth fuselage station was not covered by a profile segment.")

    def spec(self):
        # Older readers must reject custom transitions rather than assuming smooth.
        version = 4 if self.bay_start_m is not None else 3 if self.tail_profile != "smooth" else 1 if self.nose_profile == "smooth" else 2
        data = asdict(self)
        if self.bay_start_m is None:
            data = {k:v for k,v in data.items() if not k.startswith("bay_")}
        return {"schema_version": version, **data}

    @classmethod
    def from_spec(cls, spec):
        if spec.get("schema_version") not in {1, 2, 3, 4}:
            raise ValueError("Unsupported smooth fuselage definition version.")
        return cls(**{key: spec[key] for key in cls.__dataclass_fields__ if key in spec})

    @property
    def section_exponent(self):
        return 2. if self.base_planform == "circle" else 2.7

    def section_point(self, x, angle):
        ry,rz = self.radii(x)
        c,s = math.cos(angle),math.sin(angle)
        power = 2/self.section_exponent
        return x,ry*math.copysign(abs(c)**power,c),rz*math.copysign(abs(s)**power,s)

    def station_definitions(self, count):
        if isinstance(count, bool) or int(count) != count or not 9 <= count <= 97:
            raise ValueError("Smooth fuselage station_count must be an integer from 9 through 97.")
        xs = [0., *(b for _,b,_ in self.segments())]
        for i in range(1,int(count)-1):
            x = self.length_m*i/(int(count)-1)
            if not any(math.isclose(x, other, rel_tol=0, abs_tol=1e-12*self.length_m) for other in xs):
                xs.append(x)
        xs.sort()
        return tuple({"x_fraction": x/self.length_m, "width_fraction": 2*self.radii(x)[0]/self.width_m,
                      "upper_fraction": self.radii(x)[1]/self.height_m,
                      "lower_fraction": self.radii(x)[1]/self.height_m, "shape_exponent": self.section_exponent}
                     for x in xs)

    def volume_m3(self):
        # Product of two degree-seven radii is degree 14; eight-point Gaussian
        # integration is exact to degree 15 and independent of CAD mass properties.
        from numpy.polynomial.legendre import leggauss
        nodes, weights = leggauss(8)
        p = self.section_exponent
        area_factor = math.pi if p == 2 else 4*math.gamma(1+1/p)**2/math.gamma(1+2/p)
        return sum(float(w)*(b-a)/2*area_factor*
                   bezier([row[1] for row in controls], (float(n)+1)/2)*
                   bezier([row[2] for row in controls], (float(n)+1)/2)
                   for a,b,controls in self.segments() for n,w in zip(nodes,weights))


def envelope_from_project(project):
    from .aft_engine_bay import bay_settings, check_engine_in_bay
    bay = bay_settings(project)
    geometry, aircraft = project["geometry"], project["aircraft"]
    fuselage = geometry["fuselage"]
    mode = fuselage.get("profile_mode", "stations")
    if mode == "stations":
        return None
    if mode != "nose_body_tail":
        raise ValueError("geometry.fuselage.profile_mode must be stations or nose_body_tail.")
    inlet_type = geometry["inlet"].get("type", "legacy")
    nose = geometry["nose"].get("mode", "front_inlet") if inlet_type == "legacy" else (
        "front_inlet" if inlet_type in {"pitot", "axisymmetric_spike"} else "rounded")
    if nose != "front_inlet":
        raise ValueError("Nose/body/tail fuselage requires a front inlet; select legacy front_inlet or pitot.")
    if geometry["propulsion"].get("installation_mode") == "expand_fuselage":
        raise ValueError("Nose/body/tail fuselage requires Fixed or External nacelles installation; size its maximum width/height explicitly.")
    settings = {**DEFAULT_ENVELOPE, **fuselage.get("envelope", {})}
    straight = geometry["inlet"].get("passage_mode", "throat") == "straight"
    from .propulsion import effective_duct_diameter_m
    inlet = effective_duct_diameter_m(project) if straight else geometry["propulsion"]["inlet_diameter_m"]
    def number(value, name):
        try:
            return float(value)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Smooth fuselage {name} must be numeric.") from exc
    outlet = tail_outlet_diameter_m(settings["outlet_mode"], settings["outlet_diameter_m"],
        settings["outlet_offset_m"], project["propulsion"]["diameter_mm"],
        geometry["propulsion"]["engine_exhaust_diameter_fraction"])
    if settings["outlet_mode"] == "match_engine":
        maximum = min(number(aircraft["body_width_m"], "width_m"), number(aircraft["body_height_m"], "height_m"))
        # An exact fit can exceed the boundary by one floating-point bit.
        if outlet > maximum and math.isclose(outlet, maximum, rel_tol=0., abs_tol=1e-12):
            outlet = maximum
        if outlet > maximum:
            raise ValueError("Tail outlet match: engine outlet plus geometry.fuselage.envelope.outlet_offset_m exceeds the maximum fuselage width or height. Reduce the offset or enlarge both body dimensions.")
    bay_args = {} if bay is None else dict(bay_start_m=bay["start_m"], bay_length_m=bay["length_m"],
                                         bay_width_m=bay["width_m"], bay_height_m=bay["height_m"])
    envelope = FuselageEnvelope(**bay_args,base_planform=base_planform(fuselage),nose_profile=settings["nose_profile"],
                           tail_profile=settings["tail_profile"],**{key:number(value,key) for key,value in {
        "length_m": aircraft["body_length_m"], "width_m":aircraft["body_width_m"],
        "height_m":aircraft["body_height_m"], "inlet_diameter_m":inlet,
        **{key:settings[key] for key in DEFAULT_ENVELOPE if key not in {"station_count","nose_profile","tail_profile","outlet_mode","outlet_offset_m"}},
        "outlet_diameter_m": outlet,
    }.items()})
    check_engine_in_bay(project, bay)
    return envelope
