#!/usr/bin/env python3
"""Publish the art of the game's player profile card, for the website's account page.

An imported account (arkpedia/arkpedia, lib/account) names its avatar, its business card
style and the medals on its medal board by the game's ids. Their art is in the Global
client's dump, ArknightsAssets/ArknightsAssets2 (branch en), under assets/dyn/arts/ui/:

  playeravatar/<id>.png                       -> profile-avatars/<id>.webp        (150px)
  namecardskin/[uc]<id>/skin_style/bg.png     -> profile-namecards/<id>-bg.webp    (1280 wide)
  namecardskin/[uc]<id>/skin_style/name_card_long.png
                                              -> profile-namecards/<id>-strip.webp
  namecardskin/[uc]<id>/skin_style/name_card_short.png
                                              -> profile-namecards/<id>-head.webp   (the card's head panel)
  ..._long_<n>.png, ..._short_<n>.png         -> <id>-strip-<n>.webp, <id>-head-<n>.webp
                                                 (a style with variants the player picks from;
                                                 nc_rhodes_light names them long.png and short.png)
  medal/suitbkg/<group id>.png               -> profile-medals/<group id>-background.webp
  medalicon/<group>/<medal id>.png            -> profile-medals/<medal id>.webp   (96px tall)

and the card's own sprites, which the page draws the card with, from assets/dyn/ui/[uc]namecardv2/
(the level ring, the share, signature and support icons, the outfit hanger, the Rhodes Island and
Human Resource marks, the disc behind each nation's emblem) and the elite and potential badges
from assets/dyn/arts/elite_hub/ and potential_hub/, each at its own size under its own name:

  .../module_avatar_simple/level_bg.png       -> profile-ui/level_bg.webp
  elite_hub/elite_2.png                       -> profile-ui/elite_2.webp

Only the sprites in UI_SPRITES are published; one the dump no longer has fails the run.

Every module type's mark and every skill's icon, for the support units shown full length,
named by the game's own ids:

  arts/ui/uniequipdirection/arc-y.png         -> profile-modules/arc-y.webp
  arts/skills/skill_icon_skchr_ascln_2.png    -> profile-skills/skchr_ascln_2.webp  (96px)
  arts/skills/skill_icon_skcom_enchant[1].png -> profile-skills/skcom_enchant_1.webp (a shared icon)

And each operator's portrait in each outfit, which the card shows its support units in, from
assets/dyn/arts/charportraits/ (180x360):

  charportraits/[skins/|linkages/]char_1013_chen2_boc#6.png
                                              -> profile-portraits/char_1013_chen2_boc_6.webp

named by the outfit's skin id as portrait_name() writes it (the page writes it the same way,
lib/account/portraits.ts): "@" and "#" are "_", and Amiya's "1+" is "1p". The same portrait is
in skins/ and linkages/ at a higher quality than at the top, so those copies win.

An operator not out on Global yet has no portrait in the Global dump. Its default outfits' ones
come from the CN client's dump, the same repository's cn branch, until the Global dump has them;
other outfits wait for Global. The same CN fallback applies to event medal set
backgrounds, activity medals (including trims) and hidden crossover medals.

The file names are the game's ids, so the page needs no table to find them. The dump is read
at one commit for the whole run, and each file's git blob is recorded in
sources/profile-art.json, so a file is fetched again only when the game changes it. There are
some three thousand medals and thirteen hundred portraits: a run publishes at most MAX_NEW new
files (default 1500), and starts no new one after MAX_SECONDS (default 720, well inside the
job's 25 minutes, which a run of all the portraits overran and was cancelled with nothing
published); the next run carries on where it stopped.
"""
import hashlib
import io
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

