#!/usr/bin/env python3
"""Incrementally sync missing Arknights: Endfield tier-list image assets.

Reads `endfield-tier-list.json` from `arkpedia-data`, skips any target already
indexed in `asset-manifest.json` (preserving curated assets; pass `--refresh-wiki`
to also refresh wiki-backed files whose `wikiSha1` changed upstream), fetches
missing media from `555me/EndfieldAssets` or `endfield.wiki.gg`, converts to WebP,
and updates `sources/endfield-assets.json` and `asset-manifest.json`.
"""
import argparse
import hashlib
import io
import json
import os
import re
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import certifi
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ENDFIELD_REPO = '555me/EndfieldAssets'
ENDFIELD_BRANCH = 'main'
SPRITES_BASE = 'assets/beyond/dynamicassets/gameplay/ui/sprites'
CHARICON_DIR = f'{SPRITES_BASE}/charicon'
MONSTERICONBIG_DIR = f'{SPRITES_BASE}/monstericonbig'
LOADING_DIR = f'{SPRITES_BASE}/loading'
WIKI_API = 'https://endfield.wiki.gg/api.php'
UA = 'Arkpedia-assets/1.0 (+https://arkpedia.net)'
SSL = ssl.create_default_context(cafile=certifi.where())

CATEGORY_MAP = (
    ('operators', 'operators'),
    ('bosses', 'bosses'),
    ('maps', 'maps'),
    ('stories', 'stories'),
    ('patches', 'patches'),
    ('characterStories', 'character-stories'),
    ('gamemodes', 'gamemodes'),
)
ENDFIELD_ASSETS_CATEGORIES = {'operators', 'bosses', 'maps', 'stories'}
WIDESCREEN_CATEGORIES = {'maps', 'stories', 'patches', 'gamemodes'}
ICON_MAX_SIZE = 256
WIDESCREEN_MAX_WIDTH = 1200
CHAR_STORY_SIZE = (900, 352)


def normalize_target(image_path):
    """Return a safe relative `endfield/...` target path for an entry's `image` field."""
    if not isinstance(image_path, str) or not image_path.strip():
        raise ValueError(f'Missing Endfield image path: {image_path!r}')
    target = image_path.strip()
    if target.startswith('https://raw.githubusercontent.com/arkpedia/arkpedia-image-assets/'):
        parsed = urllib.parse.urlparse(target)
        parts = parsed.path.split('/', 4)
        if len(parts) != 5 or not re.fullmatch(r'[a-f0-9]{40}', parts[3]):
            raise ValueError(f'Unpinned external artwork: {target}')
        target = urllib.parse.unquote(parts[4])
    target = target.lstrip('/')
    parts = Path(target).parts
    if (
        not target.startswith('endfield/')
        or Path(target).is_absolute()
        or '..' in parts
        or '.' in parts
        or not target.endswith('.webp')
    ):
        raise ValueError(f'Unexpected Endfield asset path: {target}')
    return target


def strip_version_prefix(text):
    """Remove a leading patch version prefix like '1.7 ' or '1.7 — '."""
    return re.sub(r'^\d+\.\d+(?:\s*[—–-]\s*|\s+)', '', (text or '').strip()).strip()


def build_map_lookup(data):
    """Map lowercased map names (and in-game names) to their game map ID."""
    lookup = {}
    for item in data.get('maps', []):
        map_id = item.get('id')
        if not map_id:
            continue
        for key in (item.get('name'), item.get('inGameName')):
            if isinstance(key, str) and key.strip():
                lookup.setdefault(key.strip().casefold(), map_id)
    return lookup


def collect_entries(data):
    """Collect deduplicated Endfield entries across all tier-list categories."""
    entries = []
    seen = set()
    for data_key, category in CATEGORY_MAP:
        for item in data.get(data_key, []):
            image = item.get('image')
            if not image:
                continue
            target = normalize_target(image)
            if target in seen:
                continue
            seen.add(target)
            entries.append({
                'category': category,
                'target': target,
                'item': item,
            })
    return entries


