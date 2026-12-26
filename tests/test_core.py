import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from mangasync.sync import align_panels, align_semantic, timing_boundaries
from mangasync.review import read_crop_overrides
from mangasync.timeline import create_fcpxml


class CoreTests(unittest.TestCase):
    def test_ordered_matches_and_interpolation(self):
        panels = [{'ocr_caption_text': 'hello there'}, {'ocr_caption_text': ''},
                  {'ocr_caption_text': 'come back'}]
        words = [{'word': w, 'start': i, 'end': i + .8}
                 for i, w in enumerate('hello there please wait come back'.split())]
        align_panels(panels, words)
        self.assertEqual(panels[2]['audio_start'], 4)
        self.assertEqual(panels[1]['sync_status'], 'interpolated_review')
        self.assertEqual(timing_boundaries(panels, 6, 30), [0, 60, 120, 180])

    def test_positive_frame_lengths(self):
        panels = [{}, {}, {'audio_start': .01}, {'audio_start': .2}, {}]
        bounds = timing_boundaries(panels, 1, 10)
        self.assertTrue(all(b > a for a, b in zip(bounds, bounds[1:])))
        self.assertEqual(bounds[-1], 10)

    def test_optional_semantic_anchor(self):
        panels = [{'ocr_caption_text': 'a flying dragon', 'audio_start': None}]
        words = [{'word': w, 'start': i, 'end': i + .8}
                 for i, w in enumerate('a huge dragon flies over the city'.split())]
        align_semantic(panels, words, lambda texts: [[1.0, 0.0] for _ in texts])
        self.assertEqual(panels[0]['sync_status'], 'semantic_match_review')
        self.assertEqual(panels[0]['audio_start'], 0)

    def test_crop_csv(self):
        data = b'file,left,top,right,bottom\nch\\p1.jpg,0,12,100,200\n'
        self.assertEqual(read_crop_overrides(data)['ch/p1.jpg'], (0, 12, 100, 200))
        with self.assertRaises(ValueError):
            read_crop_overrides(b'file,left,top,right,bottom\nx,abc,1,2,3\n')

    def test_export_structure(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / 'a.jpg').write_bytes(b'placeholder')
            (folder / 'b.jpg').write_bytes(b'placeholder')
            audio = folder / 'chapter.mp3'
            audio.write_bytes(b'placeholder')
            panels = [{'page': 1, 'panel': 1, 'crop_path': 'a.jpg'},
                      {'page': 2, 'panel': 1, 'crop_path': 'b.jpg'}]
            with patch('mangasync.timeline.audio_duration', return_value=10):
                result = create_fcpxml(folder, panels, audio, [], fps=30)
            root = ET.parse(result['fcpxml']).getroot()
            clips = root.findall('.//spine/asset-clip')
            self.assertEqual(len(clips), 2)
            self.assertEqual(clips[0].get('duration'), '150/30s')
            self.assertIsNotNone(clips[0].find('asset-clip'))
            self.assertEqual(len(root.findall('.//resources/asset/media-rep')), 3)
            self.assertTrue((folder / 'MangaSyncAI_Timeline.csv').is_file())


if __name__ == '__main__':
    unittest.main()
