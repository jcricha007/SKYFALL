"""
EDF VTOL Rocket - Center-of-Mass / Mass-Properties Layout Tool
==============================================================
An interactive pre-CAD tool for laying out simplified components
(box, cylinder, tube, sphere, cone), assigning each a mass, moving
them in 3D, and seeing a live Center of Mass (CoM) plus the full
inertia tensor about the CoM.

Purpose
-------
Iterate on component placement BEFORE professional CAD work. The
outputs (total mass, CoM, I_x / I_y / I_z, and CoM->gimbal distance d)
feed directly into the TVC vane sizing tool: save a layout here, then
use "Import Mass Properties" in that tool to pull the numbers across
without retyping them.

Coordinate frame  (aircraft body frame)
----------------------------------------
    X  -> forward (nose)            thrust axis for this vehicle
    Y  -> right
    Z  -> down
Everything in the model is stored in SI units: metres, kg, kg.m^2.
The GUI displays lengths/positions in millimetres for convenience.

Mass properties
---------------
Each primitive has a closed-form volume and a principal-axis inertia
tensor (diagonal in its own local frame). For a component:

    R         = rotation_matrix(roll, pitch, yaw)        # body <- local
    I_body    = R . diag(Ixx, Iyy, Izz) . R^T            # tensor in body axes
    I_about_O = I_body + m * (|d|^2 . E  -  d (x) d)      # parallel axis

where d is the vector from the point of interest to the component CoM.
The tool sums mass-weighted positions for the overall CoM, then sums
each component's inertia about that CoM.

Rotation convention: body 3-2-1 (yaw about Z, then pitch about Y,
then roll about X):  R = Rz(yaw) . Ry(pitch) . Rx(roll).

Dependencies
------------
The 3D editor needs a Qt/VTK stack that the rest of the package does not:

    pip install -e '.[layout]'      # pyvista, pyvistaqt, PyQt5

Because that stack cannot be embedded in a Tkinter frame, the desktop
launcher starts this tool in its own window as a separate process.
"""

from __future__ import annotations

import argparse
import os
import sys
import json
import itertools
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np

# The mass-properties core below depends only on numpy, so it can be imported
# headlessly -- the TVC vane sizing tool does exactly that to read I_x / I_y /
# I_z out of a saved layout. The GUI stack is imported lazily further down and
# is only required to launch the window.


# ====================================================================== #
#  Geometry / inertia
# ====================================================================== #

PRIMITIVES = ("box", "cylinder", "tube", "sphere", "cone")
LAYOUT_SCHEMA_VERSION = 2

# Which dimension keys each primitive uses (all in metres, stored SI).
DIMS = {
    "box":      ("lx", "ly", "lz"),
    "cylinder": ("radius", "length"),
    "tube":     ("r_outer", "r_inner", "length"),
    "sphere":   ("radius",),
    "cone":     ("radius", "height"),
}

# Sensible defaults (metres) when a new component is created.
DIM_DEFAULTS = {
    "lx": 0.10, "ly": 0.10, "lz": 0.10,
    "radius": 0.035, "length": 0.10,
    "r_outer": 0.040, "r_inner": 0.035,
    "height": 0.10,
}

_COLOR_CYCLE = itertools.cycle([
    "tomato", "steelblue", "mediumseagreen", "gold", "orchid",
    "darkorange", "lightseagreen", "slateblue", "salmon", "khaki",
])


def _finite_vector(value, *, name: str, length: int = 3) -> np.ndarray:
    """Return a finite vector of the requested length or raise a clear error."""
    array = np.asarray(value, dtype=float)
    if array.shape != (length,):
        raise ValueError(f"{name} must contain exactly {length} values.")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} must contain only finite values.")
    return array


def rotation_matrix(roll_deg: float, pitch_deg: float, yaw_deg: float) -> np.ndarray:
    """Body-from-local rotation, 3-2-1 (yaw, pitch, roll). Angles in degrees."""
    r, p, y = np.radians([roll_deg, pitch_deg, yaw_deg])
    cx, sx = np.cos(r), np.sin(r)
    cy, sy = np.cos(p), np.sin(p)
    cz, sz = np.cos(y), np.sin(y)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]])
    return Rz @ Ry @ Rx