def operator_asset_candidates(item):
    """Candidate paths in 555me/EndfieldAssets for an operator icon."""
    op_id = (item.get('id') or '').strip()
    if not op_id:
        return []
    return [f'{CHARICON_DIR}/icon_{op_id}.png']


def boss_asset_candidates(item, available_files=None):
    """Candidate paths in 555me/EndfieldAssets for a boss icon."""
    boss_id = (item.get('id') or '').strip()
    if not boss_id:
        return []
    candidates = [
        f'{MONSTERICONBIG_DIR}/{boss_id}.png',
        f'{MONSTERICONBIG_DIR}/monster_icon_{boss_id}_big.png',
    ]
    if available_files:
        needle = boss_id.casefold()
        for name in sorted(available_files):
            if name.endswith('.png') and needle in Path(name).stem.casefold():
                path = f'{MONSTERICONBIG_DIR}/{name}'
                if path not in candidates:
                    candidates.append(path)
    return candidates


def map_asset_candidates(item, available_files=None):
    """Candidate paths in 555me/EndfieldAssets for a map loading background."""
    map_id = (item.get('id') or '').strip()
    if not map_id:
        return []
    candidates = [
        f'{LOADING_DIR}/bg_loading_{map_id}_1.png',
        f'{LOADING_DIR}/bg_loading_{map_id}.png',
    ]
    if available_files:
        prefix = f'bg_loading_{map_id}_'.casefold()
        for name in sorted(available_files):
            if name.endswith('.png') and name.casefold().startswith(prefix):
                path = f'{LOADING_DIR}/{name}'
                if path not in candidates:
                    candidates.append(path)
    return candidates


def map_wiki_titles(item):
    """Candidate endfield.wiki.gg File titles for a map background fallback."""
    names = []
    for key in ('name', 'inGameName'):
        val = (item.get(key) or '').strip()
        if val and val not in names:
            names.append(val)
    titles = []
    for name in names:
        titles.extend([
            f'File:{name}.png',
            f'File:{name} loading.png',
            f'File:{name} banner.png',
        ])
    return list(dict.fromkeys(titles))


def story_asset_candidates(item, map_lookup, available_files=None):
    """Candidate paths in 555me/EndfieldAssets for a story arc background."""
    map_ids = []
    if item.get('mapId'):
        map_ids.append(item['mapId'].strip())
    stripped = strip_version_prefix(item.get('name', ''))
    if stripped:
        direct = map_lookup.get(stripped.casefold())
        if direct:
            map_ids.append(direct)
        for part in re.split(r'\s*[&/]\s*', stripped):
            part_id = map_lookup.get(part.strip().casefold())
            if part_id and part_id not in map_ids:
                map_ids.append(part_id)
    candidates = []
    for map_id in map_ids:
        candidates.extend([
            f'{LOADING_DIR}/bg_loading_{map_id}_1.png',
            f'{LOADING_DIR}/bg_loading_{map_id}_2.png',
        ])
        if available_files:
            prefix = f'bg_loading_{map_id}_'.casefold()
            for name in sorted(available_files):
                if name.endswith('.png') and name.casefold().startswith(prefix):
                    candidates.append(f'{LOADING_DIR}/{name}')
    story_id = (item.get('id') or '').strip()
    if story_id:
        candidates.append(f'{LOADING_DIR}/bg_loading_{story_id}_1.png')
    return list(dict.fromkeys(candidates))


def story_wiki_titles(item):
    """Candidate endfield.wiki.gg File titles for a story arc fallback."""
    name = (item.get('name') or '').strip()
    stripped = strip_version_prefix(name)
    titles = []
    for base in (stripped, name):
        if base:
            titles.extend([
                f'File:{base}.png',
                f'File:{base} banner.png',
                f'File:{base} Banner.png',
            ])
    return list(dict.fromkeys(titles))


