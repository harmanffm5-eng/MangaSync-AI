from pathlib import Path
import zipfile, json, re, shutil, subprocess, os
from PIL import Image, ImageDraw
from .panels import detect_panels
from .media import identify_chapter_page

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}

def read_panel_caption(image_path: Path):
    """Read a raw panel at bounded resolution for caption matching."""
    try:
        from .headers import ocr_engine
        from PIL import ImageOps
        engine = ocr_engine()
        with Image.open(image_path) as source:
            im = source.convert("L")
        im.thumbnail((1400, 1400))
        return engine.image_to_string(ImageOps.autocontrast(im), config="--psm 11", timeout=30).strip()
    except Exception:
        return ""

def natural_key(s):
    return [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", str(s))]

def _safe_target(dest: Path, name: str):
    target = (dest / name).resolve()
    if dest.resolve() not in target.parents and target != dest.resolve():
        raise ValueError("Unsafe archive path detected.")
    return target

def extract_zip(archive: Path, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            _safe_target(dest, info.filename)
        z.extractall(dest)

def extract_7z(archive: Path, dest: Path):
    try:
        import py7zr
    except ImportError:
        raise RuntimeError("7Z support package missing. Run run_windows.bat again to install requirements.")
    dest.mkdir(parents=True, exist_ok=True)
    with py7zr.SevenZipFile(archive, mode="r") as z:
        names = z.getnames()
        for name in names:
            _safe_target(dest, name)
        z.extractall(path=dest)

def _find_7zip():
    # Check PATH first, then the standard Windows install locations.
    import shutil
    found = shutil.which("7z") or shutil.which("7za") or shutil.which("7zz")
    if found:
        return found
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "7-Zip" / "7z.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "7-Zip" / "7z.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "7-Zip" / "7z.exe",
    ]
    return next((str(p) for p in candidates if p.is_file()), None)

def extract_rar(archive: Path, dest: Path):
    # Invoke 7-Zip directly. This avoids rarfile's backend discovery failing
    # when 7z.exe is installed in its default folder but is not on PATH.
    seven_zip = _find_7zip()
    if not seven_zip:
        raise RuntimeError(
            "7-Zip was not found. Install the 64-bit Windows version of 7-Zip, "
            "then close and reopen MangaSync AI. You can also use a ZIP archive instead."
        )
    dest.mkdir(parents=True, exist_ok=True)
    listing = subprocess.run(
        [seven_zip, "l", "-slt", str(archive)], capture_output=True, text=True,
        errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    if listing.returncode != 0:
        raise RuntimeError("7-Zip could not read this RAR archive. Check that the file is complete and not password-protected.")
    for line in listing.stdout.splitlines():
        if line.startswith("Path = "):
            name = line[7:].strip()
            if name and name != str(archive):
                _safe_target(dest, name)
    result = subprocess.run(
        [seven_zip, "x", "-y", f"-o{dest}", str(archive)], capture_output=True, text=True,
        errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-500:]
        raise RuntimeError("7-Zip RAR extraction failed. " + detail)

def collect_uploaded_folder(uploaded_files, dest: Path):
    dest.mkdir(parents=True, exist_ok=True)
    for item in uploaded_files:
        # Streamlit directory upload preserves relative paths in UploadedFile.name.
        rel = Path(item.name.replace("\\", "/"))
        if rel.is_absolute() or ".." in rel.parts:
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.getvalue())

def make_16x9(source: Path, dest: Path, size=(1920,1080)):
    # Fit the complete panel into a 16:9 canvas; do not cut off speech bubbles.
    im = Image.open(source).convert("RGB")
    scale = min(size[0] / im.width, size[1] / im.height)
    im = im.resize((max(1, round(im.width*scale)), max(1, round(im.height*scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", size, (0,0,0))
    canvas.paste(im, ((size[0]-im.width)//2, (size[1]-im.height)//2))
    dest.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(dest, quality=95, optimize=True)

def make_contact_sheet(items, dest):
    thumbs = []
    for item in items[:120]:
        try:
            im = Image.open(item["output_path"]).convert("RGB")
            im.thumbnail((240,135))
            tile = Image.new("RGB", (260,165), "white")
            tile.paste(im, ((260-im.width)//2, 5))
            ImageDraw.Draw(tile).text((7,145), f"P{item['page']:03d} / panel {item['panel']:02d}", fill="black")
            thumbs.append(tile)
        except Exception:
            continue
    if not thumbs:
        return
    cols=4; rows=(len(thumbs)+cols-1)//cols
    sheet=Image.new("RGB",(cols*260,rows*165),"#dddddd")
    for i,im in enumerate(thumbs):
        sheet.paste(im,((i%cols)*260,(i//cols)*165))
    sheet.save(dest,quality=88)

def prepare_chapter(pages_dir, audio_path, output_dir, reading_direction="Auto / mixed",
                    chapter_filter="", run_caption_ocr=True, progress=None, include_unknown=False, crop_overrides=None,
                    chapter_overrides=None, allow_incomplete=False):
    from concurrent.futures import ThreadPoolExecutor
    from .headers import clean_page
    import csv

    def report(stage, current, total, detail="", preview=None):
        if progress:
            progress(stage, current, total, detail, preview)

    pages_dir, output_dir = Path(pages_dir), Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    crops_dir = output_dir / "panel_crops_16x9"
    images = sorted((p for p in pages_dir.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
                    key=lambda p: natural_key(str(p.relative_to(pages_dir))))
    if not images:
        raise ValueError("No supported image files found.")
    crop_overrides = crop_overrides or {}
    known_files = {str(p.relative_to(pages_dir)).replace('\\', '/').casefold() for p in images}
    unknown_overrides = set(crop_overrides) - known_files
    if unknown_overrides:
        raise ValueError('Crop override files not found: ' + ', '.join(sorted(unknown_overrides)[:5]))
    chapter_filter = str(chapter_filter or "").strip()
    from .chapters import scan_headers, review_csv
    identification = scan_headers(pages_dir, images, chapter_overrides, report)
    (output_dir / 'chapter_review.csv').write_bytes(review_csv(identification))
    matching = [i for i, r in enumerate(identification) if not chapter_filter or r['chapter'] == chapter_filter]
    relevant_unknown = set()
    if matching:
        left, right = min(matching), max(matching)
        while left > 0 and identification[left-1]['chapter'] is None:
            left -= 1
        while right+1 < len(identification) and identification[right+1]['chapter'] is None:
            right += 1
        relevant_unknown = {i for i in range(left, right+1) if identification[i]['chapter'] is None}
    if relevant_unknown and not include_unknown and not allow_incomplete:
        raise ValueError(f'{len(relevant_unknown)} unclassified images may belong to this chapter. '
                         f'Review {output_dir / "chapter_review.csv"}, then upload the corrected CSV.')
    selected = [(path, record) for i, (path, record) in enumerate(zip(images, identification))
                if record['chapter'] != 'exclude' and (not chapter_filter and record['chapter'] is not None
                or record['chapter'] == chapter_filter or (i in relevant_unknown and include_unknown))]
    if not selected:
        raise ValueError("No pages match the selected chapter. Check the chapter label and unclassified-page setting.")
    # Preserve source order for unknown labels. Sort by page when all selected pages have numbers.
    if all(r["page"] is not None for _, r in selected):
        selected.sort(key=lambda pair: (pair[1]["page"], natural_key(pair[1]["file"])))
    # A badly read page label must not manufacture hundreds of missing pages.
    suspect_pages = []
    for _, record in selected:
        if record['page'] is not None and record['page'] > max(100, len(selected) * 2):
            suspect_pages.append(dict(record))
            record['page'] = None
            record['method'] += ' / page needs review'
    found_pages = sorted({r["page"] for _, r in selected if r["page"] is not None})
    found_set = set(found_pages)
    missed = [{"missing_page": n} for n in range(found_pages[0], found_pages[-1]+1)
              if n not in found_set] if found_pages else []
    all_panels, page_records, skipped = [], [], []
    for index, (path, ident) in enumerate(selected, 1):
        report("Crop images", index-1, len(selected), ident["file"])
        try:
            clean = output_dir / "_clean_pages" / f"page_{index:05d}.png"
            key = ident["file"].replace('\\', '/').casefold()
            crop_info = clean_page(path, clean, ident["chapter"], ident["page"], crop_overrides.get(key))
            found = detect_panels(clean, output_dir / "_raw_panels" / f"page_{index:05d}", reading_direction)
            count = 0
            for number, raw in enumerate(found, 1):
                out = crops_dir / f"page_{index:05d}" / f"panel_{number:02d}.jpg"
                try:
                    make_16x9(raw, out)
                    all_panels.append({"page": index, "source_page_number": ident["page"], "panel": number,
                        "source_image": ident["file"], "crop_path": str(out.relative_to(output_dir)),
                        "_ocr_path": str(raw), "ocr_caption_text": "", "audio_start": None, "audio_end": None,
                        "match_confidence": None, "sync_status": "pending",
                        "crop_status": crop_info["status"], "unclassified": bool(chapter_filter and ident["chapter"] is None)})
                    count += 1
                except Exception as exc:
                    skipped.append({"file": ident["file"], "panel": number, "reason": str(exc)})
            page_records.append({"page": index, "source": ident["file"], "panel_count": count, "crop": crop_info})
            report("Crop images", index, len(selected), ident["file"], str(out) if count else None)
        except Exception as exc:
            skipped.append({"file": ident["file"], "reason": str(exc)})
            report("Crop images", index, len(selected), "FAILED: " + ident["file"])
    if not all_panels:
        raise ValueError("No readable panels could be created.")
    if run_caption_ocr:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for i, (panel, caption) in enumerate(zip(all_panels, pool.map(
                    read_panel_caption, (Path(p["_ocr_path"]) for p in all_panels))), 1):
                panel["ocr_caption_text"] = caption
                report("Read captions", i, len(all_panels), f"Page {panel['page']} / panel {panel['panel']}")
    for p in all_panels:
        p.pop("_ocr_path", None)
    shutil.copy2(audio_path, output_dir / "chapter.mp3")
    plan = {"project": "MangaSync AI", "version": "0.7.1", "resolution": "1920x1080",
            "reading_direction_setting": reading_direction, "chapter_filter": chapter_filter or None,
            "page_count": len(page_records), "panel_count": len(all_panels), "status": "assets_prepared",
            "page_identification": identification, "missed_page_numbers": missed, "suspect_page_labels": suspect_pages,
            "unclassified_files": [r['file'] for r in identification if r['chapter'] is None], "pages": page_records,
            "panels": all_panels, "skipped_files": skipped,
            "notes": ["Unclassified pages are included when enabled and must be checked for chapter membership.",
                      "Edge labels are removed only when detected. Review crop warnings and OCR matches.",
                      "All panels are retained in the timeline. Unmatched timing is interpolated."]}
    (output_dir / "edit_plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    with (output_dir / 'crop_review.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(['file', 'width', 'height', 'left', 'top', 'right', 'bottom', 'status'])
        for page in page_records:
            info = page['crop']
            writer.writerow([page['source'], *info['size'], *info['box'], info['status']])
    # Paginate previews so no image is excluded from contact sheets.
    for start in range(0, len(all_panels), 120):
        batch = [dict(p, output_path=str(output_dir / p["crop_path"])) for p in all_panels[start:start+120]]
        name = "contact_sheet.jpg" if start == 0 else f"contact_sheet_{start//120+1:03d}.jpg"
        make_contact_sheet(batch, output_dir / name)
    with (output_dir / "panel_caption_ocr.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=["page", "panel", "source_image", "ocr_caption_text", "crop_status"])
        writer.writeheader()
        for p in all_panels:
            writer.writerow({k: p.get(k, "") for k in writer.fieldnames})
    return {"page_count": len(page_records), "panel_count": len(all_panels), "skipped_files": skipped,
            "missed_pages": missed, "identified_pages": identification, "status": "assets_prepared"}
