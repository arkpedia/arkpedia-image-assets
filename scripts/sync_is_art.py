#!/usr/bin/env python3
"""Publish native game mode art by native ID, preferring Global over CN on every daily sync."""
import argparse
import concurrent.futures
import hashlib
import io
import json
import re
import subprocess
import urllib.parse
from pathlib import Path
from PIL import Image
from sync_profile_art import api, fetch, REPO

ROOT = Path(__file__).resolve().parents[1]
ART = 'assets/dyn/arts/ui/rogueliketopic'
UI = 'assets/dyn/ui/rogueliketopic/topics'
DEST = 'content-art/integrated-strategies'
ART_FOLDERS = {'itempic', 'choicepic', 'outerbufficon', 'recruitgrppic', 'rarity'}
# A theme's key art and title logo: read whole, they are not named by any table.
KEY_VISUALS = 'entrykeyvisuals'
# Phantom's original home image is split across the static pack, outside the update gallery.
PHANTOM = 'assets/assets/torappu/arts/ui/rogueliketopic/topics/[pack]rogue_1/modecommon/bg'
# Ending pictures are story CGs, named by each ending's bgId.
AVG = 'assets/dyn/avg/images'
# Contingency Contract Battleplan: contract glyphs, region logos, area pictures, rank marks, season banners.
CC = 'assets/dyn/arts/ui/[uc]crisisv2'
CC_FOLDERS = {'runeicon', 'stagelogo', 'mapareabg', 'rankicon', 'shopseasonback'}
CC_DEST = 'content-art/contingency-contract'
# Holographic Combat Matrix (recalRune) shares the Contingency Contract workspace: its indicator glyphs (r_*) sit
# beside the contract glyphs, its stage and batch pictures in one flat folder. The camp logos repeat stagelogo/.
MATRIX = 'assets/dyn/arts/ui/recalrune'
MATRIX_FOLDERS = {'runeicons': 'runeicon', 'seasonpics': 'recalrune'}
SOURCES = {DEST: 'sources/is-game-art.json', CC_DEST: 'sources/cc-game-art.json'}
# Additional game modes can register a native root and a target mapper here.
TOWER = 'assets/dyn/arts/ui/[uc]climbtower'
SANDBOX = 'assets/dyn/ui/sandboxperm'
SANDBOX_MAPS = 'assets/dyn/ui/sandboxv3'
STAGE_ART = 'content-art'
SOURCES[STAGE_ART] = 'sources/stage-mode-art.json'
MINIMUM = {DEST: 1000, CC_DEST: 400, STAGE_ART: 1}
MODE_ROOTS = [(TOWER, {'towerbkg'}), (SANDBOX, {'topics'}), (SANDBOX_MAPS, {'topics'})]


# Preserve the hand-curated sources/stronghold-art.json and slug aliases. Each
# machine-generated receipt owns just one delivery folder, keyed by client ID.
STRONGHOLD = 'assets/dyn/ui/autochess/[uc]autochesscommon/arts'
STRONGHOLD_OUTER = 'assets/dyn/ui/autochess/[uc]autochessouter/arts'
STRONGHOLD_FOLDERS = {
    'alliance-icons': (STRONGHOLD, 'bondicon', r'icon_([a-z0-9_-]+)', '', 20),
    'stronghold-stratagems': (STRONGHOLD, 'bandicon', r'icon_([a-z0-9_-]+)', 'band_', 40),
    'stronghold-items': (STRONGHOLD, 'shopitemicon', r'trap_\d+_([a-z0-9_-]+)', '', 59),
    'stronghold-types': (STRONGHOLD_OUTER, 'enemytypeicon', r'([a-z0-9_-]+)_icon', '', 7),
}
for destination, (_, _, _, _, minimum) in STRONGHOLD_FOLDERS.items():
    SOURCES[destination] = f'sources/{destination}-native.json'
    MINIMUM[destination] = minimum
for root in (STRONGHOLD, STRONGHOLD_OUTER):
    MODE_ROOTS.append((root, {row[1] for row in STRONGHOLD_FOLDERS.values() if row[0] == root}))


