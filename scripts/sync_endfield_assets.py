#!/usr/bin/env python3
"""Incrementally sync missing Arknights: Endfield images.

Reads `endfield-tier-list.json`, plus optional reference and build records from
`arkpedia-data`, skips any target already indexed in `asset-manifest.json`
(preserving curated assets; pass `--refresh-wiki`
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
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from functools import lru_cache
from pathlib import Path

import certifi
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ENDFIELD_REPO = '555me/EndfieldAssets'
ENDFIELD_BRANCH = 'main'
DATA_REPO = 'rmxlinux/EndfieldData'
# Standalone copies of the tier list may lack the importer's upstream lock.
DATA_FALLBACK_PIN = '3ac2c39c0b9ceafd6d8d656b34b0ba62b988195b'
SPRITES_BASE = 'assets/beyond/dynamicassets/gameplay/ui/sprites'
CHARICON_DIR = f'{SPRITES_BASE}/charicon'
CHARACTER_PORTRAIT_DIR = f'{SPRITES_BASE}/characterportrait'
# The tall card of the headhunting results screen.
CHAR_GACHA_DIR = f'{SPRITES_BASE}/chargacha'
ITEM_ICON_DIR = f'{SPRITES_BASE}/itemiconbig'
MONSTERICONBIG_DIR = f'{SPRITES_BASE}/monstericonbig'
LOADING_DIR = f'{SPRITES_BASE}/loading'
WIKI_API = 'https://endfield.wiki.gg/api.php'
UA = 'Arkpedia-assets/1.0 (+https://arkpedia.net)'
SSL = ssl.create_default_context(cafile=certifi.where())

CATEGORY_MAP = (
    ('operators', 'operators'),
    ('operators', 'splash'),
    ('operators', 'gacha'),
    ('bosses', 'bosses'),
    ('maps', 'maps'),
    ('stories', 'stories'),
    ('patches', 'patches'),
    ('characterStories', 'character-stories'),
    ('gamemodes', 'gamemodes'),
)
# CharProfessionTable.iconId, CharTypeTable.icon and AttributeMetaTable.iconName
# (attribute IDs 1, 2, 3, 39, 40, 41 and 42), keyed by the English client
# labels in rmxlinux/EndfieldData at 3ac2c39c0b9ceafd6d8d656b34b0ba62b988195b.
LABEL_SPRITES = {
    'profession-guard': 'charprofessionicon/icon_profession_0.png',
    'profession-defender': 'charprofessionicon/icon_profession_2.png',
    'profession-striker': 'charprofessionicon/icon_profession_8.png',
    'profession-supporter': 'charprofessionicon/icon_profession_4.png',
    'profession-caster': 'charprofessionicon/icon_profession_5.png',
    'profession-vanguard': 'charprofessionicon/icon_profession_7.png',
    'element-cryo': 'elementicon/icon_charattrtype_cold.png',
    'element-heat': 'elementicon/icon_charattrtype_fire.png',
    'element-electric': 'elementicon/icon_charattrtype_pulse.png',
    'element-nature': 'elementicon/icon_charattrtype_nature.png',
    'element-physical': 'elementicon/icon_charattrtype_physical.png',
    'stat-hp': 'attributeicon/icon_attribute_maxHp.png',
    'stat-atk': 'attributeicon/icon_attribute_atk.png',
    'stat-def': 'attributeicon/icon_attribute_def.png',
    'stat-strength': 'attributeicon/icon_attribute_str.png',
    'stat-agility': 'attributeicon/icon_attribute_agi.png',
    'stat-intellect': 'attributeicon/icon_attribute_wisd.png',
    'stat-will': 'attributeicon/icon_attribute_will.png',
    'gear-armor': 'equip/icon_equipmenttype_01.png',
    'gear-gloves': 'equip/icon_equipmenttype_02.png',
    'gear-kit': 'equip/icon_equipmenttype_EDC.png',
    'gear-essence': 'inventory/valuable_depot_gem_icon.png',
    'gear-weapon': 'inventory/valuable_depot_weapon_icon.png',
    # HUD controls and the English Endfield Industries seal from PRTS.
    'nav-operators': 'mainhud/btn_formation.png',
    'nav-weapons': 'mainhud/btn_valuabledepot.png',
    'nav-archive': 'mainhud/btn_wiki.png',
    'nav-music': 'rewards/icon_spaceship_musicplayer.png',
    'nav-news': 'mainhud/btn_mail.png',
    'nav-maps': 'map/world_map_icon.png',
    'nav-versions': 'mainhud/mission_trackupdate_icon.png',
    'brand-endfield': 'prts/icon/prts_archive_Endfiled.png',
}
# Only use these individually checked operator-page files if the game sprite
# is absent from the mirror. Endministrator forms share skill icons.
SKILL_WIKI_TITLES = {
    'icon_skill_endmin_01': 'File:Skill-Endmin.png',
    'icon_combo_skill_endmin_01': 'File:Combo-Endmin.png',
    'icon_skill_pelica_01': 'File:Skill-Perlica.png',
    'icon_combo_skill_pelica_01': 'File:Combo-Perlica.png',
    'icon_skill_wolfgd_01': 'File:Skill-Wulfgard.png',
    'icon_combo_skill_ikut_01': 'File:Combo-Arclight.png',
    'icon_skill_aglina_01': 'File:Skill-Gilberta.png',
    'icon_skill_laevat_01': 'File:Skill-Laevatain.png',
    'icon_combo_skill_laevat_01': 'File:Combo-Laevatain.png',
    'icon_skill_ardelia_01': 'File:Skill-Ardelia.png',
    'icon_combo_skill_ardelia_01': 'File:Combo-Ardelia.png',
}
# The mirror's weaponexhibit set is incomplete. Use the five matching type
# badges from the Endfield wiki's Weapon page, separate from attack skill icons.
LABEL_WIKI_TITLES = {
    'weapon-artsunit': 'File:Arts Unit.png',
    'weapon-greatsword': 'File:Great Sword.png',
    'weapon-sword': 'File:Sword.png',
    'weapon-polearm': 'File:Polearm.png',
    'weapon-handcannon': 'File:Handcannon.png',
}
WIDESCREEN_CATEGORIES = {'maps', 'stories', 'patches', 'gamemodes', 'events'}
ICON_MAX_SIZE = 256
WIDESCREEN_MAX_WIDTH = 1200
CHAR_STORY_SIZE = (900, 352)
POTENTIAL_THUMB_SIZE = (192, 108)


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


def potential_entries(operators, profiles):
    """Pair each unlocked picture with its named gallery file and preview."""
    for operator in operators:
        op_id = operator['id']
        for art in profiles.get(op_id, {}).get('potentialArt', []):
            level = art.get('level')
            item_id = art.get('id')
            # The two Perlica P1 pictures have separate item IDs and uploads.
            extra = item_id == 'item_pic_1_ex01_chr_0004_pelica'
            expected = f"item_pic_{level}_{'ex01_' if extra else ''}{op_id}"
            if level not in (1, 3, 5) or item_id != expected:
                raise ValueError(f'Unmatched Endfield picture for {op_id} at P{level}: {item_id!r}')
            name = {
                'chr_0002_endminm': 'Endministrator Male',
                'chr_0003_endminf': 'Endministrator Female',
            }.get(op_id, operator['name'])
            title = f"File:Snapshot {name} {level}{'-1' if extra else ''}.png"
            for category, folder in (('potential', ''), ('potential-thumb', 'thumb/')):
                yield {
                    'category': category,
                    'target': f'endfield/potential/{folder}{item_id}.webp',
                    'item': art,
                    'wikiTitle': title,
                }


def event_entries(sources):
    """Only fetch reviewed calendar uploads. Similar names can redirect to a different banner."""
    for target, source in sources.items():
        if not target.startswith('endfield/events/'):
            continue
        title = source.get('title', '')
        if not re.fullmatch(r'endfield/events/[a-z0-9-]+\.webp', target) or not re.fullmatch(r'File:[^|/]+\.png', title):
            raise ValueError(f'Invalid Endfield calendar source: {target!r}, {title!r}')
        yield {'target': target, 'category': 'events', 'wikiTitle': title, 'item': {}}


def build_entries(builds):
    """Keep the item ID in the public URL even when two items share a sprite."""
    gear = ((item['id'], item) for item in builds['gear'])
    for category, rows in (('gear', gear), ('materials', builds['materials'].items())):
        for item_id, item in rows:
            target = f'endfield/{category}/{item_id}.webp'
            if not re.fullmatch(r'item_[a-z0-9_]+', item_id) or item.get('image') != '/' + target:
                raise ValueError(f'Invalid Endfield {category} record: {item_id!r}')
            yield {'category': category, 'target': target, 'item': {'id': item_id}}

    # Operators with shared talent or Dijiang art use a single sprite.
    seen = set()
    for field, category, pattern in (
        ('baseSkills', 'base-skill', r'facskill_spaceship_[a-z_]+'),
        ('talents', 'talent', r'icon_talent_[a-z0-9_]+'),
    ):
        for tracks in builds.get('upgrades', {}).get(field, {}).values():
            for skill in tracks.values():
                image = skill.get('image', '')
                match = re.fullmatch(rf'/endfield/{category}/({pattern})\.webp', image)
                if not match:
                    raise ValueError(f'Invalid Endfield {category} sprite: {image!r}')
                if image not in seen:
                    seen.add(image)
                    yield {'category': category, 'target': image[1:], 'item': {'id': match.group(1)}}


def collect_entries(data, reference=None):
    """Collect deduplicated tier-list and companion directory images."""
    entries = []
    seen = set()
    for data_key, category in CATEGORY_MAP:
        for item in data.get(data_key, []):
            if category == 'splash':
                # Both Endministrators have their own ID. Never join art by display name.
                op_id = item.get('id') or ''
                if not re.fullmatch(r'chr_[0-9]{4}_[a-z0-9_]+', op_id):
                    raise ValueError(f'Invalid Endfield operator ID: {op_id!r}')
                image = f'endfield/splash/{op_id}.webp'
                for skill in (item.get('details') or {}).get('skills', []):
                    skill_id = skill.get('id') or ''
                    if not re.fullmatch(rf'{op_id}_[A-Za-z0-9_]+', skill_id):
                        raise ValueError(f'Invalid skill ID for {op_id}: {skill_id!r}')
                    target = f'endfield/skill/{skill_id}.webp'
                    if target not in seen:
                        seen.add(target)
                        entries.append({'category': 'skill', 'target': target, 'item': skill})
            elif category == 'gacha':
                # Checked above: the splash of the same operators comes first.
                image = f"endfield/gacha/{item['id']}.webp"
            else:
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
    if reference is not None:
        for entry in potential_entries(data.get('operators', []), reference.get('operators', {})):
            if entry['target'] not in seen:
                seen.add(entry['target'])
                entries.append(entry)

        for item in reference.get('weapons', []):
            if not isinstance(item, dict) or item.get('isStoryWeapon') or item.get('isDummy'):
                continue
            item_id = item.get('id')
            if not isinstance(item_id, str) or not re.fullmatch(
                r'wpn_(?:sword|funnel|claym|lance|pistol)_(?!0000)[0-9]{4}', item_id
            ):
                continue
            target = f'endfield/weapons/{item_id}.webp'
            if target in seen or item.get('image') not in (target, f'/{target}'):
                continue
            seen.add(target)
            entries.append({'category': 'weapons', 'target': target, 'item': item})

        for key in (*LABEL_SPRITES, *LABEL_WIKI_TITLES):
            entries.append({'category': 'icon', 'target': f'endfield/icon/{key}.webp', 'item': {'id': key}})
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
        if category in ('operators', 'bosses', 'weapons', 'gear', 'materials'):
            image = source.convert('RGBA')
            image.thumbnail((ICON_MAX_SIZE, ICON_MAX_SIZE), Image.Resampling.LANCZOS)
            quality = 90
        elif category in ('splash', 'gacha', 'icon', 'skill', 'base-skill', 'talent'):
            image = source.convert('RGBA')
            if image.getchannel('A').getextrema() != (0, 255):
                raise ValueError(f'Expected a transparent Endfield {category} image')
            # Keep splash and headhunting canvases intact. Center only the small white glyphs,
            # whose source sprites include uneven transparent atlas margins.
            if category in ('icon', 'skill', 'talent'):
                glyph = image.crop(image.getbbox())
                side = max(glyph.size)
                image = Image.new('RGBA', (side, side))
                image.paste(glyph, ((side - glyph.width) // 2, (side - glyph.height) // 2))
            quality = 85
        elif category in ('potential', 'potential-thumb'):
            # The wiki's full 16:9 snapshots preserve the original framing.
            # The game mirror's 2:1 poster sprites cut off the top and bottom.
            if source.width * 9 != source.height * 16 or source.width < 1920:
                raise ValueError(f'Expected a full-size Endfield snapshot, received {orig_size}')
            image = source.convert('RGBA' if source.mode == 'RGBA' else 'RGB')
            if category == 'potential-thumb':
                image.thumbnail(POTENTIAL_THUMB_SIZE, Image.Resampling.LANCZOS)
            quality = 80 if category == 'potential-thumb' else 87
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
        image.save(out, 'WEBP', quality=quality, method=4, lossless=category in ('icon', 'skill', 'base-skill', 'talent'))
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


def read_game_table(data_file, table, fetcher):
    lock = Path(data_file).with_name('upstream.lock.json')
    pin = json.loads(lock.read_text())['repositories'][DATA_REPO]['commit'] if lock.is_file() else DATA_FALLBACK_PIN
    if not re.fullmatch(r'[a-f0-9]{40}', pin):
        raise ValueError(f'Unpinned {DATA_REPO} revision: {pin!r}')
    url = f'https://raw.githubusercontent.com/{DATA_REPO}/{pin}/TableCfg/{table}.json'
    return pin, json.loads(fetcher(url))


def skill_icon_lookup(data_file, fetcher):
    """Match skill group IDs to the game's icons, including shared basic attacks."""
    pin, growth = read_game_table(data_file, 'CharGrowthTable', fetcher)
    icons = {}
    for op_id, operator in growth.items():
        for group_id, group in operator.get('skillGroupMap', {}).items():
            icon = group.get('icon') or ''
            if (group_id.startswith(f'{op_id}_') and group_id == group.get('skillGroupId')
                    and re.fullmatch(r'icon_[A-Za-z0-9_]+', icon)):
                icons[group_id] = icon
    return pin, icons


