"""Right-handed coordinate frames and active local-to-parent placement.

Geometry: nose origin, X aft, Y right, Z up.
Body: same nose origin, X forward, Y right, Z down (not an automatic CG origin).
"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np

GEOMETRY_FRAME = "geometry_aru"
BODY_FRAME = "body_frd"
FRAME_AXES = {
    GEOMETRY_FRAME: {"x": "aft", "y": "right", "z": "up"},
    BODY_FRAME: {"x": "forward", "y": "right", "z": "down"},
}


def _points(value):
    array = np.asarray(value, dtype=float)
    if array.shape != (3,) and not (array.ndim == 2 and array.shape[1] == 3):
        raise ValueError("Expected a point/vector (3,) or an array (N, 3).")
    if not np.all(np.isfinite(array)):
        raise ValueError("Coordinates must be finite.")
    return array


def convert_frame(value, source: str, target: str):
    """Convert points/vectors between named frames sharing the nose origin."""
    if source not in FRAME_AXES or target not in FRAME_AXES:
        raise ValueError("Unknown frame; specify geometry_aru or body_frd.")
    array = _points(value)
    return array.copy() if source == target else array * np.array([-1.0, 1.0, -1.0])


@dataclass(frozen=True)
class RigidTransform:
    """Active local-to-parent transform: parent = R @ local + translation.

    Translation is in meters in the parent frame. Quaternion is unit-length,
    scalar-first (w, x, y, z). Rotations follow the right-hand rule.
    """

    translation_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    quaternion_wxyz: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0)

    def __post_init__(self):
        translation = _points(self.translation_m)
        if translation.shape != (3,):
            raise ValueError("Translation must have shape (3,).")
        quaternion = np.asarray(self.quaternion_wxyz, dtype=float)
        if quaternion.shape != (4,) or not np.all(np.isfinite(quaternion)):
            raise ValueError("Quaternion must contain four finite numbers (w,x,y,z).")
        if not np.isclose(np.linalg.norm(quaternion), 1.0, atol=1e-10, rtol=0):
            raise ValueError("Quaternion must have unit length.")
        object.__setattr__(self, "translation_m", tuple(float(x) for x in translation))
        object.__setattr__(self, "quaternion_wxyz", tuple(float(x) for x in quaternion))

    @property
    def rotation(self):
        w, x, y, z = self.quaternion_wxyz
        return np.array([
            [1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w)],
            [2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w)],
            [2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)],
        ])

    def points_to_parent(self, points):
        return _points(points) @ self.rotation.T + np.array(self.translation_m)

    def points_to_local(self, points):
        return (_points(points) - np.array(self.translation_m)) @ self.rotation

    def vectors_to_parent(self, vectors):
        return _points(vectors) @ self.rotation.T

    def tensor_to_parent(self, tensor):
        """Rotate a symmetric tensor; does not apply a parallel-axis shift."""
        array = np.asarray(tensor, dtype=float)
        if array.shape != (3, 3) or not np.all(np.isfinite(array)) or not np.allclose(array, array.T):
            raise ValueError("Tensor must be a finite symmetric 3x3 matrix.")
        return self.rotation @ array @ self.rotation.T
