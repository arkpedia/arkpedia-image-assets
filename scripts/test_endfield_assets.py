import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from PIL import Image

from sync_endfield_assets import (
    CHARICON_DIR,
    LOADING_DIR,
    MONSTERICONBIG_DIR,
    boss_asset_candidates,
    build_map_lookup,
    character_story_wiki_titles,
    convert_image,
    gamemode_wiki_titles,
    map_asset_candidates,
    map_wiki_titles,
    normalize_target,
    operator_asset_candidates,
    patch_wiki_titles,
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
            boss_png = make_png((300, 300), 'RGBA')
            map_png = make_png((2048, 1489), 'RGB', (40, 50, 60))
            patch_png = make_png((1920, 1080), 'RGB', (70, 80, 90))
            cs_png = make_png((900, 352), 'RGBA')
            gm_png = make_png((1600, 900), 'RGB', (90, 80, 70))

            gh_client = FakeEndfieldClient({
                f'{CHARICON_DIR}/icon_chr_0099_newop.png': op_png,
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
            self.assertEqual(len(dry['missing']), 8)
            self.assertEqual(gh_client.calls, [])
            self.assertFalse((root / 'endfield/operators/New Op.webp').exists())

            # Real sync fetches the 7 available targets and leaves 1 waiting.
            res = sync_endfield_assets(
                data_file, root=root, dry_run=False,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(len(res['updated']), 7)
            self.assertEqual(res['waiting'], ['endfield/gamemodes/Unreleased Mode.webp'])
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
            self.assertIn('555me/EndfieldAssets', sources['endfield/operators/New Op.webp']['source'])
            self.assertEqual(sources['endfield/patches/1.8-dawn-of-talos.webp']['wikiSha1'], 'sha1patch')

            # Second run is idempotent: skips all 8 indexed assets, only retries the 1 waiting.
            gh_client.calls.clear()
            res2 = sync_endfield_assets(
                data_file, root=root, dry_run=False,
                gh_client=gh_client, wiki_info_fn=fake_wiki_info, wiki_fetch_fn=wiki_urls.__getitem__,
            )
            self.assertEqual(res2['updated'], [])
            self.assertEqual(len(res2['skipped']), 8)
            self.assertEqual(res2['waiting'], ['endfield/gamemodes/Unreleased Mode.webp'])
            self.assertEqual(gh_client.calls, [])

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
