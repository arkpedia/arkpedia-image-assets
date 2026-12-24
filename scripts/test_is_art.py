import io
import unittest
from PIL import Image
from sync_is_art import candidates, cg_ids, convert, icon_ids, size_limit, ART, AVG, CC, MATRIX, UI, PHANTOM

class IsArtTests(unittest.TestCase):
    def test_phantom_static_menu_keeps_both_full_size_halves(self):
        tree = [{'path': PHANTOM + '/' + name + '.png', 'type': 'blob', 'sha': name}
                for name in ('rg1_mode_bg1', 'rg1_mode_bg2', 'other')]
        result = candidates({'cn': {'tree': []}, 'en': {'commit': 'e' * 40, 'tree': tree}}, set())
        self.assertEqual(sorted(result), [f'content-art/integrated-strategies/topics/rogue_1/modecommon/bg/rg1_mode_bg{i}.webp' for i in (1, 2)])
        self.assertTrue(all(size_limit(target) >= 960 for target in result))

    def test_global_sprite_replaces_the_same_cn_path_and_cn_only_remains(self):
        def item(name, sha): return {'path': ART + '/itempic/' + name + '.png', 'type': 'blob', 'sha': sha}
        snapshots = {'cn': {'commit': 'c' * 40, 'tree': [item('shared', 'cn'), item('future', 'future')]}, 'en': {'commit': 'e' * 40, 'tree': [item('shared', 'en')]}}
        result = candidates(snapshots, {'shared', 'future'})
        self.assertEqual(result['content-art/integrated-strategies/itempic/shared.webp']['sourceRegion'], 'en')
        self.assertEqual(result['content-art/integrated-strategies/itempic/future.webp']['sourceRegion'], 'cn')

    def test_native_ids_not_translated_display_names_select_squad_and_mechanic_art(self):
        data = {'name': 'Not an asset ID', 'iconId': 'rogue_3_band_1', 'mechanics': [{'iconId': 'pic_rogue_3_chaos_1'}]}
        entries = [{'path': UI + '/rogue_3/init/initreliciconpic/rogue_3_band_1.png', 'type': 'blob', 'sha': 'a'}, {'path': UI + '/rogue_3/misc/not_an_icon.png', 'type': 'blob', 'sha': 'b'}]
        result = candidates({'cn': {'commit': 'c' * 40, 'tree': entries}, 'en': {'commit': 'e' * 40, 'tree': []}}, icon_ids(data))
        self.assertEqual(len(result), 1)
        self.assertIn('content-art/integrated-strategies/topics/rogue_3/init/initreliciconpic/rogue_3_band_1.webp', result)

    def test_small_native_icons_are_not_upscaled_and_transparency_survives(self):
        image = Image.new('RGBA', (64, 32), (0, 0, 0, 0)); image.putpixel((20, 20), (255, 0, 0, 255))
        buf = io.BytesIO(); image.save(buf, 'PNG')
        content, size = convert(buf.getvalue())
        self.assertEqual(size, (64, 32))
        self.assertEqual(Image.open(io.BytesIO(content)).getpixel((0, 0))[3], 0)

    def test_coins_endings_key_art_and_contract_art_are_selected_by_native_id(self):
        table = {'details': {'rogue_5': {'endings': {'e1': {'id': 'e1', 'bgId': 'pic_rogue_5_47'}}}}, 'modules': {'rogue_5': {'copper': {'copperData': {'x_a': {'groupId': 'rogue_5_copper_B_01'}, 'other': {'groupId': 'rogue_5_nextlevel_1'}}}}}}
        self.assertEqual(icon_ids(table), {'rogue_5_copper_b_01'})
        self.assertEqual(cg_ids(table), {'pic_rogue_5_47'})
        def blob(path): return {'path': path, 'type': 'blob', 'sha': path}
        tree = [blob(ART + '/itempic/rogue_5_copper_b_01.png'), blob(AVG + '/pic_rogue_5_47.png'), blob(AVG + '/unrelated_story.png'),
                blob(UI + '/rogue_5_update/entrykeyvisuals/rogue_kv_default/bg.png'), blob(CC + '/runeicon/g_char_atk_1.png'), blob(CC + '/shopback/normal_common.png')]
        result = candidates({'cn': {'commit': 'c' * 40, 'tree': tree}, 'en': {'commit': 'e' * 40, 'tree': tree[:1]}}, icon_ids(table), cg_ids(table))
        self.assertEqual(sorted(result), [
            'content-art/contingency-contract/runeicon/g_char_atk_1.webp',
            'content-art/integrated-strategies/cg/pic_rogue_5_47.webp',
            'content-art/integrated-strategies/itempic/rogue_5_copper_b_01.webp',
            'content-art/integrated-strategies/topics/rogue_5_update/entrykeyvisuals/rogue_kv_default/bg.webp'])
        self.assertEqual(result['content-art/integrated-strategies/itempic/rogue_5_copper_b_01.webp']['sourceRegion'], 'en')
        self.assertEqual(size_limit('content-art/integrated-strategies/topics/rogue_5_update/entrykeyvisuals/rogue_kv_default/bg.webp'), 1600)
        self.assertEqual(size_limit('content-art/integrated-strategies/cg/pic_rogue_5_47.webp'), 1280)
        self.assertEqual(size_limit('content-art/contingency-contract/runeicon/g_char_atk_1.webp'), 192)

    def test_matrix_glyphs_join_the_contract_glyphs_and_its_pictures_are_flattened(self):
        def blob(path): return {'path': path, 'type': 'blob', 'sha': path}
        tree = [blob(MATRIX + '/runeicons/r_char_cost_2.png'), blob(MATRIX + '/seasonpics/recalrune_season_1/level_recalrune_01-01.png'),
                blob(MATRIX + '/seasonpics/recalrune_season_1/recalrune_season_1.png'), blob(MATRIX + '/camplogos/logo_yan.png')]
        result = candidates({'cn': {'commit': 'c' * 40, 'tree': tree}, 'en': {'commit': 'e' * 40, 'tree': tree[:1]}}, set())
        self.assertEqual(sorted(result), [
            'content-art/contingency-contract/recalrune/level_recalrune_01-01.webp',
            'content-art/contingency-contract/recalrune/recalrune_season_1.webp',
            'content-art/contingency-contract/runeicon/r_char_cost_2.webp'])
        self.assertEqual(result['content-art/contingency-contract/runeicon/r_char_cost_2.webp']['sourceRegion'], 'en')
        self.assertEqual(result['content-art/contingency-contract/recalrune/recalrune_season_1.webp']['sourceRegion'], 'cn')
        self.assertEqual(size_limit('content-art/contingency-contract/runeicon/r_char_cost_2.webp'), 192)
        self.assertEqual(size_limit('content-art/contingency-contract/recalrune/recalrune_season_1.webp'), 640)

    def test_native_stage_art_and_global_promotion_keep_cn_provenance(self):
        from sync_is_art import stage_target, with_original, TOWER, SANDBOX, SANDBOX_MAPS
        self.assertEqual(stage_target(TOWER + '/towerbkg/bkg_tower_n_21.png'), 'content-art/tower_n_21.webp')
        self.assertEqual(stage_target(SANDBOX + '/topics/[uc]sandbox_2/topic_res_holder/perm_mode_entry.png'), 'content-art/sandbox_2.webp')
        self.assertEqual(stage_target(SANDBOX_MAPS + '/topics/[uc]sandbox_2/mappreview/s2_16.png'),
                         'content-art/sandbox_2/mappreview/s2_16.webp')
        self.assertIsNone(stage_target(SANDBOX_MAPS + '/common/mappreview/frame.png'))
        cn = dict(sourceRegion='cn', sourcePath='badge.png', sourceBlob='c', sourceCommit='1')
        en = dict(sourceRegion='en', sourcePath='badge.png', sourceBlob='e', sourceCommit='2')
        promoted = with_original(en, cn, dict(cn, sourceCommit='3'))
        self.assertEqual(promoted, dict(en, originalCN=cn))
        self.assertEqual(with_original(cn, promoted, cn), promoted)
        self.assertEqual(with_original(dict(en, sourceCommit='4'), promoted, cn), promoted)


    def test_stronghold_uses_native_icon_ids_and_rejects_duplicate_targets(self):
        from sync_is_art import STRONGHOLD, STRONGHOLD_OUTER, stage_target
        paths = {
            STRONGHOLD + '/bandicon/icon_bldsk.png': 'stronghold-stratagems/band_bldsk.webp',
            STRONGHOLD + '/bondicon/icon_yanship.png': 'alliance-icons/yanship.webp',
            STRONGHOLD + '/shopitemicon/trap_1056_acarm056.png': 'stronghold-items/acarm056.webp',
            STRONGHOLD_OUTER + '/enemytypeicon/fly_icon.png': 'stronghold-types/fly.webp',
        }
        for path, expected in paths.items():
            self.assertEqual(stage_target(path), expected)
        self.assertIsNone(stage_target(STRONGHOLD + '/garrisontypeicon/fly_icon.png'))
        self.assertIsNone(stage_target(STRONGHOLD + '/bandicon/icon_narant 1.png'))
        def trap(number):
            return {'type': 'blob', 'path': f'{STRONGHOLD}/shopitemicon/trap_{number}_acarm056.png', 'sha': str(number)}
        en = {'commit': 'e', 'tree': [trap(1056)]}
        cn = {'commit': 'c', 'tree': [trap(2056)]}
        self.assertEqual(candidates({'cn': cn, 'en': en}, set())['stronghold-items/acarm056.webp']['sourceRegion'], 'en')
        en['tree'].append(trap(3056))
        with self.assertRaisesRegex(ValueError, 'Conflicting native sprites'):
            candidates({'cn': cn, 'en': en}, set())


if __name__ == '__main__': unittest.main()