@dataclass
class Component:
    name: str
    ctype: str
    pos: list                       # [x, y, z] of the component CoM, metres
    rot: list = field(default_factory=lambda: [0.0, 0.0, 0.0])  # roll,pitch,yaw deg
    dims: dict = field(default_factory=dict)                    # metres
    mass_mode: str = "density"      # "density" | "direct"
    density: float = 1000.0         # kg/m^3 (used when mass_mode == "density")
    mass_direct: float = 0.1        # kg     (used when mass_mode == "direct")
    color: str = "tomato"

    def validate(self) -> None:
        """Validate the primitive before it contributes to mass properties.

        Saved layouts are user-editable JSON, so validation belongs in the
        calculation core rather than only in GUI widget limits.
        """
        if self.ctype not in PRIMITIVES:
            raise ValueError(f"{self.name or 'component'}: unknown primitive {self.ctype!r}.")
        if not str(self.name).strip():
            raise ValueError("Component names cannot be blank.")
        self.pos = _finite_vector(self.pos, name=f"{self.name} position").tolist()
        self.rot = _finite_vector(self.rot, name=f"{self.name} rotation").tolist()
        if self.mass_mode not in {"density", "direct"}:
            raise ValueError(
                f"{self.name}: mass mode must be 'density' or 'direct', "
                f"not {self.mass_mode!r}."
            )

        expected = DIMS[self.ctype]
        missing = [key for key in expected if key not in self.dims]
        if missing:
            raise ValueError(f"{self.name}: missing dimension(s): {', '.join(missing)}.")
        for key in expected:
            try:
                value = float(self.dims[key])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{self.name}: {key} must be numeric.") from exc
            if not np.isfinite(value):
                raise ValueError(f"{self.name}: {key} must be finite.")
            if key == "r_inner":
                if value < 0.0:
                    raise ValueError(f"{self.name}: r_inner cannot be negative.")
            elif value <= 0.0:
                raise ValueError(f"{self.name}: {key} must be greater than zero.")
            self.dims[key] = value
        if self.ctype == "tube" and not (
            float(self.dims["r_inner"]) < float(self.dims["r_outer"])
        ):
            raise ValueError(f"{self.name}: r_inner must be smaller than r_outer.")

        if self.mass_mode == "direct":
            try:
                value = float(self.mass_direct)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{self.name}: direct mass must be numeric.") from exc
            self.mass_direct = value
            label = "direct mass"
        else:
            try:
                value = float(self.density)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{self.name}: density must be numeric.") from exc
            self.density = value
            label = "density"
        if not np.isfinite(value) or value <= 0.0:
            raise ValueError(f"{self.name}: {label} must be finite and greater than zero.")

    # ---- mass / volume ------------------------------------------------ #
    def volume(self) -> float:
        self.validate()
        d = self.dims
        t = self.ctype
        if t == "box":
            return d["lx"] * d["ly"] * d["lz"]
        if t == "cylinder":
            return np.pi * d["radius"] ** 2 * d["length"]
        if t == "tube":
            return np.pi * (d["r_outer"] ** 2 - d["r_inner"] ** 2) * d["length"]
        if t == "sphere":
            return 4.0 / 3.0 * np.pi * d["radius"] ** 3
        if t == "cone":
            return 1.0 / 3.0 * np.pi * d["radius"] ** 2 * d["height"]
        raise ValueError(f"unknown primitive {t!r}")

    def mass(self) -> float:
        self.validate()
        if self.mass_mode == "direct":
            return float(self.mass_direct)
        return float(self.density) * self._volume_unchecked()

    def _volume_unchecked(self) -> float:
        """Volume implementation used after validation to avoid recursion."""
        d = self.dims
        if self.ctype == "box":
            return d["lx"] * d["ly"] * d["lz"]
        if self.ctype == "cylinder":
            return np.pi * d["radius"] ** 2 * d["length"]
        if self.ctype == "tube":
            return np.pi * (d["r_outer"] ** 2 - d["r_inner"] ** 2) * d["length"]
        if self.ctype == "sphere":
            return 4.0 / 3.0 * np.pi * d["radius"] ** 3
        if self.ctype == "cone":
            return np.pi * d["radius"] ** 2 * d["height"] / 3.0
        raise AssertionError("validated primitive is unsupported")

    # ---- inertia ------------------------------------------------------ #
    def inertia_local_diag(self) -> np.ndarray:
        """Principal moments (Ixx, Iyy, Izz) about the component CoM, local frame."""
        m = self.mass()
        d = self.dims
        t = self.ctype
        if t == "box":
            Ixx = m / 12.0 * (d["ly"] ** 2 + d["lz"] ** 2)
            Iyy = m / 12.0 * (d["lx"] ** 2 + d["lz"] ** 2)
            Izz = m / 12.0 * (d["lx"] ** 2 + d["ly"] ** 2)
        elif t == "cylinder":
            r, L = d["radius"], d["length"]
            Izz = 0.5 * m * r ** 2                       # axial (local Z)
            Ixx = Iyy = m / 12.0 * (3.0 * r ** 2 + L ** 2)
        elif t == "tube":
            ro, ri, L = d["r_outer"], d["r_inner"], d["length"]
            Izz = 0.5 * m * (ro ** 2 + ri ** 2)
            Ixx = Iyy = m / 12.0 * (3.0 * (ro ** 2 + ri ** 2) + L ** 2)
        elif t == "sphere":
            r = d["radius"]
            Ixx = Iyy = Izz = 0.4 * m * r ** 2
        elif t == "cone":
            r, h = d["radius"], d["height"]
            Izz = 3.0 / 10.0 * m * r ** 2                # axial (local Z)
            Ixx = Iyy = m * (3.0 / 20.0 * r ** 2 + 3.0 / 80.0 * h ** 2)
        else:
            raise ValueError(f"unknown primitive {t!r}")
        return np.diag([Ixx, Iyy, Izz])

    def rotation(self) -> np.ndarray:
        return rotation_matrix(*self.rot)

    def inertia_body(self) -> np.ndarray:
        """Inertia tensor about the component CoM, expressed in body axes."""
        R = self.rotation()
        return R @ self.inertia_local_diag() @ R.T

    # ---- rendering ---------------------------------------------------- #
    def make_mesh(self):
        import pyvista as pv
        d = self.dims
        t = self.ctype
        if t == "box":
            mesh = pv.Cube(center=(0, 0, 0),
                           x_length=d["lx"], y_length=d["ly"], z_length=d["lz"])
        elif t == "cylinder":
            mesh = pv.Cylinder(center=(0, 0, 0), direction=(0, 0, 1),
                               radius=d["radius"], height=d["length"])
        elif t == "tube":
            disc = pv.Disc(center=(0, 0, 0), inner=d["r_inner"], outer=d["r_outer"],
                           normal=(0, 0, 1), r_res=2, c_res=48)
            mesh = disc.extrude((0, 0, d["length"]), capping=True)
            mesh = mesh.translate((0, 0, -d["length"] / 2.0), inplace=False)
        elif t == "sphere":
            mesh = pv.Sphere(radius=d["radius"], center=(0, 0, 0))
        elif t == "cone":
            # VTK cone "center" is the axis midpoint; mass centroid sits h/4 from
            # the base. Shift the mesh so its mass centroid lands at the origin.
            mesh = pv.Cone(center=(0, 0, d["height"] / 4.0), direction=(0, 0, 1),
                           height=d["height"], radius=d["radius"], resolution=48)
        else:
            raise ValueError(f"unknown primitive {t!r}")

        T = np.eye(4)
        T[:3, :3] = self.rotation()
        T[:3, 3] = self.pos
        mesh = mesh.transform(T, inplace=False)
        return mesh

    # ---- serialisation ------------------------------------------------ #
    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict) -> "Component":
        if not isinstance(data, dict):
            raise ValueError("Each component must be a JSON object.")
        component = Component(**data)
        component.validate()
        return component