def patch_wiki_titles(item):
    """Candidate endfield.wiki.gg File titles for a patch version banner."""
    title = (item.get('title') or '').strip() or strip_version_prefix(item.get('name', ''))
    if not title:
        return []
    return list(dict.fromkeys([
        f'File:{title} version.png',
        f'File:{title} Version.png',
        f'File:{title} banner.png',
    ]))


def character_story_wiki_titles(item):
    """Candidate endfield.wiki.gg File titles for a character story banner."""
    name = (item.get('name') or '').strip()
    if not name:
        return []
    return list(dict.fromkeys([
        f'File:{name} Banner.png',
        f'File:{name} banner.png',
    ]))


def gamemode_wiki_titles(item):
    """Candidate endfield.wiki.gg File titles for a gamemode banner."""
    name = (item.get('name') or '').strip()
    if not name:
        return []
    return list(dict.fromkeys([
        f'File:{name} banner.png',
        f'File:{name} Banner.png',
        f'File:{name} event big.png',
        f'File:{name}.png',
    ]))


def convert_image(raw_bytes, category):
    """Decode raw PNG/image bytes and convert to category-appropriate WebP.

    Returns `(webp_bytes, (orig_width, orig_height), (out_width, out_height))`.
    """
    with Image.open(io.BytesIO(raw_bytes)) as source:
        source.load()
        orig_size = (source.width, source.height)
        if not 0 < source.width <= 16384 or not 0 < source.height <= 16384:
            raise ValueError(f'Invalid image dimensions: {orig_size}')
        if category in ('operators', 'bosses'):
            image = source.convert('RGBA')
            image.thumbnail((ICON_MAX_SIZE, ICON_MAX_SIZE), Image.Resampling.LANCZOS)
            quality = 90
        elif category == 'character-stories':
            image = source.convert('RGBA')
            if image.size != CHAR_STORY_SIZE:
                image = image.resize(CHAR_STORY_SIZE, Image.Resampling.LANCZOS)
            quality = 85
        elif category in WIDESCREEN_CATEGORIES:
            has_alpha = source.mode in ('RGBA', 'LA', 'PA') or 'transparency' in source.info
            image = source.convert('RGBA' if has_alpha else 'RGB')
            if image.width > WIDESCREEN_MAX_WIDTH:
                new_height = round(image.height * WIDESCREEN_MAX_WIDTH / image.width)
                image = image.resize((WIDESCREEN_MAX_WIDTH, new_height), Image.Resampling.LANCZOS)
            quality = 85
        else:
            raise ValueError(f'Unknown Endfield asset category: {category}')
        out = io.BytesIO()
        image.save(out, 'WEBP', quality=quality, method=4)
        return out.getvalue(), orig_size, image.size


def github_api(path):
    headers = {'User-Agent': UA, 'Accept': 'application/vnd.github+json'}
    token = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if token:
        headers['Authorization'] = f'Bearer {token}'
    request = urllib.request.Request(f'https://api.github.com/{path}', headers=headers)
    with urllib.request.urlopen(request, context=SSL, timeout=120) as response:
        return json.load(response)


def fetch_url_curl(url):
    return subprocess.check_output([
        'curl', '--fail', '--silent', '--show-error', '--location',
        '--retry', '3', '--max-time', '90', '--user-agent', UA, url,
    ])


def wiki_image_info(titles, fetcher=fetch_url_curl):
    """Query endfield.wiki.gg MediaWiki API for the first existing File title."""
    if not titles:
        return None
    query = urllib.parse.urlencode({
        'action': 'query',
        'prop': 'imageinfo',
        'iiprop': 'url|sha1',
        'redirects': 1,
        'format': 'json',
        'titles': '|'.join(titles),
    })
    data = json.loads(fetcher(f'{WIKI_API}?{query}'))
    if 'error' in data:
        raise ValueError(data['error'])
    pages = data.get('query', {}).get('pages', {})
    found = {
        page['title']: page['imageinfo'][0]
        for page in pages.values()
        if page.get('imageinfo')
    }
    normalized = {row['from']: row['to'] for row in data.get('query', {}).get('normalized', [])}
    redirects = {row['from']: row['to'] for row in data.get('query', {}).get('redirects', [])}

    def resolve(title):
        step = normalized.get(title, title)
        return redirects.get(step, step)

    for title in titles:
        resolved = resolve(title)
        if resolved in found:
            return title, found[resolved]
    return None


