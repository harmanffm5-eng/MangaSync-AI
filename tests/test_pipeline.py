import importlib.util
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from mangasync.headers import clean_page


class PipelineTests(unittest.TestCase):
    def test_manual_crop_and_all_selected_pages(self):
        # Panel detection is mocked here to test bookkeeping independently of OpenCV.
        if importlib.util.find_spec('cv2') is None:
            sys.modules['cv2'] = types.ModuleType('cv2')
        try:
            from mangasync import pipeline
        finally:
            if getattr(sys.modules.get('cv2'), '__file__', None) is None:
                sys.modules.pop('cv2', None)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pages = root / 'pages'
            pages.mkdir()
            for name in ('1.png', '2.png', '3.png'):
                Image.new('RGB', (100, 150), 'white').save(pages / name)
            audio = root / 'audio.mp3'
            audio.write_bytes(b'audio')
            out = root / 'out'

            def fake_panels(source, dest, direction):
                dest.mkdir(parents=True, exist_ok=True)
                target = dest / 'panel.png'
                shutil.copyfile(source, target)
                return [target]

            def identify(path):
                number = int(path.stem)
                return ('8' if number == 3 else '7', number, 'test')
            events = []
            with patch.object(pipeline, 'identify_chapter_page', side_effect=identify), \
                 patch.object(pipeline, 'detect_panels', side_effect=fake_panels):
                result = pipeline.prepare_chapter(pages, audio, out, chapter_filter='7', run_caption_ocr=False,
                    progress=lambda *args: events.append(args), crop_overrides={'1.png': (0, 10, 100, 150)})
            self.assertEqual(result['page_count'], 2)
            self.assertEqual(result['panel_count'], 2)
            self.assertFalse(result['skipped_files'])
            self.assertTrue((out / 'crop_review.csv').exists())
            self.assertTrue(events)
            with Image.open(out / '_clean_pages' / 'page_00001.png') as im:
                self.assertEqual(im.size, (100, 140))

    def test_invalid_crop_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'source.png'
            Image.new('RGB', (20, 20)).save(source)
            with self.assertRaises(ValueError):
                clean_page(source, Path(temp) / 'out.png', override=(0, 0, 30, 20))
