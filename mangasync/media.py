from pathlib import Path
import re, subprocess, shutil

IMAGE_EXTS = {'.png','.jpg','.jpeg','.webp','.bmp'}


def audio_duration(path: Path) -> float:
    """Read MP3 duration through multiple independent backends."""
    path = Path(path)
    errors = []
    try:
        from mutagen import File as MutagenFile
        media = MutagenFile(str(path), easy=False)
        if media and media.info and float(media.info.length) > 0:
            return float(media.info.length)
    except Exception as e:
        errors.append(f'mutagen: {e}')
    try:
        import av
        with av.open(str(path)) as container:
            streams = [s for s in container.streams if s.type == 'audio']
            if streams:
                s = streams[0]
                if s.duration is not None and s.time_base is not None:
                    value = float(s.duration * s.time_base)
                    if value > 0: return value
            if container.duration:
                value = float(container.duration) / 1_000_000
                if value > 0: return value
    except Exception as e:
        errors.append(f'PyAV: {e}')
    ffprobe = shutil.which('ffprobe')
    if ffprobe:
        try:
            p = subprocess.run([ffprobe,'-v','error','-show_entries','format=duration','-of','default=noprint_wrappers=1:nokey=1',str(path)],capture_output=True,text=True,timeout=30)
            value = float(p.stdout.strip())
            if p.returncode == 0 and value > 0: return value
        except Exception as e: errors.append(f'ffprobe: {e}')
    raise RuntimeError('Audio duration read nahi ho paayi. MP3 decode/duration error. Details: ' + ' | '.join(errors)[-700:])


def _ocr_text(image_path: Path):
    """OCR only the top header strip to identify chapter/page labels."""
    try:
        from .headers import ocr_engine
        pytesseract = ocr_engine()
        from PIL import Image, ImageOps, ImageEnhance
        im = Image.open(image_path).convert('L')
        w,h = im.size
        # Exclude artwork and narration from header OCR.
        crop = im.crop((0,0,w,max(1,int(h*.06))))
        scale = min(2.0, 2200 / max(1, crop.width))
        crop = ImageOps.autocontrast(crop.resize((max(1, round(crop.width*scale)), max(1, round(crop.height*scale)))))
        return pytesseract.image_to_string(crop, config='--psm 11', timeout=20)
    except Exception:
        return ''


def parse_header(text):
    """Read explicit labels without joining numbers across OCR lines."""
    text = (text or '')[:300]
    pattern = (r'(?i)(?:C?G?H\s*[A4]\s*P\s*(?:T\s*[EI]\s*[RK]|TER|TEK|TKR))'
               r'\s*[:#.-]?\s*([0-9OoIl|]{1,5})(?![0-9A-Za-z|])'
               r'[\s\W_]{0,20}(?:[PVW]A[G6][EFK]?S?)\s*[:#.-]?\s*'
               r'([0-9OoIl|S]{1,4})(?![0-9A-Za-z|])')
    match = re.search(pattern, text)
    if not match:
        return None
    try:
        def number(value):
            return int(value.upper().translate(str.maketrans({'O':'0','I':'1','L':'1','|':'1','S':'5'})))
        chapter, page = number(match.group(1)), number(match.group(2))
        return (str(chapter), page) if chapter > 0 and 0 < page <= 999 else None
    except ValueError:
        return None


def identify_chapter_page(image_path: Path):
    """Never interpret a chapter-range filename as a page number."""
    stem = image_path.stem
    explicit = re.fullmatch(r'(?i)(?:chapter|chap|ch)[ _.-]*(\d{1,5})[ _.-]+(?:page|pg|p)[ _.-]*(\d{1,4})', stem)
    if explicit:
        return str(int(explicit.group(1))), int(explicit.group(2)), 'explicit filename'
    folder = re.fullmatch(r'(?i)(?:chapter|chap|ch)[ _.-]*(\d{1,5})', image_path.parent.name)
    page = re.fullmatch(r'(?i)(?:(?:page|pg|p)[ _.-]*)?(\d{1,4})', stem)
    if folder and page:
        return str(int(folder.group(1))), int(page.group(1)), 'chapter folder'
    parsed = parse_header(_ocr_text(image_path))
    if parsed:
        return *parsed, 'header OCR'
    pair = re.fullmatch(r'(\d{2,5})_(\d{1,4})', stem)
    if pair:
        return str(int(pair.group(1))), int(pair.group(2)), 'explicit underscore filename'
    return None, None, 'unidentified'
