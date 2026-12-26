"""Scan chapter labels and import reviewed assignments without guessing from ranges."""
import csv
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from .media import identify_chapter_page


def file_key(name):
    return str(name).replace('\\', '/').casefold()


def read_chapter_review(data):
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    if not {'file', 'chapter', 'page'}.issubset(reader.fieldnames or []):
        raise ValueError('Chapter review CSV needs file, chapter and page columns.')
    result = {}
    for row in reader:
        name, chapter, page = ((row.get(k) or '').strip() for k in ('file', 'chapter', 'page'))
        if not name or not chapter:
            continue
        if chapter.lower() == 'exclude':
            result[file_key(name)] = ('exclude', None)
            continue
        if not chapter.isdigit() or (page and (not page.isdigit() or int(page) < 1)):
            raise ValueError(f'Invalid chapter or page for {name}')
        result[file_key(name)] = (str(int(chapter)), int(page) if page else None)
    return result


def review_csv(records):
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=['file', 'chapter', 'page', 'method'], extrasaction='ignore')
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode('utf-8-sig')


def scan_headers(pages_dir, images, overrides=None, progress=None):
    overrides = overrides or {}
    def identify(path):
        key = file_key(path.relative_to(pages_dir))
        if key in overrides:
            return *overrides[key], 'review CSV'
        return identify_chapter_page(path)
    records = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, (path, (chapter, page, method)) in enumerate(zip(images, pool.map(identify, images)), 1):
            record = {'file': str(path.relative_to(pages_dir)), 'chapter': chapter, 'page': page, 'method': method}
            records.append(record)
            if progress:
                progress('Identify pages', i, len(images), record['file'])
    return records