def aggregate(components: list[Component]):
    """Return (total_mass, com[3], inertia_about_com[3x3])."""
    if not isinstance(components, (list, tuple)):
        raise ValueError("components must be a list or tuple.")
    total = 0.0
    weighted = np.zeros(3)
    for c in components:
        if not isinstance(c, Component):
            raise ValueError("Every entry must be a Component.")
        c.validate()
        m = c.mass()
        total += m
        weighted += m * _finite_vector(c.pos, name=f"{c.name} position")
    if not components:
        return 0.0, np.zeros(3), np.zeros((3, 3))

    if not np.isfinite(total) or total <= 0.0:
        raise ValueError("Total mass must be finite and greater than zero.")

    com = weighted / total
    I = np.zeros((3, 3))
    E = np.eye(3)
    for c in components:
        m = c.mass()
        d = _finite_vector(c.pos, name=f"{c.name} position") - com
        I += c.inertia_body() + m * (d @ d * E - np.outer(d, d))
    # Remove floating-point asymmetry before eigen-analysis or export.
    I = 0.5 * (I + I.T)
    if not np.all(np.isfinite(I)):
        raise ValueError("The aggregate inertia tensor is not finite.")
    eigenvalues = np.linalg.eigvalsh(I)
    tolerance = max(1.0, float(np.max(np.abs(eigenvalues)))) * 1e-12
    if float(np.min(eigenvalues)) < -tolerance:
        raise ValueError("The aggregate inertia tensor is not positive semidefinite.")
    return float(total), com, I


