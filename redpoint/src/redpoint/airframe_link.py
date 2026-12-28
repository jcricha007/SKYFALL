"""Load only a matching HELIX STEP / display mesh pair, off the Tk thread."""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import queue
import threading

import numpy as np

from .aircraft_definition import digest
from .producer_inputs import decode, read


@dataclass(frozen=True)
class Airframe:
    step: Path
    step_hash: str
    mesh_hash: str
    binary: bytes
    triangles: np.ndarray


def load_pair(path, project):
    step = Path(path)
    mesh = step.with_suffix('.stl')
    manifest = step.with_suffix('.visual.json')
    if step.name != 'aircraft.step' or any(
            p.is_symlink() or not p.is_file() for p in (step, mesh, manifest)):
        raise ValueError('Missing HELIX STEP or display files')
    info = decode(read(manifest, 4096))
    raw = read(mesh, 32 * 1024**2)
    mesh_hash = hashlib.sha256(raw).hexdigest()
    step_hash = hashlib.sha256(read(step, 224 * 1024**2)).hexdigest()
    if info != dict(version=1, units='mm', frame='geometry_aru', project=digest(project),
                    step=step_hash, mesh=mesh_hash):
        raise ValueError('HELIX files do not match the shared project and revision')
    count = int.from_bytes(raw[80:84], 'little')
    if not count or len(raw) != 84 + count * 50:
        raise ValueError('Invalid binary STL triangle count')
    dtype = np.dtype([('normal', '<f4', 3), ('points', '<f4', (3, 3)), ('attribute', '<u2')])
    data = np.frombuffer(raw, dtype=dtype, count=count, offset=84)
    triangles = data['points']
    if (not np.isfinite(data['normal']).all() or not np.isfinite(triangles).all()
            or np.abs(triangles).max() > 1e8 or not np.ptp(triangles, axis=(0, 1)).any()):
        raise ValueError('Invalid display mesh coordinates')
    return Airframe(step, step_hash, mesh_hash, raw, triangles)


def _load(outbox, generation, step, project):
    try:
        outbox.put((generation, load_pair(step, project), ''))
    except Exception as exc:
        outbox.put((generation, None, str(exc)))


class AirframeLink:
    """Only the latest geometry request can publish into the active workbench."""

    def __init__(self):
        self.document = self.asset = None
        self.generation = 0
        self.results = queue.Queue()
        self.status = 'Import a HELIX aircraft or receive a design from the host.'
        self.changed = lambda: None
        self.failed = lambda error: None

    def receive(self, document, geometry=None):
        previous = self.document
        self.document = document
        if geometry or not previous or previous['domains']['geometry'] != document['domains']['geometry']:
            self.generation += 1
            self.asset = None
            self.status = 'Waiting for HELIX geometry. Open HELIX or resume updates if paused.'
        if geometry:
            self.status = 'Checking the STEP and display mesh…'
            threading.Thread(target=_load, args=(self.results, self.generation, geometry,
                                                document['project']), daemon=True).start()
        self.changed()

    def clear(self):
        self.generation += 1
        self.asset = self.document = None
        self.status = 'Choose a HELIX design to load an airframe.'
        self.changed()

    def poll(self):
        while True:
            try:
                generation, asset, error = self.results.get_nowait()
            except queue.Empty:
                return
            if generation == self.generation:
                self.asset = asset
                self.status = error or f'{len(asset.triangles):,} triangles   /   mm'
                if error:
                    self.failed(error)
                    self.status += ' Resume shared updates to rebuild.'
                self.changed()
