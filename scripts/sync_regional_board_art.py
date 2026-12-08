#!/usr/bin/env python3
"""Copy JP's and KR's own event and banner key art into this repository.

arkpedia-data's regional schedule (source/data/regional-schedules.json, data/ from its importer
folder) records, for each JP and
KR event and banner window, the key art those servers' notice boards and official sites show:
an address on the server's own host and the SHA-1 of the picture there
(importer/scripts/sync/regional-board.mjs). The site shows a reader of Japanese or Korean that
art, and must not load it from Yostar's hosts, which also drop it once the board moves on. So
each picture is copied here, and the content release carries this repository into the site's
storage like every other image.

A copy is named by the picture's SHA-1: regional-board-art/<server>/<sha1>.webp. A name is never
reused for another picture, so a copy is never replaced and never needs deleting; the data
points a window at it once the asset index has it.

The picture is the one at the board's own address, on the server's own host; its bytes cannot
prove more. The hosts sit behind Cloudflare, which serves one file in several encodings over time
(a KR banner came as 1,465,948 bytes matching neither the SHA-1 the poller recorded nor the MD5
its name carries; a JP one as 2,958,034 and then 2,572,352). So a copy is named by the recorded
SHA-1, the key the data has, and keeps the hashes of what was downloaded in
sources/regional-board-art.json. A download that is not a readable picture is skipped. So is one the host does not serve right now: the next import tries again. Neither
fails the run, since a server's host being down must not hold back the rest of the import.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.parse
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SERVERS = ('jp', 'kr')
FOLDER = 'regional-board-art'
UA = 'Arkpedia-assets/1.0 (+https://arkpedia.net)'
# The hosts the boards and official sites serve their pictures from (regional-board.mjs).
HOSTS = re.compile(r'(?:^|\.)(?:yo-star\.com|arknights\.kr|arknights\.jp)$')
WIDTH = 1024  # the width Global's key art is kept at (sync_global_banner_art.py)


def fetch(url):
    return subprocess.check_output(['curl', '--fail', '--silent', '--show-error', '--location',
        '--retry', '3', '--max-time', '90', '--user-agent', UA, url])


def target(server, sha1):
    return f'{FOLDER}/{server}/{sha1}.webp'


def jobs(schedules):
    """Each JP and KR picture once: (server, subject, url, sha1, path)."""
    seen = set()
    for server in SERVERS:
        schedule = (schedules.get('servers') or {}).get(server) or {}
        for kind in ('events', 'banners'):
            for name, window in sorted((schedule.get(kind) or {}).items()):
                art = (window or {}).get('art') or {}
                url, sha1 = art.get('url'), (art.get('sha1') or '').lower()
                if not url or not re.fullmatch(r'[0-9a-f]{40}', sha1):
                    continue
                parsed = urllib.parse.urlparse(url)
                if parsed.scheme != 'https' or not HOSTS.search(parsed.hostname or ''):
                    raise ValueError(f'{server} {name}: art is not on the server\'s own host: {url}')
                if (server, sha1) in seen:
                    continue
                seen.add((server, sha1))
                yield server, name, url, sha1, target(server, sha1)


def encode(content):
    with Image.open(io.BytesIO(content)) as source:
        source.load()
        if not 0 < source.width <= 16384 or not 0 < source.height <= 16384:
            raise ValueError('invalid image dimensions')
        image = source.convert('RGB')
    if image.width > WIDTH:
        image = image.resize((WIDTH, round(image.height * WIDTH / image.width)), Image.Resampling.LANCZOS)
    encoded = io.BytesIO()
    image.save(encoded, 'WEBP', quality=85)
    return encoded.getvalue(), image.width, image.height


def sync(data_root, fetcher=fetch, stage=True):
    # The data repository's root (source/data/) or its importer folder (data/, a link to it).
    found = [at for at in (data_root / 'data/regional-schedules.json', data_root / 'source/data/regional-schedules.json') if at.exists()]
    if not found:
        raise FileNotFoundError(f'No regional schedule under {data_root}')
    schedules = json.loads(found[0].read_text())
    sources_path = ROOT / 'sources/regional-board-art.json'
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else {}
    manifest_path = ROOT / 'asset-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    added, skipped = [], []
    for server, name, url, sha1, path in jobs(schedules):
        if path in manifest['files']:
            continue
        try:
            content = fetcher(url)
        except subprocess.CalledProcessError as error:
            skipped.append(f'{server} {name}: the host did not serve it ({error.returncode})')
            continue
        try:
            webp, width, height = encode(content)
        except (OSError, ValueError) as error:
            skipped.append(f'{server} {name}: not a readable picture ({error})')
            continue
        file = ROOT / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(webp)
        manifest['files'][path] = {'bytes': len(webp), 'sha256': hashlib.sha256(webp).hexdigest(), 'width': width, 'height': height}
        sources[path] = {'server': server, 'subject': name, 'url': url, 'sha1': sha1,
            'downloaded': {'sha1': hashlib.sha1(content).hexdigest(), 'bytes': len(content)}}
        added.append(path)
        print(f'Copied {server}: {name}')
    if added:
        sources_path.parent.mkdir(parents=True, exist_ok=True)
        sources_path.write_text(json.dumps(dict(sorted(sources.items())), ensure_ascii=False, indent=2) + '\n')
        manifest['files'] = dict(sorted(manifest['files'].items()))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')) + '\n')
        if stage:
            subprocess.run(['git', 'add', '--sparse', '--', 'asset-manifest.json', str(sources_path.relative_to(ROOT)), *added], cwd=ROOT, check=True)
    return added, skipped


def main():
    added, skipped = sync(Path(os.environ['ARKPEDIA_DATA_ROOT']))
    report = f'Copied {len(added)} JP/KR event and banner pictures; {len(skipped)} left for the next import.'
    print(report)
    for line in skipped:
        print(f'Not copied (retried next import): {line}', file=sys.stderr)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(report + '\n' + ''.join(f'- Not copied: {line}\n' for line in skipped))


if __name__ == '__main__':
    main()
