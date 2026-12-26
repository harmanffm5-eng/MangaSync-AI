import streamlit as st
from pathlib import Path
import tempfile, shutil, json
import zipfile, re
from mangasync.pipeline import prepare_chapter, extract_zip, extract_7z, extract_rar
from mangasync.timeline import transcribe_words, create_fcpxml
from mangasync.media import audio_duration
from mangasync.review import read_crop_overrides
from mangasync.chapters import read_chapter_review, scan_headers, review_csv
from mangasync.pipeline import IMAGE_EXTS, natural_key

st.set_page_config(page_title="MangaSync AI", page_icon="🎬", layout="wide")

# Keep completed outputs in session state. Streamlit reruns the script when a
# download button is clicked; the previous build lost the result UI on rerun.
DEFAULTS = {
    "source_mode": "Local folder path (recommended for 2GB+)",
    "local_folder": "", "chapter_name": "", "audio_path_text": "",
    "reading": "Auto / mixed", "fps": 30, "model_size": "tiny",
    "device_choice": "Auto (RTX GPU if available)", "run_caption_ocr": True, "include_unknown": False,
    "allow_incomplete": False,
    "semantic_sync": False,
    "audio_start": 0.0, "audio_end": 0.0,
    "result_dir": None, "result_meta": None, "last_error": None, "upload_epoch": 0,
}
def reset_workspace():
    next_epoch = int(st.session_state.get("upload_epoch", 0)) + 1
    for key, value in DEFAULTS.items():
        st.session_state[key] = value
    st.session_state["upload_epoch"] = next_epoch

for key, value in DEFAULTS.items():
    if key not in st.session_state:
        st.session_state[key] = value

st.title("🎬 MangaSync AI")
st.caption("Multi-chapter manga folder → selected chapter → panel crops + narration timeline")
st.info("v0.7.1: Chapter-range filenames no longer count as page labels. Reset clears this screen without deleting saved runs.")

with st.sidebar:
    st.header("Project settings")
    st.selectbox("Reading direction", ["Auto / mixed", "Right to left", "Left to right"], key="reading")
    st.selectbox("Timeline frame rate", [24, 25, 30, 50, 60], key="fps")
    st.selectbox("Whisper model (speed)", ["tiny", "base", "small"], key="model_size")
    st.selectbox("Transcription device", ["Auto (RTX GPU if available)", "CPU only"], key="device_choice")
    st.checkbox("Read captions in every panel for sync", key="run_caption_ocr")
    st.checkbox("Match paraphrases with optional multilingual model", key="semantic_sync",
                help="Requires requirements-semantic.txt and a first-time model download.")
    st.checkbox("Include unclassified pages for review", key="include_unknown")
    st.checkbox("Allow export with missing or failed pages", key="allow_incomplete")
    st.caption("Unclassified pages are excluded unless enabled. Review the chapter CSV to assign them before export.")

st.subheader("1. Manga source")
st.radio("Input type", ["Local folder path (recommended for 2GB+)", "Archive file upload (ZIP / RAR / 7Z)"], horizontal=True, key="source_mode")
archive_file = None
if st.session_state.source_mode.startswith("Local"):
    st.text_input("Folder path containing ALL chapters", placeholder=r"D:\Manga\Chapters", key="local_folder")
    st.caption("2GB+ folder ke liye local path recommended hai.")
else:
    archive_file = st.file_uploader("One archive containing multiple chapters", type=["zip", "rar", "7z"], key=f"archive_upload_{st.session_state.upload_epoch}")
    st.warning("Large archive upload browser/RAM ki wajah se slow ho sakta hai. Local folder path recommended hai.")

st.text_input("Specific chapter number/name to export", placeholder="Example: 748", key="chapter_name")
st.caption("Chapter/page labels are detected at the edges. Unclear pages are reported for review.")
crop_override_file = st.file_uploader("Optional corrected crop_review.csv", type=["csv"],
    key=f"crop_override_{st.session_state.upload_epoch}",
    help="Edit coordinates in the exported crop_review.csv, then upload it for the next run.")
chapter_review_file = st.file_uploader("Optional reviewed chapter_review.csv", type=["csv"],
    key=f"chapter_review_{st.session_state.upload_epoch}",
    help="Assign chapter and page numbers, or enter exclude in the chapter column.")