import certifi
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
REPO = 'ArknightsAssets/ArknightsAssets2'
BRANCH = 'en'
CN_BRANCH = 'cn'
UI = 'assets/dyn/arts/ui'
UA = 'Arkpedia-assets/1.0 (+https://arkpedia.net)'
SSL = __import__('ssl').create_default_context(cafile=certifi.where())
MAX_NEW = int(os.environ.get('MAX_NEW', '1500'))
MAX_SECONDS = float(os.environ.get('MAX_SECONDS', '720'))
SOURCES = ROOT / 'sources' / 'profile-art.json'
# The card's sprites the page uses, by the folder each is listed from (ui_jobs).
UI_SPRITES = {
    'namecardv2': {
        'prefabs/module_avatar_simple/level_bg.png', 'prefabs/module_avatar_simple/share_btn.png',
        'prefabs/module_sign/resume_icon.png', 'prefabs/assist_icon.png', 'prefabs/team_back.png',
        'prefabs/assist_char/left_up_back.png', 'prefabs/assist_char/elite_and_potential_bg.png',
        # The support unit with every skill at Mastery 3, its module's frame, and the switch
        # that shows the units full length.
        'prefabs/assist_char/spec_max_icon.png', 'prefabs/assist_char/equip_bg.png',
        'prefabs/assist_char/friend_assist_equip_bg_none.png',
        # The hiring count's switch to a percentage, and the percentage's tower.
        'prefabs/module_equip/style_change_icon.png', 'prefabs/module_collect/operator_collect_bg.png',
        'prefabs/module_collect/icon_skin.png', 'prefabs/module_collect/decor_skin.png',
        'prefabs/module_collect/human_resource.png', 'prefabs/module_collect/rhodes_island_decor.png',
        'prefabs/module_collect/no_use_icon_circle.png', 'prefabs/module_collect/no_use_icon_x.png',
        'crossappshare/remake_name_card_v2_simple_controller/name_card_uid_bg.png',
        'prefabs/module_avatar_simple/extend_btn.png',
        'prefabs/module_equip/module_collection_bg.png', 'prefabs/module_equip/module_collection_bg_icon.png',
        'prefabs/module_mainline/mainline_human.png', 'prefabs/module_mainline/mainline_icon.png',
    },
    'elite_hub': {'elite_0.png', 'elite_1.png', 'elite_2.png'},
    'potential_hub': {f'potential_{level}_small.png' for level in range(6)},
}
PORTRAITS = 'assets/dyn/arts/charportraits'
# Every module type's mark (ARC-Y, AMB-X...) as the support unit shows it, and every skill's icon,
# both named by the game's own ids (uniequip typeIcon, skill iconId or skillId).
ICON_FOLDERS = {'profile-modules': ('assets/dyn/arts/ui/uniequipdirection', r'([\w-]+)\.png'),
                'profile-skills': ('assets/dyn/arts/skills', r'skill_icon_([\w\[\]-]+)\.png')}


def icon_name(game_id):
    """The published name of a game icon id: lower case, and a shared skill icon's bracketed
    index ("skcom_enchant[1]") as a suffix ("skcom_enchant_1"), as the page writes it."""
    return re.sub(r'\[(\d+)\]', r'_\1', game_id).lower()
UI_FOLDERS = {'namecardv2': 'assets/dyn/ui/[uc]namecardv2', 'elite_hub': 'assets/dyn/arts/elite_hub', 'potential_hub': 'assets/dyn/arts/potential_hub'}


def api(path):
    headers = {'User-Agent': UA, 'Accept': 'application/vnd.github+json'}
    if os.environ.get('GITHUB_TOKEN'):
        headers['Authorization'] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(f'https://api.github.com/{path}', headers=headers), context=SSL, timeout=120) as response:
        return json.load(response)


def fetch(commit, path):
    url = f'https://raw.githubusercontent.com/{REPO}/{commit}/{urllib.parse.quote(path, safe="/")}'
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), context=SSL, timeout=120) as response:
        return response.read()


def jobs(listing):
    """(target, source path, blob sha, kind) for every file the page can use, from the three
    folders' recursive git trees: {folder: [{path, sha, type}]}."""
    for entry in listing.get('playeravatar', []):
        name = entry['path']
        if entry['type'] == 'blob' and re.fullmatch(r'[\w-]+\.png', name):
            yield f'profile-avatars/{name[:-4]}.webp', f'{UI}/playeravatar/{name}', entry['sha'], 'avatar'
    for entry in listing.get('namecardskin', []):
        match = re.fullmatch(r'\[uc\](nc_[\w-]+)/skin_style/(?:(bg)|(?:name_card_)?(long|short)(?:_(\d+))?)\.png', entry['path'])
        if entry['type'] == 'blob' and match:
            card, bg, shape, variant = match.groups()
            name = 'bg' if bg else f'{"strip" if shape == "long" else "head"}{f"-{variant}" if variant else ""}'
            yield f'profile-namecards/{card}-{name}.webp', f'{UI}/namecardskin/{entry["path"]}', entry['sha'], 'bg' if bg else shape
    # The set canvas includes its official event logo and empty medal silhouettes.
    for entry in listing.get('medal', []):
        match = re.fullmatch(r'suitbkg/(medalgroup[\w-]+)\.png', entry['path'])
        if entry['type'] == 'blob' and match:
            yield f'profile-medals/{match.group(1)}-background.webp', f'{UI}/medal/{entry["path"]}', entry['sha'], 'bg'
    for entry in listing.get('medalicon', []):
        match = re.fullmatch(r'(?:[\w-]+/)?(medal_[\w-]+)\.png', entry['path'])
        if entry['type'] == 'blob' and match:
            yield f'profile-medals/{match.group(1)}.webp', f'{UI}/medalicon/{entry["path"]}', entry['sha'], 'medal'


