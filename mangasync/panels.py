"""White-gutter manga panel segmentation (experimental, local CPU/OpenCV)."""
from pathlib import Path
import cv2
import numpy as np
from PIL import Image


def _content_bounds(gray):
    """Trim only broad outer page whitespace; retain inner panel gutters."""
    h, w = gray.shape
    ink = gray < 242
    row = ink.mean(axis=1)
    col = ink.mean(axis=0)
    ys = np.where(row > 0.003)[0]
    xs = np.where(col > 0.003)[0]
    if len(xs) == 0 or len(ys) == 0:
        return (0, 0, w, h)
    pad_x, pad_y = max(3, int(w*.006)), max(3, int(h*.006))
    return (max(0, int(xs[0])-pad_x), max(0, int(ys[0])-pad_y),
            min(w, int(xs[-1])+1+pad_x), min(h, int(ys[-1])+1+pad_y))


def _runs(mask):
    """Return contiguous True ranges as (start,end), end exclusive."""
    idx = np.flatnonzero(mask)
    if not len(idx):
        return []
    groups = np.split(idx, np.where(np.diff(idx) != 1)[0] + 1)
    return [(int(g[0]), int(g[-1])+1) for g in groups if len(g)]


def _best_gutter(gray, min_gap=7):
    """Find a near-white horizontal or vertical gutter crossing a region."""
    h, w = gray.shape
    if h < 2*min_gap+30 or w < 2*min_gap+30:
        return None
    # A separator must be almost entirely white, not merely have a white average.
    row_white = (gray > 246).mean(axis=1)
    col_white = (gray > 246).mean(axis=0)
    candidates = []
    for axis, vals, limit in [('h', row_white, h), ('v', col_white, w)]:
        for a, b in _runs(vals >= 0.965):
            if b-a < min_gap:
                continue
            # Avoid splitting too close to an edge; both child panels need substance.
            if a < limit*.12 or b > limit*.88:
                continue
            width_fraction = (b-a)/limit
            center = (a+b)//2
            # Prefer substantial white runs; tie-break toward balanced splits.
            balance = min(center, limit-center)/limit
            score = width_fraction * 2.0 + balance
            candidates.append((score, axis, a, b))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    _, axis, a, b = candidates[0]
    return axis, a, b


def _recursive_segments(gray, box, depth=0, max_depth=8):
    x1, y1, x2, y2 = box
    region = gray[y1:y2, x1:x2]
    if depth >= max_depth:
        return [box]
    gutter = _best_gutter(region, min_gap=max(5, int(min(region.shape)*.008)))
    if gutter is None:
        return [box]
    axis, a, b = gutter
    if axis == 'h':
        cut = (a+b)//2 + y1
        first = (x1, y1, x2, cut)
        second = (x1, cut, x2, y2)
    else:
        cut = (a+b)//2 + x1
        first = (x1, y1, cut, y2)
        second = (cut, y1, x2, y2)
    # Reject tiny fragments and avoid recursively splitting blank slivers.
    min_area = (x2-x1)*(y2-y1)*.12
    if min((first[2]-first[0])*(first[3]-first[1]),
           (second[2]-second[0])*(second[3]-second[1])) < min_area:
        return [box]
    return (_recursive_segments(gray, first, depth+1, max_depth) +
            _recursive_segments(gray, second, depth+1, max_depth))


def _order_boxes(boxes, direction='Auto / mixed'):
    """Simple row grouping with selectable horizontal reading direction."""
    if not boxes:
        return boxes
    # Group panels whose vertical centers are reasonably close, then order each row.
    remaining = sorted(boxes, key=lambda b: (b[1]+b[3])/2)
    rows = []
    while remaining:
        seed = remaining.pop(0)
        cy = (seed[1]+seed[3])/2
        row = [seed]
        keep = []
        for b in remaining:
            by = (b[1]+b[3])/2
            if abs(by-cy) <= max(18, min(seed[3]-seed[1], b[3]-b[1])*.45):
                row.append(b)
            else:
                keep.append(b)
        remaining = keep
        row.sort(key=lambda b: b[0], reverse=(direction != 'Left to right'))
        rows.append(row)
    return [b for row in rows for b in row]


def detect_panels(image_path: Path, output_dir: Path, reading_direction='Auto / mixed'):
    """Detect panels separated by white gutters; fall back safely to full page."""
    output_dir.mkdir(parents=True, exist_ok=True)
    pil = Image.open(image_path).convert('RGB')
    rgb = np.asarray(pil)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    x1, y1, x2, y2 = _content_bounds(gray)
    page_region = gray[y1:y2, x1:x2]
    boxes = _recursive_segments(page_region, (0, 0, page_region.shape[1], page_region.shape[0]))
    boxes = [(a+x1, b+y1, c+x1, d+y1) for a,b,c,d in boxes]
    # A split is only accepted if it produced multiple plausible regions.
    page_area = pil.width * pil.height
    # Keep every detected region, including small panels.
    if not boxes:
        boxes = [(0, 0, pil.width, pil.height)]
    if len(boxes) == 1:
        # White-gutter segmentation may miss non-white/irregular borders.
        # Keep the page intact rather than inventing unsafe crop boundaries.
        boxes = [(0, 0, pil.width, pil.height)]
    boxes = _order_boxes(boxes, reading_direction)
    paths = []
    for idx, (x1,y1,x2,y2) in enumerate(boxes, 1):
        # A tiny padding preserves the panel border and avoids clipping speech bubbles.
        pad = max(2, int(min(pil.size)*.002))
        crop = pil.crop((max(0,x1-pad), max(0,y1-pad), min(pil.width,x2+pad), min(pil.height,y2+pad)))
        out = output_dir / f'panel_{idx:02d}.jpg'
        crop.save(out, quality=96, optimize=True)
        paths.append(out)
    return paths