def mass_properties(components: list[Component], gimbal=(0.0, 0.0, 0.0)) -> dict:
    """Calculate the complete layout result, including TVC-relevant offsets."""
    gimbal_m = _finite_vector(gimbal, name="gimbal point")
    total, com, inertia = aggregate(components)
    if total <= 0.0:
        raise ValueError("The layout contains no positive-mass components.")

    principal_moments, principal_axes = np.linalg.eigh(inertia)
    com_to_gimbal = gimbal_m - com
    gimbal_to_com = -com_to_gimbal
    axial = abs(float(com_to_gimbal[0]))
    lateral = float(np.linalg.norm(com_to_gimbal[1:]))
    return {
        "components": list(components),
        "total_mass_kg": total,
        "com_m": com,
        "inertia_kg_m2": inertia,
        "principal_moments_kg_m2": principal_moments,
        "principal_axes_body": principal_axes,
        "gimbal_m": gimbal_m,
        # This vector now follows its name: final point minus initial point.
        "com_to_gimbal_vector_m": com_to_gimbal,
        "gimbal_to_com_vector_m": gimbal_to_com,
        "com_to_gimbal_m": float(np.linalg.norm(com_to_gimbal)),
        # The linked small-angle TVC model uses axial separation as its lever.
        "tvc_axial_lever_arm_m": axial,
        # A lateral offset creates a static moment under nominal axial thrust.
        "thrust_axis_offset_m": lateral,
    }


def layout_document(components: list[Component], gimbal) -> dict:
    """Build the versioned JSON document written by the editor."""
    mass_properties(components, gimbal)  # validate before serialization
    return {
        "schema_version": LAYOUT_SCHEMA_VERSION,
        "frame": "X-forward, Y-right, Z-down; SI units (m, kg)",
        "gimbal": _finite_vector(gimbal, name="gimbal point").tolist(),
        "components": [c.to_dict() for c in components],
    }


def read_layout(path) -> dict:
    """Read and validate a saved layout using only numpy."""
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Unable to read layout {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    version = data.get("schema_version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version not in {
        1,
        LAYOUT_SCHEMA_VERSION,
    }:
        raise ValueError(
            f"{path} uses unsupported layout schema version {version!r}."
        )
    raw_components = data.get("components", [])
    if not isinstance(raw_components, list) or not raw_components:
        raise ValueError(f"{path} contains no components.")
    try:
        components = [Component.from_dict(item) for item in raw_components]
        return mass_properties(components, data.get("gimbal", [0.0, 0.0, 0.0]))
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"Invalid layout {path}: {exc}") from exc


def format_mass_properties(properties: dict) -> str:
    """Create the auditable text report shown by the GUI and used headlessly."""
    total = float(properties["total_mass_kg"])
    com = np.asarray(properties["com_m"], float)
    inertia = np.asarray(properties["inertia_kg_m2"], float)
    vector = np.asarray(properties["com_to_gimbal_vector_m"], float)
    moments = np.asarray(properties["principal_moments_kg_m2"], float)
    axes = np.asarray(properties["principal_axes_body"], float)
    components = properties["components"]

    lines = [
        "=" * 54,
        "MASS PROPERTIES (about aggregate CoM; body axes)",
        "=" * 54,
        f"Components       : {len(components)}",
        f"Total mass       : {total:.6f} kg",
        "",
        "Center of mass [mm] (X forward, Y right, Z down)",
        f"  x = {com[0] * MM:11.3f}",
        f"  y = {com[1] * MM:11.3f}",
        f"  z = {com[2] * MM:11.3f}",
        "",
        "Inertia tensor about CoM [kg·m²]",
    ]
    lines.extend("  [{:12.7f} {:12.7f} {:12.7f}]".format(*row) for row in inertia)
    lines.extend(
        [
            "",
            "Body-axis moments and products [kg·m²]",
            f"  Ixx roll  = {inertia[0, 0]:.7f}",
            f"  Iyy pitch = {inertia[1, 1]:.7f}",
            f"  Izz yaw   = {inertia[2, 2]:.7f}",
            f"  Ixy = {inertia[0, 1]:.7f}   Ixz = {inertia[0, 2]:.7f}   Iyz = {inertia[1, 2]:.7f}",
            "",
            "Principal moments [kg·m²] (ascending)",
            "  " + "  ".join(f"{value:.7f}" for value in moments),
            "Principal-axis directions in body coordinates (columns)",
        ]
    )
    lines.extend("  [{:10.6f} {:10.6f} {:10.6f}]".format(*row) for row in axes)
    lines.extend(
        [
            "",
            "CoM → gimbal vector [mm]",
            f"  dx = {vector[0] * MM:10.3f}",
            f"  dy = {vector[1] * MM:10.3f}",
            f"  dz = {vector[2] * MM:10.3f}",
            f"  3D distance        = {properties['com_to_gimbal_m'] * MM:10.3f} mm",
            f"  TVC axial lever    = {properties['tvc_axial_lever_arm_m'] * MM:10.3f} mm",
            f"  thrust-axis offset = {properties['thrust_axis_offset_m'] * MM:10.3f} mm",
            "",
            "Per-component mass [kg]",
        ]
    )
    lines.extend(f"  {c.name:<24s} {c.mass():.6f}" for c in components)
    if properties["thrust_axis_offset_m"] > 1e-6:
        lines.extend(
            [
                "",
                "WARNING: the gimbal is laterally offset from the CoM. Nominal axial",
                "thrust therefore creates a static moment; the linked TVC tool imports",
                "the axial separation, not the 3D distance, as its control lever arm.",
            ]
        )
    return "\n".join(lines)