def stage_target(source):
    if source.startswith('assets/dyn/ui/autochess/'):
        parent, _, leaf = source.rpartition('/')
        for dest, (base, folder, pattern, prefix, _) in STRONGHOLD_FOLDERS.items():
            if parent == f'{base}/{folder}':
                match = re.fullmatch(pattern + r'\.png', leaf.lower())
                if match:
                    return f'{dest}/{prefix}{match[1]}.webp'
        return None
    if source.startswith(TOWER + '/towerbkg/'):
        match = re.fullmatch(r'bkg_(tower_n_\d+)\.png', Path(source).name)
        if match:
            return f'{STAGE_ART}/{match[1]}.webp'
    if source.startswith(SANDBOX + '/topics/'):
        match = re.fullmatch(r'\[uc\](sandbox_\d+)/topic_res_holder/perm_mode_entry\.png', source[len(SANDBOX + '/topics/'):])
        if match:
            return f'{STAGE_ART}/{match[1]}.webp'
    if source.startswith(SANDBOX_MAPS + '/topics/'):
        match = re.fullmatch(r'\[uc\](sandbox_\d+)/mappreview/([a-z0-9_-]+)\.png', source[len(SANDBOX_MAPS + '/topics/'):])
        if match:
            return f'{STAGE_ART}/{match[1]}/mappreview/{match[2]}.webp'


def owner(target):
    return max((key for key in SOURCES if target.startswith(key + '/')), key=len)