class EndfieldAssetsClient:
    """Lazy GitHub client for 555me/EndfieldAssets (only queries API when needed)."""

    def __init__(self, repo=ENDFIELD_REPO, branch=ENDFIELD_BRANCH):
        self.repo = repo
        self.branch = branch
        self._commit = None
        self._dir_cache = {}

    @property
    def commit(self):
        if self._commit is None:
            sha = github_api(f'repos/{self.repo}/branches/{self.branch}')['commit']['sha']
            if not re.fullmatch(r'[a-f0-9]{40}', sha):
                raise ValueError(f'Unpinned {self.repo} commit: {sha!r}')
            self._commit = sha
        return self._commit

    def list_dir(self, directory):
        if directory not in self._dir_cache:
            quoted = urllib.parse.quote(directory, safe='/')
            listing = github_api(f'repos/{self.repo}/contents/{quoted}?ref={self.commit}')
            self._dir_cache[directory] = {
                entry['name']
                for entry in listing
                if isinstance(entry, dict) and entry.get('type') == 'file'
            }
        return self._dir_cache[directory]

    def fetch_first(self, candidate_paths):
        """Return `(path, commit, raw_bytes)` for the first candidate that exists, else None."""
        commit = self.commit
        for rel_path in candidate_paths:
            directory, filename = rel_path.rsplit('/', 1)
            available = self.list_dir(directory)
            if filename not in available:
                continue
            url = f'https://raw.githubusercontent.com/{self.repo}/{commit}/{urllib.parse.quote(rel_path, safe="/")}'
            request = urllib.request.Request(url, headers={'User-Agent': UA})
            try:
                with urllib.request.urlopen(request, context=SSL, timeout=120) as response:
                    return rel_path, commit, response.read()
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
        return None


def resolve_missing_asset(entry, map_lookup, gh_client, wiki_info_fn=wiki_image_info, wiki_fetch_fn=fetch_url_curl):
    """Fetch raw source bytes and build provenance metadata for a missing entry.

    Returns `(raw_bytes, provenance_dict)` or `None` if no upstream file exists yet.
    """
    category = entry['category']
    item = entry['item']

    if category == 'operators':
        hit = gh_client.fetch_first(operator_asset_candidates(item))
        if hit:
            rel_path, commit, raw = hit
            return raw, {
                'source': f'https://github.com/{gh_client.repo}/blob/{commit[:10]}/{rel_path}',
                'sha256': hashlib.sha256(raw).hexdigest(),
                '_label': gh_client.repo,
            }
        return None

    if category == 'bosses':
        available = gh_client.list_dir(MONSTERICONBIG_DIR)
        hit = gh_client.fetch_first(boss_asset_candidates(item, available))
        if hit:
            rel_path, commit, raw = hit
            return raw, {
                'source': f'https://github.com/{gh_client.repo}/blob/{commit[:10]}/{rel_path}',
                'sha256': hashlib.sha256(raw).hexdigest(),
                '_label': gh_client.repo,
            }
        return None

    if category in ('maps', 'stories'):
        available = gh_client.list_dir(LOADING_DIR)
        gh_candidates = (
            map_asset_candidates(item, available)
            if category == 'maps'
            else story_asset_candidates(item, map_lookup, available)
        )
        hit = gh_client.fetch_first(gh_candidates)
        if hit:
            rel_path, commit, raw = hit
            return raw, {
                'source': f'https://github.com/{gh_client.repo}/blob/{commit[:10]}/{rel_path}',
                'sha256': hashlib.sha256(raw).hexdigest(),
                '_label': gh_client.repo,
            }
        wiki_titles = map_wiki_titles(item) if category == 'maps' else story_wiki_titles(item)
        wiki_hit = wiki_info_fn(wiki_titles)
        if wiki_hit:
            title, info = wiki_hit
            raw = wiki_fetch_fn(info['url'])
            return raw, {
                'title': title,
                'url': info['url'],
                'wikiSha1': info['sha1'],
                'sha256': hashlib.sha256(raw).hexdigest(),
                '_label': 'endfield.wiki.gg',
            }
        return None

    if category == 'patches':
        wiki_titles = patch_wiki_titles(item)
    elif category == 'character-stories':
        wiki_titles = character_story_wiki_titles(item)
    elif category == 'gamemodes':
        wiki_titles = gamemode_wiki_titles(item)
    else:
        raise ValueError(f'Unsupported Endfield category: {category}')

    wiki_hit = wiki_info_fn(wiki_titles)
    if not wiki_hit:
        return None
    title, info = wiki_hit
    raw = wiki_fetch_fn(info['url'])
    return raw, {
        'title': title,
        'url': info['url'],
        'wikiSha1': info['sha1'],
        'sha256': hashlib.sha256(raw).hexdigest(),
        '_label': 'endfield.wiki.gg',
    }