def ui_jobs(listing):
    """(target, source path, blob sha, 'ui') for each of UI_SPRITES, from its folder's recursive
    git tree: {folder: [{path, sha, type}]}. A sprite the dump moved or removed fails the run."""
    for folder, wanted in UI_SPRITES.items():
        found = {entry['path']: entry['sha'] for entry in listing.get(folder, []) if entry['type'] == 'blob'}
        missing = sorted(wanted - set(found))
        if missing:
            raise ValueError(f'{UI_FOLDERS[folder]}: no {", ".join(missing)} (the dump moved them; update UI_SPRITES)')
        for path in sorted(wanted):
            yield f'profile-ui/{Path(path).stem}.webp', f'{UI_FOLDERS[folder]}/{path}', found[path], 'ui'


def portrait_name(skin_id):
    """The published name of an outfit's portrait: the skin id ("char_1013_chen2@boc#6",
    "char_002_amiya#1+") or the dump's file stem ("char_1013_chen2_boc#6"), the same for both."""
    return skin_id.replace('@', '_').replace('#', '_').replace('+', 'p')


def portrait_jobs(listing):
    """(target, source path, blob sha, 'portrait') for each operator outfit portrait, from the
    folder's recursive git tree; a skins/ or linkages/ copy wins over the top-level one."""
    rank = {'skins': 0, 'linkages': 1, '': 2}
    best = {}
    for entry in listing:
        match = re.fullmatch(r'(?:(skins|linkages)/)?(char_[\w#+-]+)\.png', entry['path'])
        if entry['type'] != 'blob' or not match:
            continue
        name = portrait_name(match.group(2))
        if not re.fullmatch(r'[\w-]+', name):
            continue
        if name not in best or rank[match.group(1) or ''] < rank[best[name][0]]:
            best[name] = (match.group(1) or '', entry)
    for name, (_, entry) in sorted(best.items()):
        yield f'profile-portraits/{name}.webp', f'{PORTRAITS}/{entry["path"]}', entry['sha'], 'portrait'


def unreleased_portrait_jobs(cn_listing, global_listing):
    """portrait_jobs for the default outfits ("#1", "#1+", "#2") only the CN client has."""
    released = {job[0] for job in portrait_jobs(global_listing)}
    for job in portrait_jobs(cn_listing):
        if job[0] not in released and re.fullmatch(r'profile-portraits/char_\d+_[^\W_]+_(?:1p?|2)\.webp', job[0]):
            yield job


def unreleased_medal_jobs(cn_listing, global_listing):
    """Prefer the Global version of each event medal or canvas as soon as it exists."""
    released = {job[0] for job in jobs(global_listing)}
    for job in jobs(cn_listing):
        if job[0] not in released and re.fullmatch(
                r'profile-medals/(?:medalgroupactivity[\w-]+-background|medal_activity_[\w-]+|medal_hidden_\d+(?:side|mini)_\d+)\.webp',
                job[0]):
            yield job


def icon_jobs(listing):
    """(target, source path, blob sha, kind) for every module mark and skill icon, from each
    folder's git tree: {target folder: [{path, sha, type}]}. Names are lower-cased, as the page
    asks for them (lib/account/portraits.ts)."""
    for target, (source, pattern) in ICON_FOLDERS.items():
        for entry in listing.get(target, []):
            match = re.fullmatch(pattern, entry['path'])
            if entry['type'] == 'blob' and match:
                yield f'{target}/{icon_name(match.group(1))}.webp', f'{source}/{entry["path"]}', entry['sha'], 'icon' if target == 'profile-modules' else 'skill'


