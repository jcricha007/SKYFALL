"""Interactive wireframe and surface renderer for shared aircraft geometry."""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
import math
import tkinter as tk
from tkinter import ttk
from typing import Any, Iterable, Literal

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

from .geometry import AircraftGeometry, Curve3D, Point3D
from .tail_controls import tail_local, tail_world, tail_preview_proxy
from .view_cube import ViewCube, VIEW_ANGLES


CATEGORY_STYLE: dict[str, tuple[str, str, float]] = {
    "fuselage": ("#1f77b4", "-", 0.9),
    "wing": ("#202020", "-", 1.15),
    "control_surface": ("#c46b18", "-", 1.4),
    "horizontal_tail": ("#555555", "-", 1.0),
    "vertical_tail": ("#555555", "-", 1.0),
    "engine": ("#d62728", "-", 1.0),
    "nacelle": ("#9467bd", "-", 1.0),
    "nacelle_inner": ("#b39ddb", "-", .7),
    "pylon": ("#6a51a3", "-", 1.0),
    "scoop": ("#9467bd", "-", 1.0),
    "diverter": ("#e377c2", "-", 1.2),
    "duct": ("#17becf", "-", 0.9),
    "inlet": ("#147d91", "-", 1.3),
    "aerospike": ("#ad4b2a", "-", 1.3),
    "keepout": ("#ff7f0e", "--", 0.8),
    "datum": ("#2ca02c", ":", 0.8),
}

SURFACE_STYLE: dict[str, tuple[str, float]] = {
    "fuselage": ("#6baed6", 0.78),
    "wing": ("#bdbdbd", 0.82),
    "control_surface": ("#db9351", 0.94),
    "horizontal_tail": ("#969696", 0.82),
    "vertical_tail": ("#969696", 0.82),
    "engine": ("#ef8a62", 0.76),
    "nacelle": ("#9e9ac8", .65),
    "nacelle_inner": ("#bcbddc", .25),
    "pylon": ("#756bb1", .85),
    "scoop": ("#9e9ac8", 0.78),
    "diverter": ("#e377c2", 0.85),
    "duct": ("#67c5d3", 0.58),
    "inlet": ("#42a6bd", 0.38),
    "aerospike": ("#d97150", 0.8),
    "keepout": ("#fdae6b", 0.20),
}

RENDER_MODES = ("Wireframe", "Surface", "Both")
RenderMode = Literal["wireframe", "surface", "both"]
REFERENCE_VIEWS = tuple(VIEW_ANGLES)
ReferenceView = Literal["iso", "top", "side", "front", "left", "right", "rear", "bottom"]


@dataclass(frozen=True)
class SurfacePatch:
    """One preview-only loft assembled from the model's closed section loops."""

    name: str
    category: str
    faces_m: tuple[tuple[Point3D, ...], ...]


def _surface_group(curve: Curve3D) -> str | None:
    """Return the loft group for a closed station or lifting-surface section."""

    if not curve.closed or len(curve.points_m) < 3:
        return None
    if ".section." in curve.name:
        prefix, suffix = curve.name.split(".section.", 1)
        if suffix.endswith(".left"):
            return f"{prefix}.left"
        if suffix.endswith(".right"):
            return f"{prefix}.right"
        return prefix
    if ".station." in curve.name:
        return curve.name.split(".station.", 1)[0]
    return None


def _sample_loop(points: tuple[Point3D, ...], count: int) -> tuple[Point3D, ...]:
    """Return index-spaced points so unequal closed loops can still be previewed."""

    if len(points) == count:
        return points
    return tuple(points[round(index * len(points) / count) % len(points)] for index in range(count))


def _clip_face(
    points: tuple[Point3D, ...], distance,
) -> tuple[Point3D, ...]:
    """Clip a preview polygon to one side of a linear cutout boundary."""

    output: list[Point3D] = []
    for start, end in zip(points, points[1:] + points[:1]):
        a, b = distance(start), distance(end)
        if a >= 0.0:
            output.append(start)
        if (a < 0.0 <= b) or (b < 0.0 <= a):
            fraction = a / (a - b)
            output.append(tuple(
                first + fraction * (second - first)
                for first, second in zip(start, end)
            ))  # type: ignore[arg-type]
    return tuple(output) if len(output) >= 3 else ()


