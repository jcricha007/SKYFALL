"""Download explicitly pinned upstream Linux SITL files; never execute the download."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import urllib.request


def fetch(output):
    if platform.system()!='Linux' or platform.machine() not in ('x86_64','AMD64'):
        raise RuntimeError('This pin is for Linux x86_64; on Windows use WSL2')
    manifest=json.loads((Path(__file__).parent/'resources/dummy-runtime.json').read_text())
    root=Path(output).resolve();root.mkdir(parents=True,exist_ok=True)
    for item in manifest['files']:
        path=root/item['name']
        if path.exists():
            data=path.read_bytes()
        else:
            with urllib.request.urlopen(item['url'],timeout=60) as response:
                data=response.read(32*1024*1024+1)
        if hashlib.sha256(data).hexdigest()!=item['sha256']:
            raise ValueError(f"Hash mismatch for {path}; file is not executed or overwritten")
        if not path.exists():
            with path.open('xb') as stream:stream.write(data)
        if item['name']=='arduplane':path.chmod(path.stat().st_mode|0o100)
        print(f'Verified {path}')
    return root

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',required=True)
    fetch(parser.parse_args().output)
