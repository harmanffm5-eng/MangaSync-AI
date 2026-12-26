"""Detect removable chapter/page labels in outer page bands."""
import os
import re
from pathlib import Path
from PIL import Image, ImageOps


def ocr_engine():
    os.environ.setdefault('OMP_THREAD_LIMIT', '1')
    import pytesseract
    if os.environ.get('TESSERACT_CMD'):
        pytesseract.pytesseract.tesseract_cmd = os.environ['TESSERACT_CMD']
    return pytesseract


def clean_page(source: Path, destination: Path, chapter=None, page=None, override=None):
    """Trim outer label bands only when an explicit label is detected.

    Return crop coordinates and a review note. Never remove isolated numbers
    from speech bubbles or guess boundaries in the middle of the artwork.
    """
    with Image.open(source) as original:
        im = ImageOps.exif_transpose(original).convert('RGB')
    w, h = im.size
    if override is not None:
        left, top, right, bottom = map(int, override)
        if not (0 <= left < right <= w and 0 <= top < bottom <= h):
            raise ValueError(f'Invalid crop coordinates for {source.name}: {override}, image size {w}x{h}')
        destination.parent.mkdir(parents=True, exist_ok=True)
        im.crop((left, top, right, bottom)).save(destination, 'PNG')
        return {'box': [left, top, right, bottom], 'labels': [], 'status': 'manual_override', 'size': [w, h]}
    top, bottom = 0, h
    labels = []
    note = 'no_explicit_edge_label'
    try:
        engine = ocr_engine()
        band = max(1, round(h * .07))
        for side, box in [('top', (0, 0, w, band)), ('bottom', (0, h-band, w, h))]:
            strip = im.crop(box)
            scale = min(2.0, 2200 / max(1, strip.width))
            if scale != 1:
                strip = strip.resize((max(1, round(strip.width*scale)), max(1, round(strip.height*scale))))
            data = engine.image_to_data(ImageOps.autocontrast(strip.convert('L')),
                config='--psm 11', output_type=engine.Output.DICT, timeout=20)
            lines = {}
            for i, word in enumerate(data['text']):
                if not word.strip():
                    continue
                key = (data['block_num'][i], data['par_num'][i], data['line_num'][i])
                lines.setdefault(key, []).append(i)
            for ids in lines.values():
                text = ' '.join(data['text'][i] for i in ids)
                numeric_label = text.strip().isdigit() and text.strip() in {str(v) for v in (chapter, page) if v is not None}
                if not numeric_label and not re.search(r'\b(?:[CG]?H[A4]P(?:T[EI][RK]|TER|TEK)?|ch|[PVW]A[G6][EFK]?|pg|episode|ep)\.?\s*[:#-]?\s*[0-9OoIl]+', text, re.I):
                    continue
                y0 = min(data['top'][i] for i in ids) / scale + box[1]
                y1 = max(data['top'][i]+data['height'][i] for i in ids) / scale + box[1]
                pad = max(3, round(h*.003))
                # Only remove labels close to the outside edge.
                if side == 'top' and y0 < h*(.03 if numeric_label else .06):
                    top = max(top, min(band, round(y1)+pad))
                    labels.append(text)
                elif side == 'bottom' and y1 > h*(.97 if numeric_label else .94):
                    bottom = min(bottom, max(h-band, round(y0)-pad))
                    labels.append(text)
        if labels:
            note = 'edge_label_removed_review'
    except Exception as exc:
        note = 'ocr_unavailable_or_failed: ' + str(exc)[:160]
    if bottom - top < h*.75:
        top, bottom, note = 0, h, 'unsafe_crop_kept_for_review'
    destination.parent.mkdir(parents=True, exist_ok=True)
    im.crop((0, top, w, bottom)).save(destination, 'PNG')
    return {'box': [0, top, w, bottom], 'labels': labels, 'status': note, 'size': [w, h]}