def _wing_cutout_faces(
    faces: list[tuple[Point3D, ...]], model: AircraftGeometry, side: str,
) -> list[tuple[Point3D, ...]]:
    stations = sorted(
        (curve for curve in model.curves if curve.name.startswith("wing.cutout.section.")
         and curve.name.endswith(f".{side}")),
        key=lambda curve: int(curve.name.split(".section.")[1].split(".")[0]),
    )
    if len(stations) < 2:
        return faces
    sign = 1 if side == "right" else -1
    spans = [sign * section.points_m[0][1] for section in stations]
    hinges = [section.points_m[0][0] for section in stations]
    result: list[tuple[Point3D, ...]] = []
    for face in faces:
        lower = _clip_face(face, lambda p: spans[0] - sign * p[1])
        upper = _clip_face(face, lambda p: sign * p[1] - spans[-1])
        if lower:
            result.append(lower)
        if upper:
            result.append(upper)
        for index in range(len(stations)-1):
            start, end = spans[index:index + 2]
            slope = (hinges[index + 1] - hinges[index]) / (end - start)
            middle = _clip_face(face, lambda p: sign * p[1] - start)
            if middle:
                middle = _clip_face(middle, lambda p: end - sign * p[1])
            if middle:
                middle = _clip_face(middle, lambda p: hinges[index] + slope * (sign * p[1] - start) - p[0])
            if middle:
                result.append(middle)
    return result


def tail_visible_points(curve,model):
    prefix = next(name for name in model.metadata['tail_controls'] if curve.name.startswith(name+'.'))
    frame, proxy = tail_preview_proxy(model,prefix)
    local = replace(curve,points_m=tuple(tail_local(p,frame) for p in curve.points_m))
    return [tail_world(p,frame) for p in _wing_visible_points(local,proxy)]


def _clip_wire_at_nose(points, nose_x):
    """Clip line segments, retaining gaps between disconnected visible pieces."""
    visible=[]
    nan=(float('nan'),)*3
    for first,second in zip(points,points[1:]):
        if not all(math.isfinite(v) for v in (*first,*second)):
            if visible and math.isfinite(visible[-1][0]):visible.append(nan)
            continue
        a,b=first[0]-nose_x,second[0]-nose_x
        if a<0 and b<0:
            if visible and math.isfinite(visible[-1][0]):visible.append(nan)
            continue
        start,end=first,second
        if a<0 or b<0:
            crossing=tuple(x+(y-x)*a/(a-b) for x,y in zip(first,second))
            if a<0:start=crossing
            else:end=crossing
        if visible and visible[-1]==start:visible.append(end)
        else:
            if visible and math.isfinite(visible[-1][0]):visible.append(nan)
            visible.extend((start,end))
    return visible


def _wing_visible_points(curve: Curve3D, model: AircraftGeometry) -> list[Point3D]:
    points=_wing_control_visible_points(curve,model)
    nose=model.metadata.get('wing_fore_clip_x_m')
    return _clip_wire_at_nose(points,nose) if nose is not None else points


def _wing_control_visible_points(curve: Curve3D, model: AircraftGeometry) -> list[Point3D]:
    """Keep one wire artist per curve while omitting the control cutout."""

    cutouts: list[tuple[int, list[tuple[float, float]]]] = []
    for sign, side in ((1, "right"), (-1, "left")):
        stations = sorted(
            (c for c in model.curves if c.name.startswith("wing.cutout.section.")
             and c.name.endswith(f".{side}")),
            key=lambda c: int(c.name.split(".section.")[1].split(".")[0]),
        )
        if len(stations) >= 2:
            cutouts.append((sign, [(sign * c.points_m[0][1], c.points_m[0][0]) for c in stations]))

    original = list(curve.points_m)
    if curve.closed:
        original.append(original[0])
    if not cutouts:
        return original
    nan: Point3D = (float("nan"),) * 3
    visible: list[Point3D] = []
    for first, second in zip(original, original[1:]):
        parameters = [0.0, 1.0]
        dy, dx = second[1] - first[1], second[0] - first[0]
        for sign, stations in cutouts:
            for station, _hinge in stations:
                if abs(dy) > 1e-14:
                    t = (sign * station - first[1]) / dy
                    if 0.0 < t < 1.0:
                        parameters.append(t)
            for (y0, x0), (y1, x1) in zip(stations, stations[1:]):
                slope = (x1 - x0) / (y1 - y0)
                denom = dx - slope * sign * dy
                if abs(denom) > 1e-14:
                    t = (x0 + slope * (sign * first[1] - y0) - first[0]) / denom
                    if 0.0 < t < 1.0:
                        parameters.append(t)
        parameters = sorted(set(parameters))
        for start, end in zip(parameters, parameters[1:]):
            midpoint = (start + end) / 2.0
            x = first[0] + midpoint * dx
            y = first[1] + midpoint * dy
            inside = False
            for sign, stations in cutouts:
                span = sign * y
                if stations[0][0] <= span <= stations[-1][0]:
                    for (y0, x0), (y1, x1) in zip(stations, stations[1:]):
                        if y0 <= span <= y1:
                            hinge = x0 + (x1 - x0) * (span - y0) / (y1 - y0)
                            inside = x > hinge
                            break
                if inside:
                    break
            if not inside:
                def interpolate(t: float) -> Point3D:
                    return tuple(a + t * (b - a) for a, b in zip(first, second))  # type: ignore[return-value]
                segment_start, segment_end = interpolate(start), interpolate(end)
                if visible and visible[-1] == segment_start:
                    visible.append(segment_end)
                else:
                    if visible:
                        visible.append(nan)
                    visible.extend((segment_start, segment_end))
    return visible