# ====================================================================== #
#  GUI
# ====================================================================== #

MM = 1000.0  # metres -> millimetres for display

from .runtime import AUTOSAVE_DIRECTORY, configure_logging

# Crash-safety: the current layout is mirrored here after every change so an
# unexpected exit never loses work. It is auto-loaded on the next launch, and
# it doubles as the file the TVC tool imports by default.
AUTOSAVE_PATH = str(AUTOSAVE_DIRECTORY / "com_layout.json")

try:
    from PyQt5 import QtWidgets, QtCore
    from pyvistaqt import QtInteractor
    import pyvista as pv
    _HAVE_GUI = True
    _GUI_IMPORT_ERROR = None
    _Base = QtWidgets.QMainWindow
except ImportError as _gui_exc:
    # Allow the module (and its mass-properties core) to import with only
    # numpy present. The class below still parses because it inherits from
    # object; it just can't be instantiated without the GUI stack.
    _HAVE_GUI = False
    _GUI_IMPORT_ERROR = _gui_exc
    _Base = object


class MainWindow(_Base):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("VTOL Mass-Properties / CoM Layout Tool")
        self.resize(1320, 820)

        self.components: list[Component] = []
        self.gimbal = np.array([0.0, 0.0, 0.0])   # reference point (e.g. EDF exit)
        self._loading = False                      # guard against signal echo
        self._actors: dict = {}

        self._build_ui()
        self._initial_scene()

    # ------------------------------------------------------------------ #
    #  Layout
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        root = QtWidgets.QHBoxLayout(central)

        # ---- left: component list + add/remove ------------------------ #
        left = QtWidgets.QVBoxLayout()
        root.addLayout(left, 0)

        add_row = QtWidgets.QHBoxLayout()
        self.type_combo = QtWidgets.QComboBox()
        self.type_combo.addItems(PRIMITIVES)
        add_btn = QtWidgets.QPushButton("Add")
        add_btn.clicked.connect(self.on_add)
        add_row.addWidget(self.type_combo, 1)
        add_row.addWidget(add_btn, 0)
        left.addLayout(add_row)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.currentRowChanged.connect(self.on_select)
        left.addWidget(self.list_widget, 1)

        btn_row = QtWidgets.QHBoxLayout()
        dup_btn = QtWidgets.QPushButton("Duplicate")
        del_btn = QtWidgets.QPushButton("Delete")
        dup_btn.clicked.connect(self.on_duplicate)
        del_btn.clicked.connect(self.on_delete)
        btn_row.addWidget(dup_btn)
        btn_row.addWidget(del_btn)
        left.addLayout(btn_row)

        io_row = QtWidgets.QHBoxLayout()
        save_btn = QtWidgets.QPushButton("Save...")
        load_btn = QtWidgets.QPushButton("Load...")
        save_btn.clicked.connect(self.on_save)
        load_btn.clicked.connect(self.on_load)
        io_row.addWidget(save_btn)
        io_row.addWidget(load_btn)
        left.addLayout(io_row)

        # ---- centre: 3D viewport -------------------------------------- #
        self.plotter = QtInteractor(central)
        root.addWidget(self.plotter.interactor, 1)
        self.plotter.set_background("white")
        self.plotter.add_axes(xlabel="X fwd", ylabel="Y right", zlabel="Z down")
        # X forward / Y right / Z down -> look from front-upper-left.
        self.plotter.camera_position = [(0.6, -0.6, -0.5), (0, 0, 0), (0, 0, -1)]

        # ---- right: property editor + results ------------------------- #
        right_widget = QtWidgets.QWidget()
        right_widget.setFixedWidth(330)
        right = QtWidgets.QVBoxLayout(right_widget)   # layout parented to widget
        root.addWidget(right_widget, 0)

        self.prop_box = QtWidgets.QGroupBox("Selected component")
        self.form = QtWidgets.QFormLayout(self.prop_box)
        right.addWidget(self.prop_box)

        gimbal_box = QtWidgets.QGroupBox("Reference / gimbal point (mm)")
        gl = QtWidgets.QFormLayout(gimbal_box)
        self.gimbal_spin = []
        for axis in ("X", "Y", "Z"):
            sb = self._mk_spin(-5000, 5000, 1.0)
            sb.valueChanged.connect(self.on_gimbal_changed)
            gl.addRow(axis, sb)
            self.gimbal_spin.append(sb)
        right.addWidget(gimbal_box)

        self.results = QtWidgets.QPlainTextEdit()
        self.results.setReadOnly(True)
        self.results.setFont(QtWidgets.QApplication.font())
        mono = self.results.font()
        mono.setFamily("Consolas")
        self.results.setFont(mono)
        right.addWidget(self.results, 1)

        self.w: dict = {}   # current property-editor widgets

    @staticmethod
    def _mk_spin(lo, hi, step, decimals=3):
        sb = QtWidgets.QDoubleSpinBox()
        sb.setRange(lo, hi)
        sb.setSingleStep(step)
        sb.setDecimals(decimals)
        return sb

    # ------------------------------------------------------------------ #
    #  Component CRUD
    # ------------------------------------------------------------------ #
    def _initial_scene(self):
        # Recover the autosaved layout from a previous session if present,
        # otherwise start from a simple default scene.
        if os.path.exists(AUTOSAVE_PATH) and self._load_path(AUTOSAVE_PATH):
            sys.stderr.write(f"[autosave] recovered layout from {AUTOSAVE_PATH}\n")
            return
        body = Component(
            name="fuselage_tube", ctype="tube",
            pos=[0.0, 0.0, 0.0], rot=[0.0, 90.0, 0.0],   # axis along X (forward)
            dims={"r_outer": 0.045, "r_inner": 0.042, "length": 0.50},
            mass_mode="density", density=1400.0, color="steelblue",
        )
        self.components.append(body)
        self._select(0)
        self.recompute()

    def _persist(self):
        """Mirror the current state to the autosave file. Never raises."""
        try:
            data = layout_document(self.components, self.gimbal)
            os.makedirs(os.path.dirname(AUTOSAVE_PATH), exist_ok=True)
            tmp = AUTOSAVE_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, AUTOSAVE_PATH)   # atomic; never a half-written file
        except Exception as exc:             # pragma: no cover - best effort
            sys.stderr.write(f"[autosave] failed: {exc}\n")

    def closeEvent(self, event):
        self._persist()
        super().closeEvent(event)

    def on_add(self):
        t = self.type_combo.currentText()
        dims = {k: DIM_DEFAULTS[k] for k in DIMS[t]}
        c = Component(
            name=f"{t}_{len(self.components) + 1}",
            ctype=t, pos=[0.0, 0.0, 0.0], dims=dims,
            color=next(_COLOR_CYCLE),
        )
        self.components.append(c)
        self._select(len(self.components) - 1)
        self.recompute()

    def on_duplicate(self):
        i = self.list_widget.currentRow()
        if i < 0:
            return
        src = self.components[i]
        clone = Component.from_dict(json.loads(json.dumps(src.to_dict())))
        clone.name = src.name + "_copy"
        clone.pos = [src.pos[0], src.pos[1], src.pos[2]]
        self.components.insert(i + 1, clone)
        self._select(i + 1)
        self.recompute()

    def on_delete(self):
        i = self.list_widget.currentRow()
        if i < 0:
            return
        del self.components[i]
        self._select(min(i, len(self.components) - 1))
        self.recompute()

    def _refresh_list(self, select="keep"):
        """Repopulate the list, preserving (or setting) the selected row.

        clear() drops the current selection, so we capture it first and
        restore it with signals blocked. Returns the resulting row index.
        """
        prev = self.list_widget.currentRow()
        self.list_widget.blockSignals(True)
        self.list_widget.clear()
        for c in self.components:
            self.list_widget.addItem(f"{c.name}  [{c.ctype}]")
        row = prev if select == "keep" else select
        if self.components:
            row = max(0, min(row, len(self.components) - 1))
        else:
            row = -1
        self.list_widget.setCurrentRow(row)
        self.list_widget.blockSignals(False)
        return row

    def _select(self, row):
        """Programmatically select a row and (re)build its property form.

        Signals are blocked during the list update, so we build the form
        explicitly rather than relying on currentRowChanged firing.
        """
        row = self._refresh_list(select=row)
        if row >= 0:
            self._build_form(row)
        else:
            self._clear_form()

    # ------------------------------------------------------------------ #
    #  Property editor
    # ------------------------------------------------------------------ #
    def on_select(self, row: int):
        self._build_form(row)

    def _clear_form(self):
        while self.form.rowCount():
            self.form.removeRow(0)
        self.w = {}

    def _build_form(self, row: int):
        self._clear_form()
        if row < 0 or row >= len(self.components):
            return
        c = self.components[row]
        self._loading = True

        name = QtWidgets.QLineEdit(c.name)
        name.textChanged.connect(self.on_field_changed)
        self.form.addRow("Name", name)
        self.w["name"] = name

        type_combo = QtWidgets.QComboBox()
        type_combo.addItems(PRIMITIVES)
        type_combo.setCurrentText(c.ctype)
        type_combo.currentTextChanged.connect(self.on_type_changed)
        self.form.addRow("Type", type_combo)
        self.w["ctype"] = type_combo

        color = QtWidgets.QLineEdit(c.color)
        color.textChanged.connect(self.on_field_changed)
        self.form.addRow("Color", color)
        self.w["color"] = color

        # mass mode
        mode = QtWidgets.QComboBox()
        mode.addItems(["density", "direct"])
        mode.setCurrentText(c.mass_mode)
        mode.currentTextChanged.connect(self.on_mode_changed)
        self.form.addRow("Mass mode", mode)
        self.w["mass_mode"] = mode

        if c.mass_mode == "density":
            dens = self._mk_spin(0.1, 30000, 10.0, decimals=1)
            dens.setValue(c.density)
            dens.valueChanged.connect(self.on_field_changed)
            self.form.addRow("Density [kg/m^3]", dens)
            self.w["density"] = dens
        else:
            md = self._mk_spin(0.0001, 1000, 0.01, decimals=4)
            md.setValue(c.mass_direct)
            md.valueChanged.connect(self.on_field_changed)
            self.form.addRow("Mass [kg]", md)
            self.w["mass_direct"] = md

        # dimensions (mm)
        for key in DIMS[c.ctype]:
            minimum = 0.0 if key == "r_inner" else 0.01
            sb = self._mk_spin(minimum, 5000, 1.0, decimals=2)
            sb.setValue(c.dims.get(key, DIM_DEFAULTS[key]) * MM)
            sb.valueChanged.connect(self.on_field_changed)
            self.form.addRow(f"{key} [mm]", sb)
            self.w[f"dim_{key}"] = sb

        # position (mm)
        for j, axis in enumerate(("x", "y", "z")):
            sb = self._mk_spin(-5000, 5000, 1.0, decimals=2)
            sb.setValue(c.pos[j] * MM)
            sb.valueChanged.connect(self.on_field_changed)
            self.form.addRow(f"pos {axis} [mm]", sb)
            self.w[f"pos_{axis}"] = sb

        # rotation (deg)
        for j, axis in enumerate(("roll", "pitch", "yaw")):
            sb = self._mk_spin(-360, 360, 5.0, decimals=1)
            sb.setValue(c.rot[j])
            sb.valueChanged.connect(self.on_field_changed)
            self.form.addRow(f"{axis} [deg]", sb)
            self.w[f"rot_{axis}"] = sb

        self._loading = False

    def _current(self) -> Component | None:
        i = self.list_widget.currentRow()
        if 0 <= i < len(self.components):
            return self.components[i]
        return None

    def _rebuild_form_deferred(self):
        # Rebuilding the form destroys the combo box that is *currently*
        # emitting the signal we're inside. Deleting a widget from within
        # its own slot is a use-after-free crash in Qt, so defer the rebuild
        # to the next event-loop tick once the signal has fully unwound.
        QtCore.QTimer.singleShot(0, lambda: self._build_form(self.list_widget.currentRow()))

    def on_type_changed(self, new_type: str):
        if self._loading:
            return
        c = self._current()
        if c is None:
            return
        c.ctype = new_type
        c.dims = {k: DIM_DEFAULTS[k] for k in DIMS[new_type]}
        self._refresh_list()          # preserves current selection
        self.recompute()
        self._rebuild_form_deferred()

    def on_mode_changed(self, new_mode: str):
        if self._loading:
            return
        c = self._current()
        if c is None:
            return
        c.mass_mode = new_mode
        self.recompute()
        self._rebuild_form_deferred()

    def on_field_changed(self, *_):
        if self._loading:
            return
        c = self._current()
        if c is None:
            return
        c.name = self.w["name"].text()
        c.color = self.w["color"].text().strip() or "tomato"
        if "density" in self.w:
            c.density = self.w["density"].value()
        if "mass_direct" in self.w:
            c.mass_direct = self.w["mass_direct"].value()
        for key in DIMS[c.ctype]:
            c.dims[key] = self.w[f"dim_{key}"].value() / MM
        c.pos = [self.w[f"pos_{a}"].value() / MM for a in ("x", "y", "z")]
        c.rot = [self.w[f"rot_{a}"].value() for a in ("roll", "pitch", "yaw")]
        # keep list label in sync without rebuilding selection
        i = self.list_widget.currentRow()
        if i >= 0:
            self.list_widget.item(i).setText(f"{c.name}  [{c.ctype}]")
        self.recompute()

    def on_gimbal_changed(self, *_):
        if self._loading:
            return
        self.gimbal = np.array([sb.value() / MM for sb in self.gimbal_spin])
        self.recompute()

    # ------------------------------------------------------------------ #
    #  Compute + render
    # ------------------------------------------------------------------ #
    def recompute(self):
        # Persist FIRST so the autosave reflects the latest edit even if
        # rendering below somehow fails. Compute/render are wrapped so a
        # degenerate component can never take the whole app down.
        self._persist()
        try:
            properties = mass_properties(self.components, self.gimbal)
            self._render(properties["com_m"])
            self.results.setPlainText(format_mass_properties(properties))
        except Exception as exc:
            sys.stderr.write(f"[recompute] error (state preserved): {exc}\n")
            self.results.setPlainText(f"INPUT ERROR\n\n{exc}\n\nCorrect the highlighted component values.")

    def _render(self, com):
        self.plotter.clear()
        self.plotter.add_axes(xlabel="X fwd", ylabel="Y right", zlabel="Z down")
        for c in self.components:
            try:
                mesh = c.make_mesh()
            except Exception:
                continue
            self.plotter.add_mesh(mesh, color=c.color, opacity=0.65,
                                  show_edges=False)

        # scene-relative marker size
        marker_r = 0.012
        if self.components:
            bounds = self.plotter.bounds
            span = max(bounds[1] - bounds[0], bounds[3] - bounds[2],
                       bounds[5] - bounds[4], 1e-3)
            marker_r = 0.02 * span

        if np.any(np.asarray([c.mass() for c in self.components]) > 0):
            self.plotter.add_mesh(pv.Sphere(radius=marker_r, center=tuple(com)),
                                  color="black", name="com")
        # gimbal / reference point
        self.plotter.add_mesh(
            pv.Sphere(radius=marker_r * 0.8, center=tuple(self.gimbal)),
            color="limegreen", name="gimbal")
        self.plotter.render()

    # ------------------------------------------------------------------ #
    #  Save / load
    # ------------------------------------------------------------------ #
    def on_save(self):
        default = os.path.join(os.path.dirname(AUTOSAVE_PATH), "layout.json")
        os.makedirs(os.path.dirname(default), exist_ok=True)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save layout", default, "JSON (*.json)")
        if not path:
            return
        try:
            data = layout_document(self.components, self.gimbal)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            report_path = str(Path(path).with_suffix(".txt"))
            Path(report_path).write_text(
                format_mass_properties(mass_properties(self.components, self.gimbal)) + "\n",
                encoding="utf-8",
            )
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Save failed", str(exc))

    def on_load(self):
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Load layout", "", "JSON (*.json)")
        if not path:
            return
        if not self._load_path(path):
            QtWidgets.QMessageBox.warning(self, "Load failed",
                                          f"Could not read layout from:\n{path}")

    def _load_path(self, path: str) -> bool:
        """Load a layout file into the app. Returns False on any failure."""
        try:
            properties = read_layout(path)
        except Exception as exc:
            sys.stderr.write(f"[load] failed for {path}: {exc}\n")
            return False
        self.components = properties["components"]
        self.gimbal = properties["gimbal_m"]
        self._loading = True
        for j, sb in enumerate(self.gimbal_spin):
            sb.setValue(self.gimbal[j] * MM)
        self._loading = False
        self._select(0 if self.components else -1)
        self.recompute()
        return True


GUI_INSTALL_HINT = (
    "The CoM layout editor needs the Qt/VTK stack, which the rest of the\n"
    "package does not install. From software/prism run:\n"
    "\n"
    "    python -m pip install -e '.[layout]'\n"
    "\n"
    "(PowerShell: python -m pip install -e \".[layout]\")"
)


def gui_available() -> bool:
    """Return True when the Qt/VTK stack needed by the 3D editor is installed."""
    return _HAVE_GUI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--report",
        type=Path,
        metavar="LAYOUT.json",
        help="validate a saved layout and print its mass-properties report without the GUI",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="also write the --report text to this path",
    )
    args = parser.parse_args(argv)

    if args.out is not None and args.report is None:
        parser.error("--out requires --report")
    if args.report is not None:
        report = format_mass_properties(read_layout(args.report))
        print(report)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(report + "\n", encoding="utf-8")
        return 0

    if not _HAVE_GUI:
        sys.stderr.write(f"\nGUI dependencies missing: {_GUI_IMPORT_ERROR}\n\n{GUI_INSTALL_HINT}\n\n")
        return 1
    configure_logging()
    app = QtWidgets.QApplication(sys.argv)
    win = MainWindow()
    win.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())