st.subheader("2. Narration")
audio_file = st.file_uploader("Chapter narration (MP3, up to about 3 hours)", type=["mp3"], key=f"audio_upload_{st.session_state.upload_epoch}")
st.text_input("Or use an existing MP3 path on this PC", placeholder=r"D:\Audio\737-748.mp3", key="audio_path_text")
with st.expander("Narration range for this chapter", expanded=False):
    st.number_input("Start time (seconds)", min_value=0.0, step=1.0, key="audio_start")
    st.number_input("End time (seconds, 0 = end of file)", min_value=0.0, step=1.0, key="audio_end")
    st.caption("For a multi-chapter recording, enter the selected chapter's time range. The original audio stays intact.")
if audio_file and re.search(r'\d{2,5}[-_]\d{2,5}', audio_file.name):
    st.warning("This filename looks like a multi-chapter recording. Set the narration range for the selected chapter before exporting.")

local_path = Path(st.session_state.local_folder.strip().strip('"')).expanduser() if st.session_state.local_folder.strip() else None
has_source = bool((local_path and local_path.is_dir()) if st.session_state.source_mode.startswith("Local") else archive_file)
if st.session_state.source_mode.startswith("Local") and local_path and local_path.is_dir():
    if st.button("Scan chapter headers for review"):
        scan_files = sorted((p for p in local_path.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS),
                            key=lambda p: natural_key(str(p.relative_to(local_path))))
        scan_bar = st.progress(0.0)
        def scan_progress(stage, current, total, detail):
            scan_bar.progress(current / max(1, total), text=f"{stage}: {current}/{total}")
        records = scan_headers(local_path, scan_files, progress=scan_progress)
        st.session_state.header_scan = (str(local_path.resolve()), review_csv(records),
                                        [r['file'] for r in records if r['chapter'] is None])
    scan = st.session_state.get('header_scan')
    if scan and scan[0] == str(local_path.resolve()):
        st.download_button("Download chapter_review.csv", scan[1], "chapter_review.csv", "text/csv")
        if scan[2]:
            st.warning(f"{len(scan[2])} headers need review. Edit their chapter/page in the CSV and upload it above.")
audio_path_candidate = Path(st.session_state.audio_path_text.strip().strip('"')).expanduser() if st.session_state.audio_path_text.strip() else None
has_audio = bool(audio_file or (audio_path_candidate and audio_path_candidate.is_file()))
can_run = has_source and has_audio and bool(st.session_state.chapter_name.strip())

col_run, col_reset = st.columns([3, 1])
with col_run:
    run_clicked = st.button("Find chapter + Crop panels + Sync + Export FCPXML", type="primary", disabled=not can_run, use_container_width=True)
with col_reset:
    st.button("↻ Reset inputs & screen", on_click=reset_workspace, help="Clears selected inputs and results from this screen. Does not delete saved project folders.", use_container_width=True)