@lru_cache(maxsize=64)
def _curved_fuselage_positions(envelope, stations):
    """Resolve the exact master skin to 0.01 mm between display vertices."""
    tolerance = 1e-5
    positions = sorted({*stations, *(a for a, _, _ in envelope.segments()),
                        *(b for _, b, _ in envelope.segments())})
    result = [positions[0]]
    def refine(a, b, ra, rb, depth=0):
        samples = [(t, envelope.radii(a + t * (b-a))) for t in (.25, .5, .75)]
        error = max(abs(r[i] - ((1-t)*ra[i]+t*rb[i]))
                    for t, r in samples for i in (0, 1))
        if error > tolerance and depth < 12:
            mid = (a+b)/2
            rm = samples[1][1]
            refine(a, mid, ra, rm, depth+1)
            refine(mid, b, rm, rb, depth+1)
        else:
            result.append(b)
    for a, b in zip(positions, positions[1:]):
        refine(a, b, envelope.radii(a), envelope.radii(b))
    return tuple(result)


def _curved_fuselage_sections(sections, model):
    spec = model.metadata.get("fuselage_envelope")
    if not spec or sections[0].category != "fuselage":
        return sections
    from .fuselage_envelope import FuselageEnvelope
    envelope = FuselageEnvelope.from_spec(spec)
    xs = _curved_fuselage_positions(envelope, tuple(c.points_m[0][0] for c in sections))
    count = len(sections[0].points_m)
    return [replace(sections[0], points_m=tuple(envelope.section_point(x, 2*math.pi*i/count)
                                              for i in range(count))) for x in xs]


def _curved_fuselage_guide(curve, model):
    spec = model.metadata.get("fuselage_envelope")
    if not spec or not curve.name.startswith("fuselage.guide."):
        return list(curve.points_m) + ([curve.points_m[0]] if curve.closed else [])
    from .fuselage_envelope import FuselageEnvelope
    envelope = FuselageEnvelope.from_spec(spec)
    xs = _curved_fuselage_positions(envelope, tuple(p[0] for p in curve.points_m))
    x0, y0, z0 = curve.points_m[0]
    ry0, rz0 = envelope.radii(x0)
    return [(x, y0*envelope.radii(x)[0]/ry0, z0*envelope.radii(x)[1]/rz0) for x in xs]


def build_surface_patches(model: AircraftGeometry) -> tuple[SurfacePatch, ...]:
    """Sample the master fuselage skin and loft other source sections."""

    groups: dict[str, list[Curve3D]] = {}
    for curve in model.curves:
        group = _surface_group(curve)
        if group is not None:
            groups.setdefault(group, []).append(curve)

    patches: list[SurfacePatch] = []
    for name, sections in groups.items():
        if len(sections) < 2:
            continue
        sections = _curved_fuselage_sections(sections, model)
        faces: list[tuple[Point3D, ...]] = []
        for first, second in zip(sections, sections[1:]):
            count = min(len(first.points_m), len(second.points_m))
            first_loop = _sample_loop(first.points_m, count)
            second_loop = _sample_loop(second.points_m, count)
            for index in range(count):
                following = (index + 1) % count
                faces.append(
                    (
                        first_loop[index],
                        first_loop[following],
                        second_loop[following],
                        second_loop[index],
                    )
                )
        if sections[0].category == "nacelle":
            interior = groups[name + "_inner"]
            for outer, inner in ((sections[0], interior[0]), (sections[-1], interior[-1])):
                for i in range(len(outer.points_m)):
                    j = (i+1) % len(outer.points_m)
                    faces.append((outer.points_m[i], outer.points_m[j], inner.points_m[j], inner.points_m[i]))
        elif sections[0].category not in {"nacelle_inner", "inlet", "duct"}:
            if not (sections[0].category == "fuselage" and model.metadata.get("nose_mode") == "front_inlet"):
                faces.append(tuple(reversed(sections[0].points_m)))
            faces.append(tuple(sections[-1].points_m))
        if name in {"wing.right", "wing.left"}:
            faces = _wing_cutout_faces(faces, model, name.rsplit(".", 1)[1])
        elif name in model.metadata.get('tail_controls', {}):
            frame, proxy = tail_preview_proxy(model,name)
            local = [tuple(tail_local(p,frame) for p in face) for face in faces]
            faces = [tuple(tail_world(p,frame) for p in face)
                     for face in _wing_cutout_faces(local,proxy,'right')]
        if name in {'wing.right','wing.left','wing.control_surface.right','wing.control_surface.left'}:
            nose=model.metadata.get('wing_fore_clip_x_m')
            if nose is not None:
                faces=[clipped for face in faces if (clipped:=_clip_face(face,lambda p:p[0]-nose))]
        patches.append(SurfacePatch(name, sections[0].category, tuple(faces)))
    return tuple(patches)