def default_data_file(root):
    if os.environ.get('ARKPEDIA_DATA_ROOT'):
        return Path(os.environ['ARKPEDIA_DATA_ROOT']) / 'source' / 'data' / 'endfield-tier-list.json'
    return root.parent / 'arkpedia-data' / 'source' / 'data' / 'endfield-tier-list.json'


def sync_endfield_assets(
    data_file,
    root=ROOT,
    dry_run=False,
    refresh_wiki=False,
    stage=False,
    gh_client=None,
    wiki_info_fn=wiki_image_info,
    wiki_fetch_fn=fetch_url_curl,
):
    """Run the incremental Endfield asset sync and return a structured result dict."""
    root = Path(root)
    data = json.loads(Path(data_file).read_text())
    manifest_path = root / 'asset-manifest.json'
    sources_path = root / 'sources' / 'endfield-assets.json'

    manifest = json.loads(manifest_path.read_text())
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else {}

    entries = collect_entries(data)
    map_lookup = build_map_lookup(data)
    gh_client = gh_client or EndfieldAssetsClient()

    missing = []
    wiki_refresh_candidates = []
    skipped = []

    for entry in entries:
        target = entry['target']
        if target in manifest['files']:
            prov = sources.get(target, {})
            if refresh_wiki and prov.get('title') and prov.get('wikiSha1'):
                wiki_refresh_candidates.append((entry, prov))
            else:
                skipped.append(target)
        else:
            missing.append(entry)

    updated = []
    waiting = []

    if dry_run:
        return {
            'total': len(entries),
            'skipped': skipped,
            'missing': [e['target'] for e in missing],
            'refresh_candidates': [e['target'] for e, _ in wiki_refresh_candidates],
            'updated': [],
            'waiting': [],
        }

    for entry in missing:
        target = entry['target']
        resolved = resolve_missing_asset(
            entry,
            map_lookup,
            gh_client,
            wiki_info_fn=wiki_info_fn,
            wiki_fetch_fn=wiki_fetch_fn,
        )
        if not resolved:
            waiting.append(target)
            continue
        raw_bytes, prov = resolved
        label = prov.pop('_label')
        webp_bytes, (orig_w, orig_h), (out_w, out_h) = convert_image(raw_bytes, entry['category'])
        prov['processing'] = f'{label} ({orig_w}x{orig_h}) -> {out_w}x{out_h} WebP'

        out_path = root / target
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(webp_bytes)

        manifest['files'][target] = {
            'bytes': len(webp_bytes),
            'sha256': hashlib.sha256(webp_bytes).hexdigest(),
            'width': out_w,
            'height': out_h,
        }
        sources[target] = prov
        updated.append(target)

    for entry, prov in wiki_refresh_candidates:
        target = entry['target']
        wiki_hit = wiki_info_fn([prov['title']])
        if not wiki_hit:
            skipped.append(target)
            continue
        title, info = wiki_hit
        if info.get('sha1') == prov.get('wikiSha1'):
            skipped.append(target)
            continue
        raw_bytes = wiki_fetch_fn(info['url'])
        webp_bytes, (orig_w, orig_h), (out_w, out_h) = convert_image(raw_bytes, entry['category'])
        out_path = root / target
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(webp_bytes)

        manifest['files'][target] = {
            'bytes': len(webp_bytes),
            'sha256': hashlib.sha256(webp_bytes).hexdigest(),
            'width': out_w,
            'height': out_h,
        }
        sources[target] = {
            'title': title,
            'url': info['url'],
            'wikiSha1': info['sha1'],
            'sha256': hashlib.sha256(raw_bytes).hexdigest(),
            'processing': f'endfield.wiki.gg ({orig_w}x{orig_h}) -> {out_w}x{out_h} WebP',
        }
        updated.append(target)

    if updated:
        sources_path.parent.mkdir(parents=True, exist_ok=True)
        sources_path.write_text(json.dumps(dict(sorted(sources.items())), ensure_ascii=False, indent=2) + '\n')
        manifest['files'] = dict(sorted(manifest['files'].items()))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')) + '\n')
        if stage:
            subprocess.run(
                ['git', 'add', '--sparse', '--', 'asset-manifest.json', 'sources/endfield-assets.json', 'endfield'],
                cwd=root,
                check=True,
            )

    return {
        'total': len(entries),
        'skipped': skipped,
        'missing': [e['target'] for e in missing],
        'refresh_candidates': [e['target'] for e, _ in wiki_refresh_candidates],
        'updated': updated,
        'waiting': waiting,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description='Incrementally sync missing Endfield tier-list assets.')
    parser.add_argument('--data-file', type=Path, help='Path to arkpedia-data/source/data/endfield-tier-list.json')
    parser.add_argument('--root', type=Path, default=ROOT, help='Path to arkpedia-image-assets repository root')
    parser.add_argument('--dry-run', action='store_true', help='Report missing assets without fetching or writing files')
    parser.add_argument('--refresh-wiki', action='store_true', help='Also refresh wiki-backed assets whose wikiSha1 changed')
    parser.add_argument('--stage', action='store_true', help='Stage updated manifest, provenance, and endfield/ assets with git add --sparse')
    args = parser.parse_args(argv)

    data_file = args.data_file or default_data_file(args.root)
    if not data_file.exists():
        raise FileNotFoundError(f'Endfield tier-list data file not found: {data_file}')

    result = sync_endfield_assets(
        data_file=data_file,
        root=args.root,
        dry_run=args.dry_run,
        refresh_wiki=args.refresh_wiki,
        stage=args.stage,
    )

    if args.dry_run:
        report = (
            f"Endfield assets dry-run: {result['total']} entries checked, "
            f"{len(result['skipped'])} already indexed, "
            f"{len(result['missing'])} missing"
            + (f", {len(result['refresh_candidates'])} wiki refresh checks" if args.refresh_wiki else '')
            + '.'
        )
        print(report)
        for target in result['missing']:
            print(f'Missing (would fetch): {target}')
        return

    report = (
        f"Endfield assets sync: {len(result['updated'])} updated, "
        f"{len(result['skipped'])} already indexed, "
        f"{len(result['waiting'])} awaiting upstream art "
        f"({result['total']} total entries)."
    )
    print(report)
    for target in result['updated']:
        print(f'Updated: {target}')
    for target in result['waiting']:
        print(f'Awaiting upstream art (retried next run): {target}')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as summary:
            summary.write(report + '\n')
            for target in result['updated']:
                summary.write(f'- Updated: `{target}`\n')
            for target in result['waiting']:
                summary.write(f'- Awaiting upstream art: `{target}`\n')


if __name__ == '__main__':
    main()
