import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from PIL import Image

from sync_endfield_assets import (
    CHARACTER_PORTRAIT_DIR,
    CHAR_GACHA_DIR,
    CHARICON_DIR,
    EndfieldAssetsClient,
    ITEM_ICON_DIR,
    LABEL_SPRITES,
    LABEL_WIKI_TITLES,
    LOADING_DIR,
    MONSTERICONBIG_DIR,
    SPRITES_BASE,
    boss_asset_candidates,
    build_map_lookup,
    build_entries,
    character_story_wiki_titles,
    collect_entries,
    convert_image,
    event_entries,
    gamemode_wiki_titles,
    map_asset_candidates,
    map_wiki_titles,
    normalize_target,
    operator_asset_candidates,
    patch_wiki_titles,
    potential_entries,
    resolve_missing_asset,
    skill_icon_lookup,
    story_asset_candidates,
    story_wiki_titles,
    sync_endfield_assets,
    wiki_image_info,
)


def make_png(size, mode='RGBA', color=(30, 120, 220, 200)):
    image = Image.new(mode, size, color)
    if mode == 'RGBA':
        image.putpixel((0, 0), (0, 0, 0, 0))
    buf = io.BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()


class FakeEndfieldClient:
    def __init__(self, files, commit='b87c1316fd' + '0' * 30):
        self.repo = '555me/EndfieldAssets'
        self.commit = commit
        self.files = dict(files)
        self.calls = []

    def list_dir(self, directory):
        prefix = directory.rstrip('/') + '/'
        return {
            path[len(prefix):]
            for path in self.files
            if path.startswith(prefix) and '/' not in path[len(prefix):]
        }

    def fetch_first(self, candidate_paths):
        self.calls.append(list(candidate_paths))
        for path in candidate_paths:
            if path in self.files:
                return path, self.commit, self.files[path]
        return None


