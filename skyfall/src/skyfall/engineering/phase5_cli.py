"""CLI boundaries for declared propulsion inputs and reviewed design feedback."""
import json
from pathlib import Path


def parse_json(text):
    """Use the same bounded, duplicate-key-rejecting parser for file and UI input."""
    if len(text.encode('utf-8')) > 2 * 1024 * 1024:
        raise ValueError('JSON input exceeded 2 MiB')
    def unique(pairs):
        document = {}
        for key, value in pairs:
            if key in document:
                raise ValueError('Duplicate JSON key: ' + key)
            document[key] = value
        return document
    return json.loads(text, object_pairs_hook=unique)


def read_json(path):
    path = Path(path)
    if not 0 < path.stat().st_size <= 2 * 1024 * 1024:
        raise ValueError('JSON input must be within 2 MiB')
    with path.open('rb') as stream:
        data = stream.read(2 * 1024 * 1024 + 1)
    if len(data) > 2 * 1024 * 1024:
        raise ValueError('JSON input exceeded 2 MiB')
    return parse_json(data.decode('utf-8-sig'))


def write_new_json(path, document):
    payload = json.dumps(document, indent=2, allow_nan=False) + '\n'
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(payload)