def _equal_limits(model: AircraftGeometry) -> tuple[tuple[float, float], ...]:
    minimum, maximum = model.bounds_m
    centers = [(minimum[index] + maximum[index]) / 2.0 for index in range(3)]
    half_range = max(maximum[index] - minimum[index] for index in range(3)) / 2.0
    half_range = max(half_range, 0.1) * 1.08
    return tuple((center - half_range, center + half_range) for center in centers)


def configure_reference_view(axes, view: ReferenceView = "iso") -> None:
    """Keep every camera orientation a clean 3D viewport, without graph axes."""
    if view not in REFERENCE_VIEWS:
        raise ValueError("Unknown reference view.")
    axes.grid(False)
    axes.set_xlabel("")
    axes.set_ylabel("")
    axes.set_zlabel("")
    for axis in (axes.xaxis, axes.yaxis, axes.zaxis):
        axis.set_visible(False)
        axis.pane.fill = False
        axis.pane.set_edgecolor((1., 1., 1., 0.))
    axes.set_proj_type("persp" if view == "iso" else "ortho")
    axes.set_axis_off()
    axes.axison = False


def draw_aircraft_geometry(
    axes,
    model: AircraftGeometry,
    *,
    visible_categories: Iterable[str] | None = None,
    render_mode: RenderMode = "wireframe",
    reference_view: ReferenceView = "iso",
) -> None:
    """Draw one geometry model as a wireframe, shaded surface, or both."""

    if render_mode not in {"wireframe", "surface", "both"}:
        raise ValueError("render_mode must be 'wireframe', 'surface', or 'both'.")
    visible = set(visible_categories) if visible_categories is not None else set(CATEGORY_STYLE)
    axes.clear()
    if render_mode in {"surface", "both"}:
        for patch in build_surface_patches(model):
            if patch.category not in visible:
                continue
            color, alpha = SURFACE_STYLE.get(patch.category, ("#aaaaaa", 0.72))
            collection = Poly3DCollection(
                patch.faces_m,
                facecolors=color,
                linewidth=0.0,
                alpha=alpha,
                shade=True,
            )
            axes.add_collection3d(collection)
            collection.set_clip_path(axes.get_figure().patch)

    if render_mode in {"wireframe", "both"}:
        line_categories = visible
    else:
        # Datum curves have no closed sections from which a surface can be made.
        line_categories = visible - set(SURFACE_STYLE)
    for curve in model.curves:
        if curve.category in line_categories and len(curve.points_m) >= 2:
            color, linestyle, linewidth = CATEGORY_STYLE.get(
                curve.category, ("#333333", "-", 0.9)
            )
            points = (
                _wing_visible_points(curve, model)
                if curve.category == "wing"
                else tail_visible_points(curve,model)
                if curve.category == 'vertical_tail' and any(curve.name.startswith(prefix+'.') for prefix in model.metadata.get('tail_controls', {}))
                else _curved_fuselage_guide(curve, model)
            )
            if curve.category=='control_surface' and curve.name.startswith('wing.') and 'wing_fore_clip_x_m' in model.metadata:
                points=_clip_wire_at_nose(points,model.metadata['wing_fore_clip_x_m'])
            lines = axes.plot(
                [point[0] for point in points],
                [point[1] for point in points],
                [point[2] for point in points],
                color=color,
                linestyle=linestyle,
                linewidth=linewidth,
            )
            # Axes3D uses a square plot box even in a wide preview. Clip the
            # aircraft at the canvas edge rather than that invisible inner box.
            for line in lines:
                line.set_clip_path(axes.get_figure().patch)
    limits = _equal_limits(model)
    axes.set_xlim(*limits[0])
    axes.set_ylim(*limits[1])
    axes.set_zlim(*limits[2])
    configure_reference_view(axes, reference_view)
    try:
        axes.set_box_aspect((1.0, 1.0, 1.0))
    except AttributeError:
        pass


