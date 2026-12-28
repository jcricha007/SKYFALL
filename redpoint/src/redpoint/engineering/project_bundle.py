"""Bounded PRISM archive verification, independent of PRISM/CAD runtimes."""
import hashlib
import json
import stat
from pathlib import PureWindowsPath
from zipfile import ZipFile, BadZipFile
FORMAT = 'prism-project-bundle'
MAX_FILES = 10000
MAX_BYTES = 2 * 1024 ** 3
MAX_FILE_BYTES = 512 * 1024 ** 2
MAX_MANIFEST_BYTES = 4 * 1024 ** 2
_ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, BadZipFile, RuntimeError, NotImplementedError)
def _safe_name(name):
    if not isinstance(name, str) or not name or PureWindowsPath(name).drive:
        raise ValueError('Invalid bundle path')
    parts = name.split('/')
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
    if any(part in {'', '.', '..'} or part.rstrip(' .') != part or
           any(ord(char) < 32 or char in '\\:<>"|?*' for char in part) or
           part.split('.')[0].upper() in reserved for part in parts):
        raise ValueError('Bundle paths must be portable relative file paths')
    return name

def _digest(stream, limit):
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise ValueError('Bundle file exceeds size limit')
        digest.update(chunk)
    return digest.hexdigest()

def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError('Duplicate bundle manifest field')
        fields[key] = value
    return fields

def _verified_manifest(archive):
    infos = archive.infolist()
    if not infos or len(infos) > MAX_FILES + 1 or sum(info.file_size for info in infos) > MAX_BYTES:
        raise ValueError('Bundle exceeds file count or total size limit')
    names = set()
    folded = set()
    for info in infos:
        name = _safe_name(info.filename)
        mode = stat.S_IFMT(info.external_attr >> 16)
        if (name.casefold() in folded or info.is_dir() or mode not in (0, stat.S_IFREG) or
                info.flag_bits & 1 or info.file_size > MAX_FILE_BYTES):
            raise ValueError('Unsupported, duplicate, or oversized bundle member')
        names.add(name)
        folded.add(name.casefold())
    for name in folded:
        if any('/'.join(name.split('/')[:index]) in folded for index in range(1, len(name.split('/')))):
            raise ValueError('Bundle file/directory path collision')
    if 'bundle.json' not in names or archive.getinfo('bundle.json').file_size > MAX_MANIFEST_BYTES:
        raise ValueError('Bundle requires a bounded bundle.json manifest')
    manifest = json.loads(archive.read('bundle.json'), object_pairs_hook=_unique_fields)
    if (not isinstance(manifest, dict) or manifest.get('format') != FORMAT or
            type(manifest.get('format_version')) is not int or manifest['format_version'] != 1 or
            manifest.get('project_file') != 'project.prism' or not isinstance(manifest.get('files'), dict) or
            set(manifest['files']) != names - {'bundle.json'} or 'project.prism' not in manifest['files']):
        raise ValueError('Unsupported or incomplete project bundle manifest')
    for name, checksum in manifest['files'].items():
        if not isinstance(checksum, str) or len(checksum) != 64 or any(char not in '0123456789abcdef' for char in checksum):
            raise ValueError('Invalid bundle checksum')
        with archive.open(name) as stream:
            if _digest(stream, MAX_FILE_BYTES) != checksum:
                raise ValueError('Bundle checksum mismatch: ' + name)
    return manifest

def verify_project_bundle(bundle_path):
    """Verify archive paths, bounds, and bytes; import also validates project assets."""
    try:
        with ZipFile(bundle_path) as archive:
            return _verified_manifest(archive)
    except _ERRORS as exc:
        raise ValueError(f'Invalid project bundle: {exc}') from exc