class EndfieldAssetsTests(unittest.TestCase):
    def test_build_gear_and_materials_resolve_shared_inventory_icons_at_the_data_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_file = root / 'endfield-tier-list.json'
            data_file.write_text('{}')
            (root / 'asset-manifest.json').write_text('{"version":1,"files":{}}')
            pin = 'a' * 40
            (root / 'upstream.lock.json').write_text(json.dumps({
                'repositories': {'rmxlinux/EndfieldData': {'commit': pin}},
            }))
            gloves = ['item_equip_t4_suit_usp02_hand_01', 'item_equip_t4_suit_usp02_hand_02']
            exp = 'item_expcard_stage1_high'
            gear = [{'id': key, 'image': f'/endfield/gear/{key}.webp'} for key in gloves]
            (root / 'endfield-builds.json').write_text(json.dumps({
                'gear': gear, 'materials': {exp: {'image': f'/endfield/materials/{exp}.webp'}},
            }))
            table = {key: {'id': key, 'iconId': gloves[0]} for key in gloves}
            table[exp] = {'id': exp, 'iconId': 'item_expcard_2_3'}
            calls = []

            def tables(url):
                calls.append(url)
                return json.dumps(table).encode()

            gh = FakeEndfieldClient({
                f"{ITEM_ICON_DIR}/{row['iconId']}.png": make_png((300, 300)) for row in table.values()
            })
            dry = sync_endfield_assets(data_file, root=root, dry_run=True, table_fetch_fn=tables)
            self.assertEqual(len(dry['missing']), 3)
            self.assertFalse(calls)
            result = sync_endfield_assets(data_file, root=root, gh_client=gh, table_fetch_fn=tables)
            self.assertEqual(result['updated'], dry['missing'])
            self.assertEqual(len(gh.calls), 2)
            self.assertEqual(calls, [f'https://raw.githubusercontent.com/rmxlinux/EndfieldData/{pin}/TableCfg/ItemTable.json'])
            sources = json.loads((root / 'sources/endfield-assets.json').read_text())
            for name in result['updated']:
                icon = table[Path(name).stem]['iconId']
                self.assertEqual(sources[name]['itemIcon'], icon)
                self.assertEqual(sources[name]['itemRevision'], pin)
                self.assertTrue(sources[name]['source'].endswith(f'/itemiconbig/{icon}.png'))
                with Image.open(root / name) as image:
                    self.assertEqual(image.size, (256, 256))
            repeat = sync_endfield_assets(data_file, root=root, table_fetch_fn=lambda _: self.fail('unexpected read'))
            self.assertEqual(repeat['updated'], [])
            with self.assertRaises(ValueError):
                list(build_entries({'gear': [{'id': gloves[0], 'image': gear[1]['image']}], 'materials': {}}))

    def test_base_skill_entries_share_their_spaceship_sprite(self):
        icon = 'facskill_spaceship_manufacture_efficiency'
        image = f'/endfield/base-skill/{icon}.webp'
        track = {'image': image}
        builds = {'gear': [], 'materials': {}, 'upgrades': {'baseSkills': {
            'first': {'base1': track}, 'second': {'base2': track},
        }}}
        entry, = build_entries(builds)
        self.assertEqual(entry['target'], image[1:])
        path = f'{SPRITES_BASE}/spaceship/spaceshipskillicon/{icon}.png'
        png = make_png((100, 100))
        gh = FakeEndfieldClient({path: png})
        raw, meta = resolve_missing_asset(entry, {}, gh)
        self.assertEqual(raw, png)
        self.assertTrue(meta['source'].endswith(f'/{gh.commit}/{path}'))
        track['image'] = '/endfield/base-skill/../invalid.webp'
        with self.assertRaises(ValueError):
            list(build_entries(builds))

    def test_talents_share_the_endministrator_skill_icon_and_validate_sprite_ids(self):
        icon = 'icon_talent_endminm_01'
        image = f'/endfield/talent/{icon}.webp'
        shared = {'talent1': {'image': image}}
        builds = {'gear': [], 'materials': {}, 'upgrades': {'talents': {
            'chr_0002_endminm': shared, 'chr_0003_endminf': shared,
        }}}
        entry, = build_entries(builds)
        self.assertEqual(entry['target'], image[1:])
        path = f'{SPRITES_BASE}/skillicon/{icon}.png'
        png = make_png((38, 50))
        gh = FakeEndfieldClient({path: png})
        raw, meta = resolve_missing_asset(entry, {}, gh)
        self.assertEqual(raw, png)
        self.assertTrue(meta['source'].endswith(f'/{gh.commit}/{path}'))
        shared['talent1']['image'] = '/endfield/talent/facskill_spaceship_invalid.webp'
        with self.assertRaises(ValueError):
            list(build_entries(builds))

    def test_narrative_discovery_waits_for_upload_then_upgrades_strip_without_downgrade(self):
        name = "Tomorrow’s Story: Home!"
        target = 'endfield/events/tomorrows-story-home.webp'
        strip = f'File:{name} narrative event.png'
        cover = f'File:{name} narrative event big.png'
        uploads = {}
        pngs = {}
        names = [name]

        def fetch(url):
            if url in pngs:
                return pngs[url]
            query = parse_qs(urlparse(url).query)
            if query['action'] == ['cargoquery']:
                self.assertEqual(query['where'], ['Type="Narrative"'])
                return json.dumps({'cargoquery': [{'title': {'Event': n}} for n in names]})
            self.assertNotIn('redirects', query)
            return json.dumps({'query': {'pages': {
                title: {'title': title, 'imageinfo': [uploads[title]]}
                for title in query['titles'][0].split('|') if title in uploads
            }}})

        def upload(title, size):
            url = 'https://endfield.wiki.gg/images/' + title
            pngs[url] = make_png(size)
            uploads[title] = {'url': url, 'sha1': hashlib.sha1(pngs[url]).hexdigest()}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / 'endfield-tier-list.json'
            data.write_text('{}')
            (root / 'asset-manifest.json').write_text('{"version":1,"files":{}}')
            sources = root / 'sources/endfield-assets.json'

            def run(**kwargs):
                return sync_endfield_assets(data, root=root, discover_narratives=True,
                                            wiki_fetch_fn=fetch, **kwargs)

            self.assertEqual(run()['updated'], [])
            upload(strip, (1650, 300))
            names.append('Tomorrows Story Home')
            self.assertEqual(run()['updated'], [])  # ambiguous slug
            names.pop()
            self.assertEqual(run(dry_run=True)['missing'], [target])
            self.assertFalse(sources.exists())
            self.assertEqual(run()['updated'], [target])
            self.assertEqual(json.loads(sources.read_text())[target]['title'], strip)
            upload(cover, (900, 1200))
            del pngs[uploads[cover]['url']]
            self.assertEqual(run()['waiting'], [target])
            upload(cover, (900, 1200))
            self.assertEqual(run()['waiting'], [target])
            self.assertEqual(json.loads(sources.read_text())[target]['title'], strip)
            upload(cover, (1600, 900))
            self.assertEqual(run()['updated'], [target])
            self.assertEqual(json.loads(sources.read_text())[target]['title'], cover)
            with Image.open(root / target) as image:
                self.assertEqual(image.size, (1200, 675))
            del uploads[cover]
            self.assertEqual(run()['updated'], [])

    def test_calendar_assets_use_reviewed_titles_and_keep_permit_and_banner_aspects(self):
        banner = 'endfield/events/protocol-pass-shroom-world.webp'
        permit = 'endfield/events/roaming-wilderpaw-permit.webp'
        sources = {
            banner: {'title': 'File:Protocol Pass Shroom World banner.png'},
            permit: {'title': 'File:Roaming Wilderpaw HH Permit.png'},
        }
        for invalid in ({'endfield/events/../bad.webp': sources[banner]}, {permit: {'title': 'File:A|File:B.png'}}):
            with self.assertRaises(ValueError):
                list(event_entries(invalid))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_file = root / 'endfield-tier-list.json'
            data_file.write_text('{}')
            (root / 'asset-manifest.json').write_text('{"version": 1, "files": {}}')
            (root / 'sources').mkdir()
            (root / 'sources/endfield-assets.json').write_text(json.dumps(sources))
            files = {sources[banner]['title']: make_png((1650, 300)),
                     sources[permit]['title']: make_png((256, 256))}

            def lookup(titles):
                title, = titles
                return title, {'url': title, 'sha1': hashlib.sha1(files[title]).hexdigest()}

            def fetch(url):
                if 'cargoquery' in url:
                    raise TimeoutError('Wiki unavailable')
                return files[url]

            result = sync_endfield_assets(data_file, root=root, wiki_info_fn=lookup,
                                          wiki_fetch_fn=fetch, discover_narratives=True)
            self.assertEqual(result['updated'], [banner, permit])
            for target, expected in ((banner, (1200, 218)), (permit, (256, 256))):
                with Image.open(root / target) as img:
                    self.assertEqual(img.size, expected)
            self.assertEqual(sync_endfield_assets(data_file, root=root)['updated'], [])

    def test_normalize_target_accepts_relative_and_pinned_and_rejects_unsafe(self):
        self.assertEqual(
            normalize_target('/endfield/operators/Akekuri.webp'),
            'endfield/operators/Akekuri.webp',
        )
        pinned = 'https://raw.githubusercontent.com/arkpedia/arkpedia-image-assets/' + 'a' * 40 + '/endfield/maps/The%20Hub.webp'
        self.assertEqual(normalize_target(pinned), 'endfield/maps/The Hub.webp')
        for bad in (
            '/event-poster/foo.webp',
            '/endfield/../secret.webp',
            '/endfield/operators/foo.png',
            'https://raw.githubusercontent.com/arkpedia/arkpedia-image-assets/main/endfield/maps/The%20Hub.webp',
        ):
            with self.assertRaises(ValueError):
                normalize_target(bad)

    def test_source_resolution_for_all_categories(self):
        self.assertEqual(
            operator_asset_candidates({'id': 'chr_0040_sweetpie', 'name': 'Kay'}),
            [f'{CHARICON_DIR}/icon_chr_0040_sweetpie.png'],
        )
        boss_paths = boss_asset_candidates(
            {'id': 'eny_0159_mushman', 'name': 'Fungal King Lvl 999'},
            available_files={'eny_0159_mushman_alt.png', 'other.png'},
        )
        self.assertEqual(boss_paths[:2], [
            f'{MONSTERICONBIG_DIR}/eny_0159_mushman.png',
            f'{MONSTERICONBIG_DIR}/monster_icon_eny_0159_mushman_big.png',
        ])
        self.assertIn(f'{MONSTERICONBIG_DIR}/eny_0159_mushman_alt.png', boss_paths)

        maps = [
            {'id': 'map02_lv007', 'name': 'Yinglung Pass'},
            {'id': 'map02_lv008', 'name': 'North Wuling Exclusion Zone'},
            {'id': 'indie_dg016', 'name': 'Suiming'},
        ]
        map_lookup = build_map_lookup({'maps': maps})
        self.assertEqual(
            map_asset_candidates(maps[0])[:2],
            [f'{LOADING_DIR}/bg_loading_map02_lv007_1.png', f'{LOADING_DIR}/bg_loading_map02_lv007.png'],
        )
        self.assertIn('File:Suiming.png', map_wiki_titles(maps[2]))

        story_paths = story_asset_candidates(
            {'id': '1.4-yinglung-pass-north-wuling', 'name': '1.4 Yinglung Pass & North Wuling Exclusion Zone'},
            map_lookup,
        )
        self.assertEqual(story_paths[0], f'{LOADING_DIR}/bg_loading_map02_lv007_1.png')
        self.assertIn(f'{LOADING_DIR}/bg_loading_map02_lv008_1.png', story_paths)
        self.assertIn('File:Suiming.png', story_wiki_titles({'id': '1.5-suiming', 'name': '1.5 Suiming'}))

        self.assertEqual(
            patch_wiki_titles({'id': '1.7', 'title': "Meeting You in the World o'Shrooms", 'name': "1.7 — Meeting You in the World o'Shrooms"})[0],
            "File:Meeting You in the World o'Shrooms version.png",
        )
        self.assertEqual(
            character_story_wiki_titles({'id': 'story-kay', 'name': 'Kay'}),
            ['File:Kay Banner.png', 'File:Kay banner.png'],
        )
        self.assertEqual(
            gamemode_wiki_titles({'id': 'umbral-monument', 'name': 'Umbral Monument'})[:2],
            ['File:Umbral Monument banner.png', 'File:Umbral Monument Banner.png'],
        )

    def test_splash_uses_operator_id_independently_of_icon_and_display_name(self):
        operators = [
            {'id': op_id, 'name': 'Endministrator', 'image': '/endfield/operators/Shared.webp'}
            for op_id in ('chr_0002_endminm', 'chr_0003_endminf')
        ]
        entries = collect_entries({'operators': operators + operators})
        self.assertEqual([entry['target'] for entry in entries], [
            'endfield/operators/Shared.webp',
            'endfield/splash/chr_0002_endminm.webp',
            'endfield/splash/chr_0003_endminf.webp',
            'endfield/gacha/chr_0002_endminm.webp',
            'endfield/gacha/chr_0003_endminf.webp',
        ])
        with self.assertRaises(ValueError):
            collect_entries({'operators': [{'id': '../unsafe'}]})

    def test_item_icon_with_large_directory_uses_pinned_path_directly(self):
        client = EndfieldAssetsClient()
        client._commit = 'b' * 40
        path = f'{ITEM_ICON_DIR}/wpn_sword_0024.png'
        with patch.object(client, 'list_dir', side_effect=AssertionError('truncated listing')), \
                patch('sync_endfield_assets.urllib.request.urlopen', return_value=io.BytesIO(b'asset')) as opened:
            self.assertEqual(client.fetch_first([path]), (path, client.commit, b'asset'))
        self.assertEqual(
            opened.call_args.args[0].full_url,
            f'https://raw.githubusercontent.com/{client.repo}/{client.commit}/{path}',
        )

    def test_potential_entries_distinguish_genders_and_bonus_picture(self):
        ids = ['chr_0002_endminm', 'chr_0003_endminf', 'chr_0004_pelica']
        operators = [{'id': op, 'name': 'Perlica' if op == ids[2] else 'Endministrator'} for op in ids]
        profiles = {op: {'potentialArt': [{'id': f'item_pic_1_{op}', 'level': 1}]} for op in ids}
        profiles[ids[2]]['potentialArt'].append({'id': 'item_pic_1_ex01_chr_0004_pelica', 'level': 1})
        entries = list(potential_entries(operators, profiles))
        self.assertEqual(len(entries), 8)
        self.assertEqual([entry['wikiTitle'] for entry in entries[::2]], [
            'File:Snapshot Endministrator Male 1.png',
            'File:Snapshot Endministrator Female 1.png',
            'File:Snapshot Perlica 1.png',
            'File:Snapshot Perlica 1-1.png',
        ])
        self.assertEqual(entries[-1]['target'], 'endfield/potential/thumb/item_pic_1_ex01_chr_0004_pelica.webp')
        for invalid in ['item_pic_1_chr_0003_endminf', 'item_pic_3_chr_0002_endminm', '../unsafe']:
            profiles[ids[0]]['potentialArt'][0]['id'] = invalid
            with self.assertRaises(ValueError):
                list(potential_entries(operators, profiles))
        with self.assertRaises(ValueError):
            convert_image(make_png((1024, 512)), 'potential')

    def test_potential_thumbnail_shares_the_full_image_and_refreshes_with_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            op = 'chr_0004_pelica'
            item = {'id': f'item_pic_1_{op}', 'level': 1, 'title': 'The Guide', 'artist': 'STAR影法师'}
            data_file = root / 'endfield-tier-list.json'
            data_file.write_text(json.dumps({'operators': [{'id': op, 'name': 'Perlica'}]}))
            (root / 'endfield-reference.json').write_text(json.dumps({'operators': {op: {'potentialArt': [item]}}}))
            existing = {f'endfield/icon/{key}.webp': {} for key in (*LABEL_SPRITES, *LABEL_WIKI_TITLES)}
            existing[f'endfield/splash/{op}.webp'] = {}
            existing[f'endfield/gacha/{op}.webp'] = {}
            (root / 'asset-manifest.json').write_text(json.dumps({'version': 1, 'files': existing}))
            reads = []

            def fetch(url):
                reads.append(url)
                return make_png((1920, 1080), 'RGB', (32, 84, 160))

            def lookup(titles):
                self.assertEqual(titles, ['File:Snapshot Perlica 1.png'])
                return titles[0], {'url': 'https://endfield.wiki.gg/images/mock.png', 'sha1': revision}

            for revision in ('v1', 'v2'):
                result = sync_endfield_assets(data_file, root=root, refresh_wiki=True,
                                              wiki_info_fn=lookup, wiki_fetch_fn=fetch)
                self.assertEqual(len(result['updated']), 2)
                self.assertEqual(len(reads), 1)
                reads.clear()
                sources = json.loads((root / 'sources/endfield-assets.json').read_text())
                for target, size in zip(result['updated'], [(1920, 1080), (192, 108)]):
                    self.assertEqual(sources[target]['wikiSha1'], revision)
                    self.assertEqual(sources[target]['artist'], item['artist'])
                    with Image.open(root / target) as img:
                        self.assertEqual(img.size, size)
            self.assertEqual(sync_endfield_assets(data_file, root=root)['updated'], [])

    def test_skill_icons_follow_locked_group_ids_and_share_sprite_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pin = 'f' * 40
            (root / 'upstream.lock.json').write_text(json.dumps({
                'repositories': {'rmxlinux/EndfieldData': {'commit': pin}},
            }))
            data_file = root / 'endfield-tier-list.json'
            ops = ['chr_0002_endminm', 'chr_0003_endminf']
            groups = {'NormalAttack': 'icon_attack_sword', 'NormalSkill': 'icon_skill_endmin_01'}
            data_file.write_text(json.dumps({'operators': [
                {'id': op, 'details': {'skills': [{'id': f'{op}_{kind}'} for kind in groups]}}
                for op in ops
            ]}))
            (root / 'asset-manifest.json').write_text(json.dumps({
                'version': 1, 'files': {f'endfield/{folder}/{op}.webp': {} for op in ops for folder in ('splash', 'gacha')},
            }))
            growth = {op: {'skillGroupMap': {
                f'{op}_{kind}': {'skillGroupId': f'{op}_{kind}', 'icon': sprite}
                for kind, sprite in groups.items()
            }} for op in ops}

            def tables(url):
                self.assertEqual(url, f'https://raw.githubusercontent.com/rmxlinux/EndfieldData/{pin}/TableCfg/CharGrowthTable.json')
                return json.dumps(growth).encode()

            png = make_png((82, 90), 'RGBA', (255, 255, 255, 255))
            gh = FakeEndfieldClient({f'{SPRITES_BASE}/skillicon/icon_attack_sword.png': png})

            def wiki(titles):
                self.assertEqual(titles, ['File:Skill-Endmin.png'])
                return titles[0], {'url': 'https://endfield.wiki.gg/images/Skill-Endmin.png', 'sha1': 'v1'}

            result = sync_endfield_assets(data_file, root=root, gh_client=gh, table_fetch_fn=tables,
                                          wiki_info_fn=wiki, wiki_fetch_fn=lambda _: png)
            self.assertEqual(len(result['updated']), 4)
            self.assertEqual(len(gh.calls), 2)
            sources = json.loads((root / 'sources/endfield-assets.json').read_text())
            for op in ops:
                base = sources[f'endfield/skill/{op}_NormalAttack.webp']
                self.assertEqual(base['skillIcon'], 'icon_attack_sword')
                self.assertEqual(base['growthRevision'], pin)
                self.assertTrue(base['source'].endswith('/skillicon/icon_attack_sword.png'))
                self.assertEqual(sources[f'endfield/skill/{op}_NormalSkill.webp']['title'], 'File:Skill-Endmin.png')
            # Indexed skill groups need no network reads, even without a local copy of the table.
            repeat = sync_endfield_assets(data_file, root=root, table_fetch_fn=lambda _: self.fail('unexpected read'))
            self.assertEqual(repeat['updated'], [])

            # A missing or foreign group must not inherit another operator's icon.
            growth[ops[0]]['skillGroupMap'][f'{ops[0]}_NormalSkill']['skillGroupId'] = f'{ops[1]}_NormalSkill'
            self.assertNotIn(f'{ops[0]}_NormalSkill', skill_icon_lookup(data_file, tables)[1])
            with self.assertRaises(ValueError):
                collect_entries({'operators': [{'id': ops[0], 'details': {'skills': [{'id': '../other'}]}}]})

    def test_optional_reference_art_uses_exact_inventory_and_label_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'asset-manifest.json').write_text('{"version":1,"files":{}}')
            data_file = root / 'endfield-tier-list.json'
            data_file.write_text('{}')
            self.assertEqual(sync_endfield_assets(data_file, root=root, dry_run=True)['total'], 0)

            def weapon(item_id):
                return {'id': item_id, 'image': f'/endfield/weapons/{item_id}.webp'}

            valid = weapon('wpn_sword_0024')
            reference = {'weapons': [
                valid, valid,
                {**weapon('wpn_sword_0021'), 'isStoryWeapon': True},
                weapon('wpn_sword_0021_ink'), weapon('wpn_dummy_0001'), weapon('wpn_sword_0000'),
                {**weapon('wpn_funnel_0001'), 'isDummy': True},
                {**weapon('wpn_lance_0005'), 'image': '/endfield/weapons/unrelated.webp'},
                weapon('../bad'), {}, None,
            ]}
            reference_file = root / 'endfield-reference.json'
            reference_file.write_text(json.dumps(reference))
            pending = sync_endfield_assets(data_file, root=root, dry_run=True, reference_file=reference_file)
            self.assertEqual(len(pending['missing']), 1 + len(LABEL_SPRITES) + len(LABEL_WIKI_TITLES))

            inventory = make_png((254, 249))
            icon = make_png((26, 20), 'RGBA', (255, 255, 255, 255))
            files = {f'{SPRITES_BASE}/{path}': icon for path in LABEL_SPRITES.values()}
            files[f'{ITEM_ICON_DIR}/wpn_sword_0024.png'] = inventory
            gh = FakeEndfieldClient(files)

            def wiki_info(titles):
                self.assertIn(titles[0], LABEL_WIKI_TITLES.values())
                return titles[0], {'url': 'https://endfield.wiki.gg/images/mock.png', 'sha1': 'revision'}

            result = sync_endfield_assets(data_file, root=root, gh_client=gh, wiki_info_fn=wiki_info, wiki_fetch_fn=lambda _: icon)
            self.assertEqual(set(result['updated']), set(pending['missing']))
            self.assertEqual(result['waiting'], [])
            sources = json.loads((root / 'sources' / 'endfield-assets.json').read_text())
            self.assertEqual(sources['endfield/icon/weapon-greatsword.webp']['title'], 'File:Great Sword.png')
            self.assertTrue(sources['endfield/icon/profession-guard.webp']['source'].endswith('/charprofessionicon/icon_profession_0.png'))
            self.assertTrue(sources['endfield/icon/element-electric.webp']['source'].endswith('/elementicon/icon_charattrtype_pulse.png'))
            self.assertTrue(sources['endfield/icon/stat-intellect.webp']['source'].endswith('/attributeicon/icon_attribute_wisd.png'))
            self.assertTrue(sources['endfield/icon/brand-endfield.webp']['source'].endswith('/prts/icon/prts_archive_Endfiled.png'))
            self.assertEqual(sources[valid['image'][1:]]['sha256'], hashlib.sha256(inventory).hexdigest())
            with Image.open(root / 'endfield/icon/weapon-artsunit.webp') as art:
                self.assertEqual(art.size, (26, 26))
                self.assertEqual(art.getbbox(), (0, 3, 26, 23))
            with Image.open(root / valid['image'][1:]) as art:
                self.assertEqual(art.size, (254, 249))
            self.assertEqual(sync_endfield_assets(data_file, root=root, dry_run=True)['missing'], [])

    def test_wiki_image_info_follows_redirects_and_preserves_candidate_priority(self):
        response = {
            'query': {
                'normalized': [{'from': 'File:New_Patch_version.png', 'to': 'File:New Patch version.png'}],
                'redirects': [{'from': 'File:New Patch version.png', 'to': 'File:New Patch Version.png'}],
                'pages': {
                    '1': {'title': 'File:New Patch Version.png', 'imageinfo': [{'url': 'https://endfield.wiki.gg/images/a.png', 'sha1': 'aaa'}]},
                    '2': {'title': 'File:New Patch banner.png', 'imageinfo': [{'url': 'https://endfield.wiki.gg/images/b.png', 'sha1': 'bbb'}]},
                },
            }
        }
        hit = wiki_image_info(
            ['File:Missing.png', 'File:New_Patch_version.png', 'File:New Patch banner.png'],
            fetcher=lambda _url: json.dumps(response).encode(),
        )
        self.assertEqual(hit, ('File:New_Patch_version.png', {'url': 'https://endfield.wiki.gg/images/a.png', 'sha1': 'aaa'}))

    def test_convert_image_dimensions_and_transparency(self):
        # Small operator icon is kept without upscaling and keeps alpha.
        op_webp, orig, out = convert_image(make_png((150, 210), 'RGBA'), 'operators')
        self.assertEqual((orig, out), ((150, 210), (150, 210)))
        decoded = Image.open(io.BytesIO(op_webp))
        self.assertEqual(decoded.size, (150, 210))
        self.assertEqual(decoded.getpixel((0, 0))[3], 0)

        # Full illustrations keep the entire canvas and transparency.
        splash = make_png((640, 850), 'RGBA', (60, 80, 120, 255))
        webp, orig, out = convert_image(splash, 'splash')
        self.assertEqual((orig, out), ((640, 850), (640, 850)))
        with Image.open(io.BytesIO(webp)) as art:
            self.assertEqual(art.getchannel('A').getextrema(), (0, 255))
        with self.assertRaises(ValueError):
            convert_image(make_png((600, 600), 'RGB', (10, 20, 30)), 'splash')
        with self.assertRaises(ValueError):
            convert_image(make_png((600, 600), 'RGBA', (0, 0, 0, 0)), 'splash')

        # Oversized boss icon scales down into 256x256 bounding box.
        _, _, boss_out = convert_image(make_png((512, 512), 'RGBA'), 'bosses')
        self.assertEqual(boss_out, (256, 256))

        # Character story banner is resized to exact 900x352 RGBA.
        cs_webp, _, cs_out = convert_image(make_png((1800, 704), 'RGBA'), 'character-stories')
        self.assertEqual(cs_out, (900, 352))
        self.assertEqual(Image.open(io.BytesIO(cs_webp)).mode, 'RGBA')

        # Widescreen map/patch/gamemode scales down to 1200px wide proportionally.
        _, _, map_out = convert_image(make_png((2048, 1489), 'RGB', (10, 20, 30)), 'maps')
        self.assertEqual(map_out, (1200, 872))
        _, _, patch_out = convert_image(make_png((1920, 1080), 'RGB', (10, 20, 30)), 'patches')
        self.assertEqual(patch_out, (1200, 675))

    def test_sync_endfield_assets_incremental_idempotent_and_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'sources').mkdir(parents=True)
            existing_target = 'endfield/operators/Existing.webp'
            legacy_target = 'endfield/gamemodes/Legacy Curated.webp'
            manifest = {
                'version': 1,
                'files': {
                    existing_target: {'bytes': 12, 'sha256': '0' * 64, 'width': 150, 'height': 210},
                    legacy_target: {'bytes': 34, 'sha256': '1' * 64, 'width': 1200, 'height': 675},
                },
            }
            (root / 'asset-manifest.json').write_text(json.dumps(manifest, separators=(',', ':')) + '\n')
            (root / 'sources' / 'endfield-assets.json').write_text(json.dumps({
                existing_target: {'source': 'existing', 'sha256': 'a' * 64, 'processing': 'kept'},
            }, indent=2) + '\n')

            data = {
                'operators': [
                    {'id': 'chr_0001_exist', 'name': 'Existing', 'image': f'/{existing_target}'},
                    {'id': 'chr_0099_newop', 'name': 'New Op', 'image': '/endfield/operators/New Op.webp'},
                ],
                'bosses': [
                    {'id': 'eny_0200_newboss', 'name': 'New Boss', 'image': '/endfield/bosses/New Boss.webp'},
                ],
                'maps': [
                    {'id': 'map03_lv001', 'name': 'New Valley', 'image': '/endfield/maps/New Valley.webp'},
                ],
                'stories': [
                    {'id': '1.8-new-valley', 'version': '1.8', 'name': '1.8 New Valley', 'image': '/endfield/stories/1.8-new-valley.webp'},
                ],
                'patches': [
                    {'id': '1.8', 'version': '1.8', 'title': 'Dawn of Talos', 'name': '1.8 — Dawn of Talos', 'image': '/endfield/patches/1.8-dawn-of-talos.webp'},
                ],
                'characterStories': [
                    {'id': 'story-new-op', 'name': 'New Op', 'image': '/endfield/character-stories/New Op.webp'},
                ],
                'gamemodes': [
                    {'id': 'new-mode', 'name': 'New Mode', 'image': '/endfield/gamemodes/New Mode.webp'},
                    {'id': 'unreleased-mode', 'name': 'Unreleased Mode', 'image': '/endfield/gamemodes/Unreleased Mode.webp'},
                ],
            }
            data_file = root / 'endfield-tier-list.json'
            data_file.write_text(json.dumps(data))

            op_png = make_png((150, 210), 'RGBA')
            art_png = make_png((600, 450), 'RGBA', (20, 60, 80, 255))
            boss_png = make_png((300, 300), 'RGBA')
            map_png = make_png((2048, 1489), 'RGB', (40, 50, 60))
            patch_png = make_png((1920, 1080), 'RGB', (70, 80, 90))
            cs_png = make_png((900, 352), 'RGBA')
            gm_png = make_png((1600, 900), 'RGB', (90, 80, 70))

            gh_client = FakeEndfieldClient({
                f'{CHARICON_DIR}/icon_chr_0099_newop.png': op_png,
                f'{CHARACTER_PORTRAIT_DIR}/chr_0001_exist.png': art_png,
                f'{MONSTERICONBIG_DIR}/monster_icon_eny_0200_newboss_big.png': boss_png,
                f'{LOADING_DIR}/bg_loading_map03_lv001_1.png': map_png,
            })

            wiki_catalog = {
                'File:Dawn of Talos version.png': ('https://endfield.wiki.gg/images/Dawn.png', 'sha1patch', patch_png),
                'File:New Op Banner.png': ('https://endfield.wiki.gg/images/NewOp.png', 'sha1cs', cs_png),
                'File:New Mode banner.png': ('https://endfield.wiki.gg/images/NewMode.png', 'sha1gm', gm_png),
            }
            wiki_urls = {url: raw for url, _sha1, raw in wiki_catalog.values()}

            def fake_wiki_info(titles):
                for title in titles:
                    if title in wiki_catalog:
                        url, sha1, _raw = wiki_catalog[title]
                        return title, {'url': url, 'sha1': sha1}
                return None

            # Dry-run should not write files or invoke fetchers.
            dry = sync_endfield_assets(
                data_file, root=root, dry_run=True,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(dry['skipped'], [existing_target])
            self.assertEqual(len(dry['missing']), 12)
            self.assertEqual(gh_client.calls, [])
            self.assertFalse((root / 'endfield/operators/New Op.webp').exists())

            # Existing icon gets its splash. The new operator's art is not available yet.
            res = sync_endfield_assets(
                data_file, root=root, dry_run=False,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(len(res['updated']), 8)
            self.assertEqual(res['waiting'], [
                'endfield/splash/chr_0099_newop.webp',
                'endfield/gacha/chr_0001_exist.webp',
                'endfield/gacha/chr_0099_newop.webp',
                'endfield/gamemodes/Unreleased Mode.webp',
            ])
            self.assertEqual(res['skipped'], [existing_target])

            updated_manifest = json.loads((root / 'asset-manifest.json').read_text())
            # Existing and legacy curated entries are untouched (never deleted or overwritten).
            self.assertEqual(updated_manifest['files'][existing_target]['sha256'], '0' * 64)
            self.assertIn(legacy_target, updated_manifest['files'])
            # Newly added files exist on disk and match manifest hashes/dimensions.
            for target in res['updated']:
                raw_out = (root / target).read_bytes()
                row = updated_manifest['files'][target]
                self.assertEqual(row['bytes'], len(raw_out))
                self.assertEqual(row['sha256'], hashlib.sha256(raw_out).hexdigest())
                with Image.open(io.BytesIO(raw_out)) as im:
                    self.assertEqual((row['width'], row['height']), im.size)

            sources = json.loads((root / 'sources' / 'endfield-assets.json').read_text())
            self.assertEqual(sources[existing_target]['processing'], 'kept')
            art = sources['endfield/splash/chr_0001_exist.webp']
            self.assertEqual(art['sha256'], hashlib.sha256(art_png).hexdigest())
            self.assertEqual(
                art['source'],
                f'https://github.com/{gh_client.repo}/blob/{gh_client.commit}/{CHARACTER_PORTRAIT_DIR}/chr_0001_exist.png',
            )
            self.assertIn('555me/EndfieldAssets', sources['endfield/operators/New Op.webp']['source'])
            self.assertEqual(sources['endfield/patches/1.8-dawn-of-talos.webp']['wikiSha1'], 'sha1patch')

            # Second run skips all 9 indexed assets and only retries the 4 waiting.
            gh_client.calls.clear()
            res2 = sync_endfield_assets(
                data_file, root=root, dry_run=False,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(res2['updated'], [])
            self.assertEqual(len(res2['skipped']), 9)
            self.assertEqual(res2['waiting'], res['waiting'])
            self.assertEqual(gh_client.calls, [
                [f'{CHARACTER_PORTRAIT_DIR}/chr_0099_newop.png'],
                [f'{CHAR_GACHA_DIR}/chr_0001_exist.png'],
                [f'{CHAR_GACHA_DIR}/chr_0099_newop.png'],
            ])

            # --refresh-wiki re-fetches only when wikiSha1 changes.
            new_patch_png = make_png((2560, 1440), 'RGB', (200, 10, 10))
            wiki_catalog['File:Dawn of Talos version.png'] = (
                'https://endfield.wiki.gg/images/Dawn_v2.png',
                'sha1patch_v2',
                new_patch_png,
            )
            wiki_urls['https://endfield.wiki.gg/images/Dawn_v2.png'] = new_patch_png
            res3 = sync_endfield_assets(
                data_file, root=root, dry_run=False, refresh_wiki=True,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(res3['updated'], ['endfield/patches/1.8-dawn-of-talos.webp'])
            sources_after = json.loads((root / 'sources' / 'endfield-assets.json').read_text())
            self.assertEqual(sources_after['endfield/patches/1.8-dawn-of-talos.webp']['wikiSha1'], 'sha1patch_v2')


if __name__ == '__main__':
    unittest.main()