def wing_break_description(model: AircraftGeometry) -> str:
    """Explain the break measured along the exposed leading-edge span."""
    metadata = model.metadata
    if metadata["wing_planform_kind"] != "double_delta":
        return ""
    station = metadata["wing_break_station_m"]
    root = metadata["wing_leading_edge_root_station_m"]
    text = (f"Break: {(station-root) * 1000:.1f} mm outboard of the fuselage attachment "
            f"({station * 1000:.1f} mm from centerline). ")
    if metadata["wing_break_hidden_by_fuselage"]:
        text += "The break is inside the fuselage; no exposed kink is visible."
    else:
        text += f"Visible inboard segment: {(station - root) * 1000:.1f} mm spanwise."
    if metadata["wing_break_equal_sweeps"]:
        text += " Both sweep angles are equal, so the leading edge is straight."
    return text


def scaled_limits(
    limits: Iterable[tuple[float, float]], factor: float
) -> tuple[tuple[float, float], ...]:
    """Scale 3D axis limits around their centers for scroll-wheel zoom."""

    if factor <= 0.0:
        raise ValueError("Zoom factor must be greater than zero.")
    scaled: list[tuple[float, float]] = []
    for lower, upper in limits:
        center = 0.5 * (lower + upper)
        half_span = max(0.5 * (upper - lower) * factor, 1e-5)
        scaled.append((center - half_span, center + half_span))
    return tuple(scaled)


class PreviewToolbar(NavigationToolbar2Tk):
    # Subplots adjusts chart margins; it has no aircraft-model meaning.
    toolitems = tuple(item for item in NavigationToolbar2Tk.toolitems if item[0] != "Subplots")

    def home(self, *args):
        self.preview.fit_model()


