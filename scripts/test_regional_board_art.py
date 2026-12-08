import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image
import sync_regional_board_art as regional


def picture(colour, width=2048, height=1024):
    encoded = io.BytesIO()
    Image.new('RGB', (width, height), colour).save(encoded, 'PNG')
    return encoded.getvalue()


JP_EVENT, KR_BANNER, MOVED, GONE = picture('red'), picture('blue', 800, 400), picture('green'), picture('white')
REENCODED, ORIGINAL, RECOMPRESSED = picture('yellow'), picture('purple'), picture('orange')
sha = lambda content: hashlib.sha1(content).hexdigest()
md5 = lambda content: hashlib.md5(content).hexdigest()
URLS = {
    'https://ark-jp-static-online.yo-star.com/announce/images/a.png': JP_EVENT,
    'https://ark-kr-static-online-1300509597.yo-star.com/announce/images/b.jpg': KR_BANNER,
    # The board recorded one picture; the host now serves another under that address.
    'https://ark-jp-static-online.yo-star.com/announce/images/moved.png': MOVED,
    # A board address named by its picture's MD5, whose recorded SHA-1 came from another CDN edge's copy.
    f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(REENCODED)}.png': REENCODED,
    f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(GONE)}.png': MOVED,
    # The other encoding of a board file: its MD5 is not the name, its SHA-1 is the recorded one.
    f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(ORIGINAL)}.png': RECOMPRESSED,
}


def fetcher(url):
    if url not in URLS:
        raise subprocess.CalledProcessError(22, ['curl', url])
    return URLS[url]


# The regional schedule as arkpedia-data's regional-schedules stage writes it, cut to the art.
SCHEDULES = {'version': 1, 'servers': {
    'en': {'events': {'[Side Story] Example': {'startAt': 'x'}}},
    'jp': {
        'events': {
            '[Side Story] Example': {'localName': '例', 'art': {'url': 'https://ark-jp-static-online.yo-star.com/announce/images/a.png', 'sha1': sha(JP_EVENT)}},
            # The same picture on two windows is one copy.
            '[Rerun] Example Rerun': {'art': {'url': 'https://ark-jp-static-online.yo-star.com/announce/images/a.png', 'sha1': sha(JP_EVENT)}},
            'Moved': {'art': {'url': 'https://ark-jp-static-online.yo-star.com/announce/images/moved.png', 'sha1': sha(GONE)}},
            'Host down': {'art': {'url': 'https://ark-jp-static-online.yo-star.com/announce/images/down.png', 'sha1': sha(b'down')}},
            'No art': {'localName': '無'},
            'Edge copy': {'art': {'url': f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(REENCODED)}.png', 'sha1': sha(b'edge')}},
            'Renamed': {'art': {'url': f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(GONE)}.png', 'sha1': sha(b'renamed')}},
            'Recompressed': {'art': {'url': f'https://ark-jp-static-online.yo-star.com/announce/images/20260923/{md5(ORIGINAL)}.png', 'sha1': sha(RECOMPRESSED)}},
        },
        'banners': {},
    },
    'kr': {'banners': {'[Limited] Example': {'poolId': 'LIMITED_KR_1_1_1', 'art': {'url': 'https://ark-kr-static-online-1300509597.yo-star.com/announce/images/b.jpg', 'sha1': sha(KR_BANNER)}}}},
}}


class RegionalBoardArtTests(unittest.TestCase):
    def run_sync(self, schedules=SCHEDULES):
        with tempfile.TemporaryDirectory() as temp:
            root, data = Path(temp) / 'images', Path(temp) / 'data'
            root.mkdir()
            (data / 'source/data').mkdir(parents=True)
            (data / 'source/data/regional-schedules.json').write_text(json.dumps(schedules))
            (root / 'asset-manifest.json').write_text(json.dumps({'files': {}}))
            with patch.object(regional, 'ROOT', root):
                first = regional.sync(data, fetcher, stage=False)
                second = regional.sync(data, fetcher, stage=False)
                manifest = json.loads((root / 'asset-manifest.json').read_text())
                sources = json.loads((root / 'sources/regional-board-art.json').read_text())
                sizes = {path: Image.open(root / path).size for path in manifest['files']}
            return first, second, manifest, sources, sizes

    def test_each_picture_is_copied_once_under_its_hash(self):
        (added, skipped), (again, _), manifest, sources, sizes = self.run_sync()
        jp, kr = f'regional-board-art/jp/{sha(JP_EVENT)}.webp', f'regional-board-art/kr/{sha(KR_BANNER)}.webp'
        # Named by the board's SHA-1, the key the data has, whatever encoding the host served.
        others = [f'regional-board-art/jp/{sha(key)}.webp' for key in (GONE, b'edge', b'renamed', RECOMPRESSED)]
        self.assertEqual(sorted(added), sorted([jp, kr, *others]))
        self.assertEqual(again, [], 'a copy is never made twice')
        self.assertEqual(sorted(manifest['files']), sorted([jp, kr, *others]))
        self.assertEqual(sources[jp], {'server': 'jp', 'subject': '[Rerun] Example Rerun', 'url': 'https://ark-jp-static-online.yo-star.com/announce/images/a.png',
            'sha1': sha(JP_EVENT), 'downloaded': {'sha1': sha(JP_EVENT), 'bytes': len(JP_EVENT)}})
        moved = sources[f'regional-board-art/jp/{sha(GONE)}.webp']
        self.assertEqual(moved['downloaded']['sha1'], sha(MOVED), 'what was downloaded is on record')
        # Kept at Global's width; a smaller picture keeps its own.
        self.assertEqual(sizes[jp], (1024, 512))
        self.assertEqual(sizes[kr], (800, 400))

    def test_a_host_that_does_not_answer_or_a_non_picture_is_skipped_not_fatal(self):
        schedules = json.loads(json.dumps(SCHEDULES))
        URLS['https://ark-kr-static-online-1300509597.yo-star.com/announce/images/page.png'] = b'<html>busy</html>'
        schedules['servers']['kr']['banners']['Page'] = {'art': {'url': 'https://ark-kr-static-online-1300509597.yo-star.com/announce/images/page.png', 'sha1': sha(b'page')}}
        (_, skipped), *_ = self.run_sync(schedules)
        self.assertEqual(len(skipped), 2)
        self.assertTrue(any('Host down' in line and 'did not serve' in line for line in skipped))
        self.assertTrue(any('Page' in line and 'not a readable picture' in line for line in skipped))

    def test_art_off_the_servers_hosts_fails(self):
        schedules = json.loads(json.dumps(SCHEDULES))
        schedules['servers']['kr']['banners']['[Limited] Example']['art']['url'] = 'https://example.com/b.jpg'
        with self.assertRaisesRegex(ValueError, "not on the server's own host"):
            self.run_sync(schedules)

    def test_global_and_cn_rows_are_not_this_script(self):
        self.assertEqual(regional.SERVERS, ('jp', 'kr'))


if __name__ == '__main__':
    unittest.main()
