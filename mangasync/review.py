"""Read optional crop corrections exported from crop_review.csv."""
import csv
import io


def read_crop_overrides(data):
    reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
    required = {'file', 'left', 'top', 'right', 'bottom'}
    if not required.issubset(reader.fieldnames or []):
        raise ValueError('Crop CSV must contain file, left, top, right, bottom columns.')
    overrides = {}
    for row in reader:
        name = (row.get('file') or '').strip().replace('\\', '/').casefold()
        values = [(row.get(k) or '').strip() for k in ('left', 'top', 'right', 'bottom')]
        if not name or not any(values):
            continue
        if name in overrides:
            raise ValueError(f'Duplicate crop override: {name}')
        try:
            overrides[name] = tuple(map(int, values))
        except ValueError as exc:
            raise ValueError(f'Invalid crop coordinates for {name}') from exc
    return overrides
