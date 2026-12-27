"""Rebuild the reviewed official-art snapshot from a local cache keyed by source SHA-256.

Each input file in CACHE must be named by the sha256 in sources/official-art.json.
Subsequent announcement imports use arkpedia-data's staged-art workflow.
Follow with scripts/add_local_assets.py to register new files in the manifest.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def prepare(cache, path, source):
    target = ROOT / path
    if not target.resolve().is_relative_to(ROOT / 'content-art'):
        raise ValueError(path)
    data = (cache / source['sha256']).read_bytes()
    if sha256(data).hexdigest() != source['sha256']:
        raise ValueError(source['url'])
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(BytesIO(data)) as image:
        image.load()
        if target.suffix != '.webp':
            # Preserve full-size gallery originals and the furniture silhouette.
            target.write_bytes(data)
            return
        preview = path.endswith('-thumb.webp')
        image.thumbnail((680, 900) if preview else (2000, 8192), Image.Resampling.LANCZOS)
        image.save(target, quality=82 if preview else 86, method=4)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cache', type=Path)
    cache = parser.parse_args().cache
    sources = json.loads((ROOT / 'sources/official-art.json').read_text())
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda path: prepare(cache, path, sources[path]), sources))