if run_clicked:
    project_root = Path.home() / "MangaSyncAI_Projects"
    project_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="MangaSyncAI_", dir=project_root))
    # Keep the previous successful result visible until a new run succeeds or the user presses Reset.
    st.session_state.last_error = None
    progress_bar = st.progress(0.0)
    progress_label = st.empty()
    preview_box = st.empty()
    activity_box = st.empty()
    activity = []
    def update_progress(stage, current, total, detail="", preview=None):
        fraction = current / max(1, total)
        progress_bar.progress(min(1.0, max(0.0, fraction)))
        progress_label.write(f"{stage} — {current}/{total} · {detail}")
        if preview:
            preview_box.image(preview, caption=detail, width=480)
        activity.append(f"{stage}: {current}/{total} · {detail}")
        activity_box.code("\n".join(activity[-8:]), language=None)
    try:
        overrides = read_crop_overrides(crop_override_file.getvalue()) if crop_override_file else {}
        chapter_overrides = read_chapter_review(chapter_review_file.getvalue()) if chapter_review_file else {}
        if st.session_state.semantic_sync:
            import importlib.util
            if not st.session_state.run_caption_ocr:
                raise RuntimeError("Enable caption OCR to use paraphrase matching.")
            if importlib.util.find_spec("sentence_transformers") is None:
                raise RuntimeError("Install optional support in the project environment with: .venv\\Scripts\\python -m pip install -r requirements-semantic.txt")
        if st.session_state.run_caption_ocr:
            from mangasync.headers import ocr_engine
            try:
                ocr_engine().get_tesseract_version()
            except Exception as exc:
                raise RuntimeError("Install Tesseract OCR or set TESSERACT_CMD to its executable, then restart the app.") from exc
        source_dir = work / "source"
        if st.session_state.source_mode.startswith("Local"):
            source_dir = local_path.resolve()
        else:
            source_dir.mkdir(parents=True, exist_ok=True)
            archive_path = work / archive_file.name
            archive_path.write_bytes(archive_file.getbuffer())
            with st.spinner("Extracting archive..."):
                if archive_path.suffix.lower() == ".zip": extract_zip(archive_path, source_dir)
                elif archive_path.suffix.lower() == ".7z": extract_7z(archive_path, source_dir)
                else: extract_rar(archive_path, source_dir)
        if audio_file:
            audio_path = work / audio_file.name
            audio_path.write_bytes(audio_file.getbuffer())
        else:
            audio_path = audio_path_candidate.resolve()
        duration = audio_duration(audio_path)
        audio_start = float(st.session_state.audio_start)
        audio_end = float(st.session_state.audio_end) or duration
        if not 0 <= audio_start < audio_end <= duration:
            raise ValueError(f"Narration range must be within 0–{duration:.1f} seconds.")
        out_dir = work / "output"
        with st.spinner(f"Scanning chapter {st.session_state.chapter_name.strip()} and cropping panels..."):
            result = prepare_chapter(source_dir, audio_path, out_dir, st.session_state.reading,
                                     st.session_state.chapter_name.strip(),
                                     run_caption_ocr=st.session_state.run_caption_ocr, progress=update_progress,
                                     include_unknown=st.session_state.include_unknown, crop_overrides=overrides,
                                     chapter_overrides=chapter_overrides, allow_incomplete=st.session_state.allow_incomplete)
        plan = json.loads((out_dir / "edit_plan.json").read_text(encoding="utf-8"))
        if (result["skipped_files"] or result["missed_pages"]) and not st.session_state.allow_incomplete:
            raise RuntimeError(f"Export paused because pages are missing or failed. Review {out_dir / 'edit_plan.json'} and crop_review.csv. "
                               "Fix the source or explicitly allow incomplete export in Project settings.")
        device = "auto" if st.session_state.device_choice.startswith("Auto") else "cpu"
        with st.spinner(f"Transcribing {duration/3600:.2f} hour audio with Whisper {st.session_state.model_size}..."):
            last_percent = [-1]
            def speech_progress(current, total, target):
                percent = int(100 * current / max(1, total))
                if percent != last_percent[0]:
                    last_percent[0] = percent
                    update_progress("Transcribe narration", min(percent, 100), 100, target)
            words, language, actual_device = transcribe_words(audio_path, model_size=st.session_state.model_size, device=device, progress=speech_progress)
        (out_dir / "transcript_words.json").write_text(json.dumps({"language": language, "device": actual_device, "words": words}, ensure_ascii=False, indent=2), encoding="utf-8")
        update_progress("Align captions and export", 0, 1)
        with st.spinner("Aligning captions and creating editable timelines..."):
            encoder = None
            if st.session_state.semantic_sync:
                from mangasync.semantic import make_encoder
                encoder = make_encoder()
            timeline = create_fcpxml(out_dir, plan["panels"], out_dir / "chapter.mp3", words,
                                     fps=int(st.session_state.fps), semantic_encoder=encoder,
                                     audio_start=audio_start, audio_end=audio_end)
        update_progress("Align captions and export", 1, 1)
        plan["status"] = "timelines_exported_review_required"
        plan["transcript_language"] = language
        plan["transcribed_word_count"] = len(words)
        plan["transcription_device"] = actual_device
        plan["timeline"] = timeline
        plan["notes"].append("Caption matching is approximate. Review interpolated and low-confidence timings.")
        (out_dir / "edit_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        st.session_state.result_dir = str(out_dir)
        st.session_state.result_meta = {"chapter": st.session_state.chapter_name.strip(), "duration": duration,
            "page_count": result["page_count"], "panel_count": result["panel_count"],
            "missed_pages": result["missed_pages"], "identified_pages": result["identified_pages"],
            "skipped_files": result["skipped_files"], "timeline": timeline,
            "language": language, "device": actual_device, "work_dir": str(work)}
    except Exception as exc:
        st.session_state.last_error = f"{type(exc).__name__}: {exc}"

if st.session_state.last_error:
    st.error("Could not complete: " + st.session_state.last_error)
    st.info("Existing project files are kept in your MangaSyncAI_Projects folder. Fix the issue and run again; Reset is not automatic.")

# Render saved result on every rerun, including after either download button is clicked.
if st.session_state.result_dir and st.session_state.result_meta:
    out_dir = Path(st.session_state.result_dir)
    meta = st.session_state.result_meta
    if out_dir.is_dir():
        st.success(f"Chapter {meta['chapter']} ready: {meta['page_count']} pages, {meta['panel_count']} panels. Audio: {meta['duration']/3600:.2f} hours.")
        if meta["missed_pages"]:
            st.warning(f"Missing page numbers: {len(meta['missed_pages'])}")
            st.dataframe(meta["missed_pages"], use_container_width=True)
        unidentified = [x for x in meta["identified_pages"] if x.get("chapter") is None]
        if unidentified:
            st.warning(f"Unclassified source images: {len(unidentified)}. Check chapter membership and the inclusion setting.")
            st.dataframe(unidentified[:500], use_container_width=True)
        if meta["skipped_files"]:
            st.warning(f"Unreadable/crop-failed files skipped: {len(meta['skipped_files'])}")
            st.dataframe(meta["skipped_files"][:500], use_container_width=True)
        sheets = sorted(out_dir.glob("contact_sheet*.jpg"))
        if sheets:
            st.subheader("Selected chapter panel crops")
            sheet = st.selectbox("Preview sheet", sheets, format_func=lambda p: p.name)
            st.image(str(sheet), use_container_width=True)
        review_csv = out_dir / "crop_review.csv"
        if review_csv.exists():
            st.download_button("Download crop review coordinates (.csv)", review_csv.read_bytes(),
                file_name=review_csv.name, mime="text/csv", key="download_crop_review")
            st.caption("To correct a crop, edit its coordinates in this CSV and upload it on the next run.")
        chapter_csv = out_dir / "chapter_review.csv"
        if chapter_csv.exists():
            st.download_button("Download chapter assignments (.csv)", chapter_csv.read_bytes(),
                file_name=chapter_csv.name, mime="text/csv", key="download_chapter_review")
        fcpxml = out_dir / "MangaSyncAI_Resolve_Timeline.fcpxml"
        if fcpxml.exists():
            st.download_button("Download editable Resolve timeline (.fcpxml)", fcpxml.read_bytes(),
                file_name=f"Chapter_{meta['chapter']}_Resolve_Timeline.fcpxml", mime="application/xml", key="download_fcpxml")
        for filename, label, mime in [("MangaSyncAI_Timeline.otio", "Download OpenTimelineIO timeline (.otio)", "application/json"),
                                     ("MangaSyncAI_Timeline.csv", "Download timeline review (.csv)", "text/csv")]:
            file = out_dir / filename
            if file.exists():
                st.download_button(label, file.read_bytes(), file_name=filename, mime=mime, key=filename)
        if meta["timeline"].get("otio_warning"):
            st.warning(meta["timeline"]["otio_warning"])
        st.info(f"Caption anchors matched: {meta['timeline'].get('matched_panels', 0)} / {meta['panel_count']}. Review unmatched timing and crops.")
        safe_chapter = re.sub(r'[^A-Za-z0-9_-]+', '_', meta['chapter'])
        package = out_dir.parent / f"Chapter_{safe_chapter}_MangaSyncAI_Package.zip"
        if not package.exists() and st.button("Build media and reports ZIP"):
            partial = package.with_suffix(".zip.part")
            try:
                with st.spinner("Packaging media and reports..."):
                    with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                        for file in out_dir.rglob("*"):
                            relative = file.relative_to(out_dir)
                            if file.is_file() and relative.parts[0] not in {"_clean_pages", "_raw_panels"}:
                                archive.write(file, relative)
                    partial.replace(package)
            except Exception as exc:
                st.error(f"ZIP packaging failed: {exc}")
        if package.exists():
            with package.open("rb") as package_file:
                st.download_button("Download panel crops + audio + transcript + reports (.zip)", package_file,
                    file_name=package.name, mime="application/zip", key="download_package")
        st.caption(f"Saved locally: {meta['work_dir']}")
        st.info("Download buttons will not clear the results. Use Reset only when you want to start a different chapter. Reset does not delete saved output folders from disk.")

st.divider()
st.caption("OCR and caption matching need review. Import FCPXML or OTIO into a compatible editor and relink media if the project moves. Save a native Resolve .drp from Resolve.")