def wiki_image_info(titles, fetcher=fetch_url_curl, *, exact=False):
    """Query endfield.wiki.gg MediaWiki API for the first existing File title."""
    if not titles:
        return None
    query = urllib.parse.urlencode({
        'action': 'query',
        'prop': 'imageinfo',
        'iiprop': 'url|sha1',
        **({} if exact else {'redirects': 1}),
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
        resolved = title if exact else resolve(title)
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
            # itemiconbig exceeds the 1,000-entry GitHub Contents API limit.
            # Fetch the exact ID at the pin and handle a missing file below.
            if directory != ITEM_ICON_DIR and filename not in self.list_dir(directory):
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

    candidates = None
    if category == 'operators':
        candidates = operator_asset_candidates(item)
    elif category == 'splash':
        candidates = [f"{CHARACTER_PORTRAIT_DIR}/{item['id']}.png"]
    elif category == 'gacha':
        candidates = [f"{CHAR_GACHA_DIR}/{item['id']}.png"]
    elif category == 'weapons':
        candidates = [f"{ITEM_ICON_DIR}/{item['id']}.png"]
    elif category in ('gear', 'materials'):
        candidates = [f"{ITEM_ICON_DIR}/{entry['sprite']}.png"]
    elif category == 'skill':
        candidates = [f"{SPRITES_BASE}/skillicon/{entry['sprite']}.png"]
    elif category == 'talent':
        candidates = [f"{SPRITES_BASE}/skillicon/{item['id']}.png"]
    elif category == 'base-skill':
        candidates = [f"{SPRITES_BASE}/spaceship/spaceshipskillicon/{item['id']}.png"]
    elif category == 'icon' and item['id'] in LABEL_SPRITES:
        candidates = [f"{SPRITES_BASE}/{LABEL_SPRITES[item['id']]}"]

    if candidates is not None:
        hit = gh_client.fetch_first(candidates)
        if hit:
            rel_path, commit, raw = hit
            return raw, {
                'source': f'https://github.com/{gh_client.repo}/blob/{commit}/{rel_path}',
                'sha256': hashlib.sha256(raw).hexdigest(),
                '_label': gh_client.repo,
            }
        if category != 'skill' or entry['sprite'] not in SKILL_WIKI_TITLES:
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

    if category in ('potential', 'potential-thumb', 'events'):
        wiki_titles = [entry['wikiTitle']]
    elif category == 'skill':
        wiki_titles = [SKILL_WIKI_TITLES[entry['sprite']]]
    elif category == 'icon':
        wiki_titles = [LABEL_WIKI_TITLES[item['id']]]
    elif category == 'patches':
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


def discover_narrative_art(sources, files, fetcher):
    """Query the Events table behind Event/Narrative, independent of data release timing."""
    query = urllib.parse.urlencode({
        'action': 'cargoquery', 'tables': 'Events', 'fields': 'Event',
        'where': 'Type="Narrative"', 'limit': 500, 'format': 'json',
    })
    rows = json.loads(fetcher(f'{WIKI_API}?{query}'))['cargoquery']
    if not rows or len(rows) >= 500:
        raise ValueError('Empty or potentially truncated narrative event list')
    names = {}
    for row in rows:
        name = row['title']['Event'].strip()
        slug = unicodedata.normalize('NFKD', name).lower().replace("'", '').replace('’', '')
        slug = re.sub('[^a-z0-9]+', '-', slug).strip('-')
        if slug and not re.search(r'[|/\\#]', name):
            names.setdefault(f'endfield/events/{slug}.webp', set()).add(name)

    discovered = {}
    for target, candidates in names.items():
        if len(candidates) != 1:
            continue
        name, = candidates
        big = f'File:{name} narrative event big.png'
        strip = f'File:{name} narrative event.png'
        # Preserve manually mapped paths and never downgrade a full cover.
        if target in files or target in sources:
            if sources.get(target, {}).get('title') != strip:
                continue
            titles = [big]
        else:
            titles = [big, strip]
        hit = wiki_image_info(titles, fetcher=fetcher, exact=True)
        if hit and hit[1]['url'].startswith('https://endfield.wiki.gg/images/'):
            discovered[target] = hit
    return discovered


def sync_endfield_assets(
    data_file,
    root=ROOT,
    dry_run=False,
    refresh_wiki=False,
    stage=False,
    gh_client=None,
    wiki_info_fn=wiki_image_info,
    wiki_fetch_fn=fetch_url_curl,
    reference_file=None,
    table_fetch_fn=fetch_url_curl,
    discover_narratives=False,
):
    """Run the incremental Endfield asset sync and return a structured result dict."""
    root = Path(root)
    data = json.loads(Path(data_file).read_text())
    manifest_path = root / 'asset-manifest.json'
    sources_path = root / 'sources' / 'endfield-assets.json'

    manifest = json.loads(manifest_path.read_text())
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else {}

    if reference_file is None:
        sibling = Path(data_file).with_name('endfield-reference.json')
        reference_file = sibling if sibling.is_file() else None
    reference = json.loads(Path(reference_file).read_text()) if reference_file is not None else None
    entries = collect_entries(data, reference)
    builds_file = Path(data_file).with_name('endfield-builds.json')
    if builds_file.is_file():
        entries.extend(build_entries(json.loads(builds_file.read_text())))
    discoveries = {}
    if discover_narratives:
        try:
            discoveries = discover_narrative_art(sources, manifest['files'], wiki_fetch_fn)
        except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError, AttributeError) as error:
            print(f'::warning::Narrative discovery unavailable, retrying next run ({type(error).__name__})')
    calendar = {**sources, **{path: {'title': hit[0]} for path, hit in discoveries.items()}}
    entries.extend(event_entries(calendar))
    map_lookup = build_map_lookup(data)
    gh_client = gh_client or EndfieldAssetsClient()

    missing = []
    wiki_refresh_candidates = []
    skipped = []

    for entry in entries:
        target = entry['target']
        if target in manifest['files'] and target not in discoveries:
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

    # Each full snapshot and its preview are adjacent. Reuse the same upstream
    # revision and source bytes without retaining an entire gallery in memory.
    @lru_cache(maxsize=1)
    def wiki_lookup(titles):
        return wiki_info_fn(list(titles))

    wiki_download = lru_cache(maxsize=1)(wiki_fetch_fn)
    sprite_cache = {}
    if any(entry['category'] == 'skill' for entry in missing):
        skill_pin, skill_icons = skill_icon_lookup(data_file, table_fetch_fn)
    if any(entry['category'] in ('gear', 'materials') for entry in missing):
        item_pin, items = read_game_table(data_file, 'ItemTable', table_fetch_fn)
    for entry in missing:
        target = entry['target']
        sprite = None
        if entry['category'] == 'skill':
            sprite = skill_icons.get(entry['item']['id'])
        elif entry['category'] in ('gear', 'materials'):
            item_id = entry['item']['id']
            item = items.get(item_id, {})
            if item.get('id') == item_id and re.fullmatch(r'item_[A-Za-z0-9_]+', item.get('iconId') or ''):
                sprite = item['iconId']
        if entry['category'] in ('skill', 'gear', 'materials'):
            if not sprite:
                waiting.append(target)
                continue
            entry['sprite'] = sprite
        if target in discoveries:
            try:
                resolved = resolve_missing_asset(
                    entry, map_lookup, gh_client, wiki_info_fn=lambda _: discoveries[target],
                    wiki_fetch_fn=wiki_download,
                )
            except (OSError, subprocess.SubprocessError, KeyError):
                waiting.append(target)
                continue
        elif sprite in sprite_cache:
            resolved = sprite_cache[sprite]
        else:
            resolved = resolve_missing_asset(
                entry, map_lookup, gh_client,
                wiki_info_fn=lambda titles: wiki_lookup(tuple(titles)),
                wiki_fetch_fn=wiki_download,
            )
            if sprite:
                sprite_cache[sprite] = resolved
        if not resolved:
            waiting.append(target)
            continue
        raw_bytes, metadata = resolved
        prov = dict(metadata)
        if entry['category'] == 'skill':
            prov.update(skillIcon=sprite, growthRevision=skill_pin)
        elif entry['category'] in ('gear', 'materials'):
            prov.update(itemIcon=sprite, itemRevision=item_pin)
        if entry['category'] in ('potential', 'potential-thumb'):
            art = entry['item']
            prov.update(pictureItem=art['id'], pictureTitle=art['title'], potential=art['level'])
            if art.get('artist'):
                prov['artist'] = art['artist']
        label = prov.pop('_label')
        try:
            webp_bytes, (orig_w, orig_h), (out_w, out_h) = convert_image(raw_bytes, entry['category'])
        except (OSError, ValueError, Image.DecompressionBombError):
            if target not in discoveries:
                raise
            waiting.append(target)
            continue
        if target in discoveries:
            is_big = prov['title'].endswith(' narrative event big.png')
            ratio = orig_w / orig_h
            if orig_w < 800 or not (1.7 <= ratio <= 1.85 if is_big else 5 <= ratio <= 6):
                print(f'::warning::Unexpected narrative event artwork dimensions: {target} {orig_w}x{orig_h}')
                waiting.append(target)
                continue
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
        wiki_hit = wiki_lookup((prov['title'],))
        if not wiki_hit:
            skipped.append(target)
            continue
        title, info = wiki_hit
        if info.get('sha1') == prov.get('wikiSha1'):
            skipped.append(target)
            continue
        raw_bytes = wiki_download(info['url'])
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
            **prov,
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
    parser = argparse.ArgumentParser(description='Incrementally sync missing Endfield images.')
    parser.add_argument('--data-file', type=Path, help='Path to arkpedia-data/source/data/endfield-tier-list.json')
    parser.add_argument('--reference-file', type=Path, help='Optional endfield-reference.json (defaults to the file alongside the tier list when present)')
    parser.add_argument('--root', type=Path, default=ROOT, help='Path to arkpedia-image-assets repository root')
    parser.add_argument('--dry-run', action='store_true', help='Report missing assets without fetching or writing files')
    parser.add_argument('--discover-narratives', action='store_true', help='Check the English narrative calendar for new covers and strip upgrades, including in dry runs')
    parser.add_argument('--refresh-wiki', action='store_true', help='Also refresh wiki-backed assets whose wikiSha1 changed')
    parser.add_argument('--stage', action='store_true', help='Stage updated manifest, provenance, and endfield/ assets with git add --sparse')
    args = parser.parse_args(argv)

    data_file = args.data_file or default_data_file(args.root)
    if not data_file.exists():
        raise FileNotFoundError(f'Endfield tier-list data file not found: {data_file}')

    result = sync_endfield_assets(
        data_file=data_file,
        reference_file=args.reference_file,
        root=args.root,
        dry_run=args.dry_run,
        refresh_wiki=args.refresh_wiki,
        discover_narratives=args.discover_narratives,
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