class GeometryPreview(ttk.Frame):
    """Embeddable geometry widget with layer controls, zoom, and standard views."""

    def __init__(self, master: tk.Misc, *, allow_popout: bool = True, navigation: str = "legacy") -> None:
        super().__init__(master)
        self.navigation = navigation
        self._zoom_start = None
        self._popout = None
        self._popout_preview = None
        self.bind("<Destroy>", self._close_popout, add="+")
        # Projected 3D labels move during navigation. Auto layout feeds those
        # positions back into the next draw and can collapse the viewing area.
        self.figure = Figure(figsize=(6.2, 5.6), dpi=100, layout="none")
        self.figure.subplots_adjust(left=0., right=1., bottom=0., top=1.)
        self.axes = self.figure.add_subplot(111, projection="3d")
        self.viewport = ttk.Frame(self)
        self.canvas = FigureCanvasTkAgg(self.figure, master=self.viewport)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.draft_error = tk.StringVar(self)
        self.error_banner = ttk.Label(self.viewport, textvariable=self.draft_error,
                                      foreground="#a34412", background="#fff0e6", justify="left")
        self.viewport.bind("<Configure>", lambda event:self.error_banner.configure(wraplength=max(100,event.width-12)))
        toolbar_frame = ttk.Frame(self)
        toolbar_frame.pack(fill="x")
        self.toolbar = PreviewToolbar(self.canvas, toolbar_frame, pack_toolbar=False)
        self.toolbar.preview = self
        self.toolbar.update()
        self.toolbar.pack(side="left", fill="x", expand=True)
        navigation = ttk.Frame(self)
        navigation.pack(fill="x", pady=(3, 0))
        ttk.Label(navigation, text="Drag:").pack(side="left", padx=2)
        self.drag_mode = tk.StringVar(value="select" if self.navigation == "solidworks" else "rotate")
        for label, mode in ((("Select", "select"),) if self.navigation == "solidworks" else ()) + (("Rotate", "rotate"), ("Pan", "pan")):
            ttk.Radiobutton(navigation, text=label, value=mode, variable=self.drag_mode,
                            command=self._drag_mode_changed).pack(side="left", padx=2)
        ttk.Label(navigation, text="MMB rotate · Ctrl+MMB pan · Shift+MMB zoom" if self.navigation == "solidworks" else "Shift/middle: pan").pack(side="left", padx=3)
        self.reverse_wheel = tk.BooleanVar(value=False)
        if self.navigation == "solidworks":
            ttk.Checkbutton(self, text="Reverse wheel zoom", variable=self.reverse_wheel).pack(anchor="w")
        views = ttk.Frame(self)
        views.pack(fill="x", pady=(3, 0))
        for column, (label, view) in enumerate((("Iso", "iso"), ("Top", "top"), ("Side", "side"), ("Front", "front"))):
            views.columnconfigure(column, weight=1)
            ttk.Button(views, text=label, width=5, command=lambda selected=view: self.set_view(selected)).grid(row=0, column=column, sticky="ew", padx=1)
        display_controls = ttk.Frame(self)
        display_controls.pack(fill="x", pady=(3, 0))
        display_controls.columnconfigure(0, weight=1)
        ttk.Button(display_controls, text="Fit", width=5, command=self.fit_model).grid(row=0, column=1, padx=2)
        if allow_popout:
            ttk.Button(display_controls, text="Expand 3D", width=9, command=self.open_popout).grid(row=0, column=2, padx=2)
        self.render_mode = tk.StringVar(value="Wireframe")
        mode_selector = ttk.Combobox(
            display_controls,
            textvariable=self.render_mode,
            state="readonly",
            values=RENDER_MODES,
            width=10,
        )
        mode_selector.grid(row=0, column=0, sticky="ew", padx=2)
        mode_selector.bind("<<ComboboxSelected>>", lambda _event: self.redraw())

        layer_controls = ttk.Frame(self)
        layer_controls.pack(fill="x")
        layers = ttk.Frame(self, padding=(5, 3))
        self.layers_visible = tk.BooleanVar(value=False)
        ttk.Checkbutton(layer_controls, text="Geometry layers", variable=self.layers_visible,
            command=lambda:layers.pack(fill="x") if self.layers_visible.get() else layers.pack_forget()).pack(side="left")
        self.visibility: dict[str, tk.BooleanVar] = {}
        self.all_visible = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            layers,
            text="All",
            variable=self.all_visible,
            command=self._toggle_all_visibility,
        ).grid(row=0, column=0, sticky="w")
        for index, (category, label) in enumerate((
            ("fuselage", "Fuselage"),
            ("wing", "Wing"),
            ("control_surface", "Controls"),
            ("vertical_tail", "V-tail"),
            ("horizontal_tail", "H-tail"),
            ("engine", "Engine"),
            ("nacelle", "Nacelles"),
            ("nacelle_inner", "Cowl interiors"),
            ("pylon", "Pylons"),
            ("scoop", "Scoops"),
            ("diverter", "Diverters"),
            ("duct", "Duct"),
            ("inlet", "Inlet"),
            ("aerospike", "Aerospike"),
            ("keepout", "Keep-out"),
            ("datum", "Datum axes"),
        )):
            variable = tk.BooleanVar(value=True)
            self.visibility[category] = variable
            ttk.Checkbutton(
                layers,
                text=label,
                variable=variable,
                command=self._visibility_changed,
            ).grid(row=1+index//4, column=index%4, sticky="w", padx=2)
        self.model: AircraftGeometry | None = None
        self.current_view: ReferenceView = "iso"
        self._has_drawn = False
        self._rotation_start: tuple[float, float, float, float, float, float] | None = None
        self._panning = False
        # Use fixed pixel coordinates for rotation. Plot coordinates can shift
        # during redraws, feeding movement back into the next mouse event.
        self.axes.mouse_init(rotate_btn=[], pan_btn=[], zoom_btn=[] if self.navigation == "solidworks" else [3])
        self.canvas.mpl_connect("button_press_event", self._start_rotation)
        self.canvas.mpl_connect("motion_notify_event", self._rotate)
        self.canvas.mpl_connect("button_release_event", self._end_rotation)
        self.canvas.mpl_connect("figure_leave_event", self._end_rotation)
        self.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.set_view("iso", redraw=False)
        self.view_cube = ViewCube(self.viewport, self)
        self.view_cube.place(relx=1., x=-6, y=6, anchor="ne")
        self.canvas.mpl_connect("draw_event", self.view_cube.refresh)
        self.view_cube.refresh()
        # Reserve navigation controls before allocating the remaining canvas.
        self.viewport.pack(fill="both", expand=True)

    def set_model(self, model: AircraftGeometry) -> None:
        self.model = model
        self.set_draft_error("")
        # The first draw fits the aircraft; edits retain the user's zoom and pan.
        self.redraw()
        if self._popout_preview is not None and self._popout_preview.winfo_exists():
            self._popout_preview.set_model(model)

    def set_draft_error(self, message):
        self.draft_error.set("Previous valid design — "+message if message else "")
        if message:
            self.error_banner.place(relx=0., rely=1., relwidth=1., anchor="sw")
        else:
            self.error_banner.place_forget()
        if self._popout_preview is not None and self._popout_preview.winfo_exists():
            self._popout_preview.set_draft_error(message)

    def _toggle_all_visibility(self) -> None:
        selected = self.all_visible.get()
        for variable in self.visibility.values():
            variable.set(selected)
        self.redraw()

    def _visibility_changed(self) -> None:
        self.all_visible.set(all(variable.get() for variable in self.visibility.values()))
        self.redraw()

    def redraw(self, *, preserve_limits: bool = True) -> None:
        if self.model is None:
            return
        previous_limits = None
        if preserve_limits and self._has_drawn:
            previous_limits = (
                self.axes.get_xlim3d(),
                self.axes.get_ylim3d(),
                self.axes.get_zlim3d(),
            )
        elevation, azimuth, roll = self.axes.elev, self.axes.azim, self.axes.roll
        visible = {name for name, variable in self.visibility.items() if variable.get()}
        draw_aircraft_geometry(
            self.axes,
            self.model,
            visible_categories=visible,
            render_mode=self.render_mode.get().lower(),
            reference_view=self.current_view,
        )
        self.axes.view_init(elev=elevation, azim=azimuth, roll=roll)
        if previous_limits is not None:
            self.axes.set_xlim3d(*previous_limits[0])
            self.axes.set_ylim3d(*previous_limits[1])
            self.axes.set_zlim3d(*previous_limits[2])
        self.axes.mouse_init(rotate_btn=[], pan_btn=[], zoom_btn=[] if self.navigation == "solidworks" else [3])
        self._has_drawn = True
        self.canvas.draw_idle()

    def _start_rotation(self, event: Any) -> None:
        if self.model is None or event.button not in (1, 2) or self.axes.get_navigate_mode() is not None:
            return
        if self.navigation == "solidworks":
            keys = (getattr(event, "key", None) or "").lower()
            if event.button == 2 and getattr(event, "dblclick", False):
                self.fit_model(); return
            if event.button == 2 and "shift" in keys:
                self._zoom_start = (event.y, (self.axes.get_xlim3d(), self.axes.get_ylim3d(), self.axes.get_zlim3d()))
                return
            pan = (event.button == 2 and ("control" in keys or "ctrl" in keys)) or (event.button == 1 and self.drag_mode.get() == "pan")
            if pan:
                self.axes.get_proj(); self.axes.start_pan(event.x, event.y, 1)
                self._panning = True; self._rotation_start = None
                return
            if event.button == 1 and self.drag_mode.get() != "rotate":
                return
            scale = 180.0 / max(1.0, min(self.figure.bbox.width, self.figure.bbox.height))
            self._rotation_start = (event.x, event.y, self.axes.elev, self.axes.azim, self.axes.roll, scale)
            return
        mode = getattr(self, "drag_mode", None)
        if event.button == 2 or (mode is not None and mode.get() == "pan") or "shift" in (getattr(event, "key", None) or ""):
            self.axes.get_proj()
            self.axes.start_pan(event.x, event.y, 1)
            self._panning = True
            self._rotation_start = None
            return
        scale = 180.0 / max(1.0, min(self.figure.bbox.width, self.figure.bbox.height))
        self._rotation_start = (event.x, event.y, self.axes.elev, self.axes.azim, self.axes.roll, scale)

    def _rotate(self, event: Any) -> None:
        if self._zoom_start is not None:
            import math
            y, limits = self._zoom_start
            factor = math.exp(max(-4., min(4., -(event.y-y)*2/max(1., self.figure.bbox.height))))
            for setter, limit in zip((self.axes.set_xlim3d, self.axes.set_ylim3d, self.axes.set_zlim3d), scaled_limits(limits, factor)):
                setter(*limit)
            self.canvas.draw_idle(); return
        if getattr(self, "_panning", False) and self.axes.get_navigate_mode() is None:
            self.axes.drag_pan(1, None, event.x, event.y)
            self.canvas.draw_idle()
            return
        if self._rotation_start is None or self.axes.get_navigate_mode() is not None:
            return
        x, y, elevation, azimuth, roll, scale = self._rotation_start
        self.axes.view_init(
            elev=max(-90.0, min(90.0, elevation - (event.y - y) * scale)),
            azim=azimuth - (event.x - x) * scale,
            roll=roll,
        )
        self.canvas.draw_idle()

    def _end_rotation(self, _event: Any) -> None:
        self._zoom_start = None
        self._rotation_start = None
        if getattr(self, "_panning", False):
            self.axes.end_pan()
            self._panning = False

    def _drag_mode_changed(self) -> None:
        self._end_rotation(None)
        mode = self.axes.get_navigate_mode()
        if mode is not None:
            getattr(self.toolbar, mode.lower())()

    def _on_scroll(self, event: Any) -> None:
        if self.model is None:
            return
        direction = getattr(event, "step", 0.0)
        if direction == 0.0:
            direction = 1.0 if getattr(event, "button", None) == "up" else -1.0
        if self.reverse_wheel.get(): direction = -direction
        factor = 0.84 if direction > 0.0 else 1.19
        if self.navigation == "solidworks":
            self._zoom_at_pointer(event, factor)
            return
        limits = scaled_limits(
            (
                self.axes.get_xlim3d(),
                self.axes.get_ylim3d(),
                self.axes.get_zlim3d(),
            ),
            factor,
        )
        self.axes.set_xlim3d(*limits[0])
        self.axes.set_ylim3d(*limits[1])
        self.axes.set_zlim3d(*limits[2])
        self.canvas.draw_idle()

    def _zoom_at_pointer(self, event, factor):
        """Anchor wheel zoom in the view plane through the current view center."""
        import numpy as np
        from mpl_toolkits.mplot3d import proj3d
        limits = (self.axes.get_xlim3d(), self.axes.get_ylim3d(), self.axes.get_zlim3d())
        center = np.array([sum(pair)/2 for pair in limits])
        anchor = center
        if getattr(event, "inaxes", None) is self.axes:
            projection = self.axes.get_proj()
            depth = proj3d.proj_transform(*center, projection)[2]
            x, y = self.axes.transData.inverted().transform((event.x, event.y))
            point = np.asarray(proj3d.inv_transform(x, y, depth, np.linalg.inv(projection))).reshape(3)
            if np.isfinite(point).all(): anchor = point
        for setter, pair, value in zip((self.axes.set_xlim3d, self.axes.set_ylim3d, self.axes.set_zlim3d), limits, anchor):
            setter(*(value+(bound-value)*factor for bound in pair))
        self.canvas.draw_idle()

    def fit_model(self):
        """Fit only on explicit request; parameter edits never change the camera."""
        self.redraw(preserve_limits=False)

    def open_popout(self):
        if self._popout is not None and self._popout.winfo_exists():
            self._popout.lift()
            return
        window = tk.Toplevel(self)
        self._popout = window
        window.title("PRISM — Live 3D view")
        window.geometry(f"{window.winfo_screenwidth()}x{max(500, window.winfo_screenheight()-80)}+0+0")
        preview = GeometryPreview(window, allow_popout=False, navigation=self.navigation)
        self._popout_preview = preview
        preview.reverse_wheel.set(self.reverse_wheel.get())
        preview.pack(fill="both", expand=True)
        if self.model is not None:
            preview.set_model(self.model)
            preview.current_view = self.current_view
            configure_reference_view(preview.axes, self.current_view)
            preview.axes.view_init(elev=self.axes.elev, azim=self.axes.azim, roll=self.axes.roll)
            preview.axes.set_xlim3d(*self.axes.get_xlim3d())
            preview.axes.set_ylim3d(*self.axes.get_ylim3d())
            preview.axes.set_zlim3d(*self.axes.get_zlim3d())
            preview.canvas.draw_idle()
        if self.draft_error.get():
            preview.set_draft_error(self.draft_error.get().removeprefix("Previous valid design — "))
        window.bind("<Escape>", lambda _event:self._close_popout())
        window.protocol("WM_DELETE_WINDOW", self._close_popout)

    def _close_popout(self, event=None):
        if event is not None and event.widget is not self:
            return
        window, self._popout = self._popout, None
        self._popout_preview = None
        if window is not None and window.winfo_exists():
            window.destroy()

    def set_view(self, view: str, *, redraw: bool = True) -> None:
        if view not in REFERENCE_VIEWS:
            raise ValueError("Unknown reference view.")
        self.current_view = view
        self.axes.view_init(elev=VIEW_ANGLES[view][0], azim=VIEW_ANGLES[view][1], roll=0.)
        configure_reference_view(self.axes, view)
        if redraw:
            self.canvas.draw_idle()