def icon_ids(value):
    found = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {'iconId', 'displayIconId', 'bossIconId'} and isinstance(child, str):
                found.add(child.lower())
            # A coin's picture is filed under its group, shared by every gilded variant.
            if key == 'groupId' and isinstance(child, str) and '_copper_' in child:
                found.add(child.lower())
            found.update(icon_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.update(icon_ids(child))
    return found


def cg_ids(value):
    """The story picture each ending names."""
    found = set()
    if isinstance(value, dict):
        for key, child in value.items():
            if key == 'endings' and isinstance(child, dict):
                found.update(row['bgId'].lower() for row in child.values() if isinstance(row, dict) and isinstance(row.get('bgId'), str))
            found.update(cg_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.update(cg_ids(child))
    return found


def size_limit(target):
    """Icons stay icon-sized; pictures keep enough to fill a page hero."""
    if owner(target) == STAGE_ART:
        return 1280
    if f'/{KEY_VISUALS}/' in target or '/rogue_1/modecommon/bg/' in target:
        return 1600
    if target.startswith(f'{DEST}/cg/'):
        return 1280
    if target.startswith(f'{CC_DEST}/recalrune/'):
        # A batch picture is 288x540 in the game files; keep it and the 460x200 stage pictures whole.
        return 640
    if target.startswith(CC_DEST) and '/runeicon/' not in target:
        return 512
    return 192


def candidates(snapshots, declared, pictures=frozenset()):
    """Same exact asset path is Global first; CN-only sprites remain available."""
    selected = {}
    for region in ('cn', 'en'):
        snapshot = snapshots[region]
        for entry in snapshot['tree']:
            source = entry['path']
            if entry['type'] != 'blob' or not source.endswith('.png'):
                continue
            stage = stage_target(source)
            if stage:
                previous = selected.get(stage)
                if (previous and previous['sourceRegion'] == region and previous['sourceBlob'] != entry['sha']
                        and owner(stage) in STRONGHOLD_FOLDERS):
                    raise ValueError(f'Conflicting native sprites for {region} {stage}')
                selected[stage] = {'sourceRegion': region, 'sourceCommit': snapshot['commit'], 'sourcePath': source, 'sourceBlob': entry['sha']}
                continue
            if source.startswith(ART + '/'):
                relative = source[len(ART) + 1:]
                folder = relative.split('/')[0]
                if folder not in ART_FOLDERS:
                    continue
                if folder == 'itempic' and Path(source).stem.lower() not in declared:
                    continue
            elif source in (PHANTOM + '/rg1_mode_bg1.png', PHANTOM + '/rg1_mode_bg2.png'):
                relative = 'topics/rogue_1/modecommon/bg/' + Path(source).name
            elif source.startswith(UI + '/'):
                if Path(source).stem.lower() not in declared and f'/{KEY_VISUALS}/' not in source:
                    continue
                relative = 'topics/' + source[len(UI) + 1:]
            elif source.startswith(AVG + '/'):
                if Path(source).stem.lower() not in pictures:
                    continue
                relative = 'cg/' + source[len(AVG) + 1:]
            elif source.startswith(CC + '/'):
                relative = source[len(CC) + 1:]
                if relative.split('/')[0] not in CC_FOLDERS:
                    continue
                selected[f'{CC_DEST}/{relative[:-4]}.webp'] = {'sourceRegion': region, 'sourceCommit': snapshot['commit'], 'sourcePath': source, 'sourceBlob': entry['sha']}
                continue
            elif source.startswith(MATRIX + '/'):
                folder = source[len(MATRIX) + 1:].split('/')[0]
                if folder not in MATRIX_FOLDERS:
                    continue
                # Season folders are flattened: every picture is named by its own level or season ID.
                selected[f'{CC_DEST}/{MATRIX_FOLDERS[folder]}/{Path(source).stem}.webp'] = {'sourceRegion': region, 'sourceCommit': snapshot['commit'], 'sourcePath': source, 'sourceBlob': entry['sha']}
                continue
            else:
                continue
            target = f'{DEST}/{relative[:-4]}.webp'
            selected[target] = {'sourceRegion': region, 'sourceCommit': snapshot['commit'], 'sourcePath': source, 'sourceBlob': entry['sha']}
    return selected


def with_original(source, old, chinese):
    """Pin the raw CN original independently. Unchanged blobs keep their original commit."""
    def identity(record):
        return tuple(record.get(field) for field in ('sourceRegion', 'sourcePath', 'sourceBlob'))

    if old.get('sourceRegion') == 'en' and source['sourceRegion'] == 'cn':
        source = old
    result = dict(old if identity(old) == identity(source) else source)
    previous = old.get('originalCN') or (old if old.get('sourceRegion') == 'cn' else {})
    if previous or chinese:
        result['originalCN'] = previous or chinese
    return result


def convert(content, limit=192):
    image = Image.open(io.BytesIO(content)).convert('RGBA')
    image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    output = io.BytesIO()
    image.save(output, 'WEBP', quality=90, method=4)
    return output.getvalue(), image.size


def snapshots_from_upstream():
    from urllib.request import Request, urlopen
    from sync_profile_art import SSL, UA
    def read(url):
        with urlopen(Request(url, headers={'User-Agent': UA}), context=SSL, timeout=120) as response:
            return json.load(response)
    data_revision = api('repos/arkpedia/arkpedia-data/commits/main')['sha']
    if not re.fullmatch(r'[a-f0-9]{40}', data_revision):
        raise ValueError('Unpinned content source')
    lock = read(f'https://raw.githubusercontent.com/arkpedia/arkpedia-data/{data_revision}/source/data/upstream.lock.json')['repositories']
    declared = set()
    pictures = set()
    for repository, language in [('Kengxxiao/ArknightsGameData', 'zh_CN'), ('PuppiizSunniiz/ArknightsGameData_YoStar', 'en_US')]:
        commit = lock[repository]['commit']
        if not re.fullmatch(r'[a-f0-9]{40}', commit):
            raise ValueError('Unpinned IS game table')
        table = read(f'https://raw.githubusercontent.com/{repository}/{commit}/{language}/gamedata/excel/roguelike_topic_table.json')
        declared.update(icon_ids(table))
        pictures.update(cg_ids(table))
    snapshots = {}
    for region in ('cn', 'en'):
        commit = api(f'repos/{REPO}/branches/{region}')['commit']['sha']
        entries = api(f'repos/{REPO}/contents/{urllib.parse.quote(PHANTOM)}?ref={commit}') if region == 'en' else []
        entries = [{**item, 'type': 'blob'} for item in entries if item['type'] == 'file']
        for base, folders in [(ART, ART_FOLDERS), (UI, None), (AVG.rsplit('/', 1)[0], {'images'}), (CC, CC_FOLDERS), (MATRIX, set(MATRIX_FOLDERS)), *MODE_ROOTS]:
            listing = api(f'repos/{REPO}/contents/{urllib.parse.quote(base)}?ref={commit}')
            for folder in listing:
                if folder['type'] != 'dir' or (folders and folder['name'] not in folders):
                    continue
                tree = api(f'repos/{REPO}/git/trees/{folder["sha"]}?recursive=1')
                if tree.get('truncated'):
                    raise ValueError(f'Truncated IS asset tree: {folder["path"]}')
                entries.extend({**entry, 'path': folder['path'] + '/' + entry['path']} for entry in tree['tree'])
        snapshots[region] = {'commit': commit, 'tree': entries}
    return snapshots, declared, pictures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--inventory-cache', type=Path, help='Previously fetched, immutable native trees and game tables for a local review')
    args = parser.parse_args()
    if args.inventory_cache:
        cache = args.inventory_cache
        snapshots = {}
        declared = set()
        pictures = set()
        for region in ('cn', 'en'):
            art = json.loads((cache / f'arkpedia-is-art-{region}.json').read_text())
            ui = json.loads((cache / f'arkpedia-is-ui-{region}.json').read_text())
            if art['commit'] != ui['commit']:
                raise ValueError('Mixed IS asset revisions')
            snapshots[region] = {'commit': art['commit'], 'tree': art['tree'] + ui['tree']}
            table = json.loads((cache / f'arkpedia-is-{region}-table.json').read_text())
            declared.update(icon_ids(table))
            pictures.update(cg_ids(table))
    else:
        snapshots, declared, pictures = snapshots_from_upstream()
    wanted = candidates(snapshots, declared, pictures)
    chinese = candidates({'cn': snapshots['cn'], 'en': {'tree': []}}, declared, pictures)
    catalogues = {}
    for dest, source_name in SOURCES.items():
        count = sum(owner(target) == dest for target in wanted)
        # A local review cache predates Contingency Contract art; upstream runs must find it.
        if count < MINIMUM[dest] and (dest == DEST or not args.inventory_cache):
            raise ValueError(f'Incomplete game art inventory under {dest}; preserving published assets')
        source_path = ROOT / source_name
        catalogues[dest] = (source_path, json.loads(source_path.read_text()) if source_path.exists() else {'version': 1, 'repository': REPO, 'assets': {}})
    def catalogue(target):
        return catalogues[owner(target)][1]
    manifest_path = ROOT / 'asset-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    changed = []
    pending = []
    updated = set()
    for target, candidate in wanted.items():
        entries = catalogue(target)['assets']
        old = entries.get(target, {})
        source = with_original(candidate, old, chinese.get(target))
        if target not in manifest['files'] or source.get('sourceBlob') != old.get('sourceBlob') or source.get('sourceRegion') != old.get('sourceRegion'):
            pending.append((target, source))
        if old != source:
            updated.add(owner(target))
            entries[target] = source
    def download(job):
        target, source = job
        raw = fetch(source['sourceCommit'], source['sourcePath'])
        if hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest() != source['sourceBlob']:
            raise ValueError(f'Unexpected image bytes for {target}')
        content, (width, height) = convert(raw, size_limit(target))
        return target, source, content, width, height
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as executor:
        for target, source, content, width, height in executor.map(download, pending):
            path = ROOT / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            manifest['files'][target] = {'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'width': width, 'height': height}
            catalogue(target)['assets'][target] = source
            changed.append(target)
    if changed or updated:
        manifest['files'] = dict(sorted(manifest['files'].items()))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')) + '\n')
        written = []
        for dest, (source_path, old) in catalogues.items():
            if dest not in updated and not any(owner(target) == dest for target in changed):
                continue
            old['assets'] = dict(sorted(old['assets'].items()))
            source_path.write_text(json.dumps(old, ensure_ascii=False, indent=2) + '\n')
            written.append(SOURCES[dest])
        subprocess.run(['git', 'add', '--sparse', '--', 'asset-manifest.json', *written, *changed], cwd=ROOT, check=True)
    print(f'Native game mode art: {len(changed)} files updated; {len(wanted)} native mappings, Global preferred over CN')


if __name__ == '__main__':
    main()
