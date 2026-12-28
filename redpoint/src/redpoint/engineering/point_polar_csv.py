"""Bounded supplied coefficient CSV authoring for schema-6 through 10 trajectory drafts."""
import argparse
from copy import deepcopy
import csv
import hashlib
import io
import json
from pathlib import Path
import re

from .point_polar import MODEL, MOMENT_MODEL, THREE_AXIS_MODEL
from .six_dof import validate_six_dof_definition

HEADER = ['alpha_deg', 'cl', 'cd']
MOMENT_HEADER = HEADER + ['cm']
THREE_AXIS_HEADER = HEADER + ['cl_roll', 'cm', 'cn_yaw']
MAX_BYTES = 64 * 1024
NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z')


def provider_ids(definition):
    if (not isinstance(definition, dict) or type(definition.get('schema_version')) is not int or
            definition['schema_version'] not in (6, 7, 8, 9, 10) or not isinstance(definition.get('force_providers'), list)):
        raise ValueError('Choose a schema-6 through 10 trajectory draft with an explicit point-polar provider')
    allowed = ((MODEL,) if definition['schema_version'] == 6 else
               (MODEL, MOMENT_MODEL) if definition['schema_version'] == 7 else
               (MODEL, MOMENT_MODEL, THREE_AXIS_MODEL))
    return [p['id'] for p in definition['force_providers']
            if isinstance(p, dict) and p.get('model') in allowed and isinstance(p.get('id'), str)]


def _provider(definition, identifier):
    ids = provider_ids(definition)
    if not isinstance(identifier, str) or ids.count(identifier) != 1:
        raise ValueError('Choose exactly one existing point-polar provider id')
    return next(p for p in definition['force_providers'] if isinstance(p, dict) and p.get('model') in (MODEL, MOMENT_MODEL, THREE_AXIS_MODEL) and p.get('id') == identifier)


def _header(provider):
    return (THREE_AXIS_HEADER if provider['model'] == THREE_AXIS_MODEL else
            MOMENT_HEADER if provider['model'] == MOMENT_MODEL else HEADER)


def import_polar_csv(definition, identifier, data):
    """Return a validated detached draft; never mutate input or infer confirmation."""
    provider = _provider(definition, identifier)
    header = _header(provider)
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES or b'\0' in data:
        raise ValueError('Polar CSV must be nonempty UTF-8 data at most 64 KiB, without NUL')
    try:
        text = data.decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text, newline=''), strict=True))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError('Polar CSV must be well-formed UTF-8') from exc
    if not rows or rows[0] != header:
        raise ValueError('Polar CSV requires exact columns: '+','.join(header))
    if not 2 <= len(rows)-1 <= 64:
        raise ValueError('Polar CSV requires 2–64 coefficient rows')
    columns = [[] for _ in header]
    for index, row in enumerate(rows[1:], 2):
        if len(row) != len(header) or any(NUMBER.fullmatch(value.strip()) is None for value in row):
            raise ValueError(f'Polar CSV row {index} requires {len(header)} finite decimal numbers')
        for column, value in zip(columns, row):
            column.append(float(value))
    updated = deepcopy(definition); provider = _provider(updated, identifier)
    provider.update(dict(zip(header, columns)))
    provider['source'] = 'Supplied coefficient CSV sha256:'+hashlib.sha256(data).hexdigest()+'; engineering validity not assessed'
    # The imported table must cover the initial state and preserve all other
    # valid force/air/controller declarations before replacing the editor.
    return validate_six_dof_definition(updated)


def read_polar_csv(definition, identifier, path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('Choose an ordinary polar CSV file at most 64 KiB')
    with path.open('rb') as stream:
        data = stream.read(MAX_BYTES+1)
    return import_polar_csv(definition, identifier, data)


def export_polar_csv(definition, identifier):
    validated = validate_six_dof_definition(definition)
    provider = _provider(validated, identifier)
    header = _header(provider)
    stream = io.StringIO(newline=''); writer = csv.writer(stream, lineterminator='\n')
    writer.writerow(header)
    writer.writerows(zip(*(provider[key] for key in header)))
    return stream.getvalue()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    for mode in ('import', 'export'):
        item = sub.add_parser(mode)
        item.add_argument('--definition', required=True, type=Path)
        item.add_argument('--provider', required=True)
        item.add_argument('--output', required=True, type=Path)
        if mode == 'import': item.add_argument('--csv', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        from .phase5_cli import read_json, write_new_json
        from .transaction_paths import require_new_paths
        require_new_paths(args.output)
        definition = read_json(args.definition)
        if args.mode == 'import':
            updated = read_polar_csv(definition, args.provider, args.csv)
            write_new_json(args.output, updated)
        else:
            payload = export_polar_csv(definition, args.provider)
            with args.output.open('x', encoding='utf-8', newline='') as stream:
                stream.write(payload)
        print(json.dumps({'status': 'passed', 'output': str(args.output), 'review_required': True}))
        return 0
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        print(json.dumps({'status': 'failed', 'error': str(exc)}))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
