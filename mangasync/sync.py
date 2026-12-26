"""Monotonic OCR-to-narration alignment with explicit review flags."""
import re
from difflib import SequenceMatcher


def tokens(text):
    return re.findall(r"[^\W_]+", (text or "").casefold(), re.UNICODE)


def align_panels(panels, words, window=180, threshold=0.42):
    """Find ordered caption anchors, then interpolate unanchored panels.

    Scores measure token similarity, not semantic certainty. All panels remain
    in the timeline and weak matches are marked for review.
    """
    if not panels or not words:
        return panels
    spoken = [tokens(w.get('word', '')) for w in words]
    flat = [(t, i) for i, ts in enumerate(spoken) for t in ts]
    cursor = 0
    anchors = []
    for pi, panel in enumerate(panels):
        query = tokens(panel.get('ocr_caption_text', ''))[:32]
        best = (0.0, None, None)
        if len(query) >= 2 and flat:
            query_set = set(query)
            end = min(len(flat), cursor + window)
            for start in range(cursor, end):
                for length in range(max(1, len(query)-2), len(query)+3):
                    stop = min(end, start + length)
                    if stop <= start:
                        continue
                    candidate = [t for t, _ in flat[start:stop]]
                    if not query_set.intersection(candidate):
                        continue
                    score = SequenceMatcher(None, query, candidate, autojunk=False).ratio()
                    # Favor nearby matches when scores are similar.
                    rank = score - min(0.08, (start-cursor) / max(1, window) * 0.08)
                    if rank > best[0]:
                        best = (rank, start, stop)
                if best[0] >= .999:
                    break
            if best[1] is not None and best[0] >= threshold:
                score, start, stop = best
                wi = flat[start][1]
                anchors.append((pi, float(words[wi]['start'])))
                cursor = stop
                panel['match_confidence'] = round(score, 3)
                panel['sync_status'] = 'caption_match_review'
                continue
        panel['match_confidence'] = None
        panel['sync_status'] = 'interpolated_review'
    # Panel start times are interpolated between ordered anchors. End time
    # is supplied by the caller from the actual audio duration.
    for pi, time in anchors:
        panels[pi]['audio_start'] = time
    return panels


def timing_boundaries(panels, duration, fps):
    """Return contiguous frame boundaries, preserving every panel."""
    n = len(panels)
    total = max(n, round(duration * fps))
    anchors = [(0, 0)]
    for i, p in enumerate(panels):
        t = p.get('audio_start')
        if i > 0 and t is not None:
            frame = round(float(t) * fps)
            previous_i, previous_frame = anchors[-1]
            if previous_frame + (i-previous_i) <= frame <= total - (n-i):
                anchors.append((i, frame))
    anchors.append((n, total))
    bounds = [0] * (n+1)
    for (a, x), (b, y) in zip(anchors, anchors[1:]):
        for i in range(a, b+1):
            bounds[i] = x + round((y-x) * (i-a) / (b-a))
    return bounds


def align_semantic(panels, words, encoder):
    """Add review-only paraphrase anchors between existing lexical matches.

    The encoder must return normalized embeddings for a list of strings.
    Windows are encoded once and reused for every unmatched caption.
    """
    import numpy as np
    from bisect import bisect_right
    if not panels or not words:
        return panels
    windows = []
    for start in range(0, len(words), 6):
        end = min(len(words), start + 12)
        windows.append((start, end, ' '.join(w['word'] for w in words[start:end])))
    candidates = [i for i, p in enumerate(panels)
                  if p.get('audio_start') is None and len(tokens(p.get('ocr_caption_text'))) >= 3]
    if not candidates:
        return panels
    vectors = np.asarray(encoder([w[2] for w in windows]), dtype=np.float32)
    queries = np.asarray(encoder([panels[i]['ocr_caption_text'] for i in candidates]), dtype=np.float32)
    last_time = -1.0
    word_starts = [float(w['start']) for w in words]
    candidate_rows = dict(zip(candidates, queries))
    next_anchor = [float('inf')] * len(panels)
    limit = float('inf')
    for i in range(len(panels)-1, -1, -1):
        next_anchor[i] = limit
        if panels[i].get('audio_start') is not None:
            limit = float(panels[i]['audio_start'])
    for i, panel in enumerate(panels):
        if panel.get('audio_start') is not None:
            last_time = float(panel['audio_start'])
            continue
        if i not in candidate_rows:
            continue
        search_end = min(len(words), bisect_right(word_starts, last_time) + 240)
        valid = [j for j, (a, b, _) in enumerate(windows) if a < search_end
                 and last_time < float(words[a]['start']) < next_anchor[i]
                 and float(words[b-1]['end']) <= next_anchor[i]]
        if not valid:
            continue
        scores = vectors[valid] @ candidate_rows[i]
        best = int(np.argmax(scores))
        score = float(scores[best])
        if score >= 0.72:
            start = windows[valid[best]][0]
            last_time = float(words[start]['start'])
            panel['audio_start'] = last_time
            panel['match_confidence'] = round(score, 3)
            panel['sync_status'] = 'semantic_match_review'
    return panels