def convert(data, kind):
    """The source PNG, sized for the page, as WebP bytes and its (width, height)."""
    with Image.open(io.BytesIO(data)) as source:
        source.load()
        if not 0 < source.width <= 8192 or not 0 < source.height <= 8192:
            raise ValueError(f'Invalid image dimensions {source.size}')
        image = source.convert('RGB' if kind == 'bg' else 'RGBA')
    if kind == 'bg' and image.width > 1280:
        image = image.resize((1280, round(image.height * 1280 / image.width)), Image.Resampling.LANCZOS)
    if kind == 'skill' and image.width > 96:
        image = image.resize((96, round(image.height * 96 / image.width)), Image.Resampling.LANCZOS)
    if kind == 'medal' and image.height > 96:
        image = image.resize((round(image.width * 96 / image.height), 96), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    if kind in ('ui', 'icon'):
        image.save(out, 'WEBP', lossless=True, method=6)
    else:
        image.save(out, 'WEBP', quality=82 if kind in ('bg', 'portrait') else 90, method=6)
    return out.getvalue(), image.size


def portrait_listing(commit):
    """The portraits folder's recursive git tree at a commit."""
    folder = next((entry for entry in api(f'repos/{REPO}/contents/{PORTRAITS.rsplit("/", 1)[0]}?ref={commit}') if entry['name'] == 'charportraits'), None)
    if not folder:
        raise ValueError(f'{PORTRAITS} is not in {REPO}@{commit[:12]}: the dump moved it')
    tree = api(f'repos/{REPO}/git/trees/{folder["sha"]}?recursive=1')
    if tree.get('truncated'):
        raise ValueError('charportraits: the tree listing was truncated')
    return tree['tree']


def profile_listing(commit, names):
    folders = {entry['name']: entry['sha'] for entry in api(f'repos/{REPO}/contents/{UI}?ref={commit}') if entry['type'] == 'dir'}
    listing = {}
    for folder in names:
        if folder not in folders:
            raise ValueError(f'{UI}/{folder} is not in {REPO}@{commit[:12]}: the dump moved it')
        tree = api(f'repos/{REPO}/git/trees/{folders[folder]}?recursive=1')
        if tree.get('truncated'):
            raise ValueError(f'{folder}: the tree listing was truncated')
        listing[folder] = tree['tree']
    return listing


def main():
    commit = api(f'repos/{REPO}/commits/{BRANCH}')['sha']
    listing = profile_listing(commit, ('playeravatar', 'namecardskin', 'medal', 'medalicon'))
    portraits = portrait_listing(commit)
    cn_commit = api(f'repos/{REPO}/commits/{CN_BRANCH}')['sha']
    unreleased = list(unreleased_portrait_jobs(portrait_listing(cn_commit), portraits))
    unreleased.extend(unreleased_medal_jobs(profile_listing(cn_commit, ('medal', 'medalicon')), listing))
    ui_listing = {}
    for folder, path in UI_FOLDERS.items():
        parent, name = path.rsplit('/', 1)
        entry = next((entry for entry in api(f'repos/{REPO}/contents/{urllib.parse.quote(parent)}?ref={commit}') if entry['name'] == name), None)
        if not entry:
            raise ValueError(f'{path} is not in {REPO}@{commit[:12]}: the dump moved it')
        tree = api(f'repos/{REPO}/git/trees/{entry["sha"]}?recursive=1')
        if tree.get('truncated'):
            raise ValueError(f'{folder}: the tree listing was truncated')
        ui_listing[folder] = tree['tree']

    icon_listing = {}
    for target, (path, _) in ICON_FOLDERS.items():
        parent, name = path.rsplit('/', 1)
        entry = next((entry for entry in api(f'repos/{REPO}/contents/{urllib.parse.quote(parent)}?ref={commit}') if entry['name'] == name), None)
        if not entry:
            raise ValueError(f'{path} is not in {REPO}@{commit[:12]}: the dump moved it')
        tree = api(f'repos/{REPO}/git/trees/{entry["sha"]}')
        if tree.get('truncated'):
            raise ValueError(f'{path}: the tree listing was truncated')
        icon_listing[target] = tree['tree']

    sources = json.loads(SOURCES.read_text()) if SOURCES.exists() else {}
    manifest_path = ROOT / 'asset-manifest.json'
    manifest = json.loads(manifest_path.read_text())
    wanted = [(ref, *job) for ref, found in (
        (cn_commit, unreleased),
        (commit, [*ui_jobs(ui_listing), *icon_jobs(icon_listing), *jobs(listing), *portrait_jobs(portraits)]),
    ) for job in found if not (job[0] in manifest['files'] and sources.get(job[0]) == job[2])]
    changed = []
    deadline = time.monotonic() + MAX_SECONDS
    for ref, target, path, blob, kind in wanted[:MAX_NEW]:
        if time.monotonic() > deadline:
            break
        content, (width, height) = convert(fetch(ref, path), kind)
        (ROOT / target).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / target).write_bytes(content)
        manifest['files'][target] = {'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'width': width, 'height': height}
        sources[target] = blob
        changed.append(target)

    if changed:
        manifest['files'] = dict(sorted(manifest['files'].items()))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, separators=(',', ':')) + '\n')
        SOURCES.parent.mkdir(parents=True, exist_ok=True)
        SOURCES.write_text(json.dumps(dict(sorted(sources.items())), indent=2) + '\n')
        subprocess.run(['git', 'add', '--sparse', '--', 'asset-manifest.json', str(SOURCES.relative_to(ROOT)), *changed], cwd=ROOT, check=True)
    left = len(wanted) - len(changed)
    print(f'Profile art at {REPO}@{commit[:12]}: {len(changed)} published' + (f', {left} left for the next run.' if left else ', all current.'))


if __name__ == '__main__':
    main()
