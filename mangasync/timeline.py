"""Local speech-timing and FCPXML export helpers.

This deliberately performs sequential timing, not visual/dialogue semantic matching.
"""
from pathlib import Path
import xml.etree.ElementTree as ET
from .media import audio_duration


def transcribe_words(audio_path: Path, model_size: str = "tiny", device: str = "auto", progress=None):
    try:
        from faster_whisper import WhisperModel, BatchedInferencePipeline
    except ImportError as exc:
        raise RuntimeError("Audio transcription package missing. Run run_windows.bat again.") from exc
    try:
        import ctranslate2
        cuda_available = ctranslate2.get_cuda_device_count() > 0
    except Exception:
        cuda_available = False
    use_cuda = device in ("auto", "cuda") and cuda_available

    def transcribe(target):
        model = WhisperModel(model_size, device=target, compute_type="float16" if target == "cuda" else "int8")
        options = dict(word_timestamps=True, vad_filter=True, vad_parameters={"min_silence_duration_ms": 500})
        if target == "cuda":
            segments, info = BatchedInferencePipeline(model=model).transcribe(str(audio_path), batch_size=8, **options)
        else:
            segments, info = model.transcribe(str(audio_path), **options)
        words = []
        for seg in segments:
            for word in (seg.words or []):
                token = (word.word or "").strip()
                if token:
                    words.append({"word": token, "start": max(0.0, float(word.start)),
                                  "end": max(float(word.start), float(word.end))})
            if progress:
                progress(float(seg.end), float(getattr(info, "duration", 0) or seg.end), target)
        if not words:
            raise RuntimeError("Speech words were not detected. Check the narration.")
        return words, getattr(info, "language", None), target

    if use_cuda:
        try:
            return transcribe("cuda")
        except Exception:
            if progress:
                progress(0, 1, "CUDA failed; retrying on CPU")
    return transcribe("cpu")


def _xml_time(frames: int, fps: int) -> str:
    return f"{frames}/{fps}s"


def _file_uri(path: Path) -> str:
    return path.resolve().as_uri()


def create_fcpxml(output_dir: Path, panels: list, audio_path: Path, words: list,
                  fps: int = 30, resolution=(1920, 1080), semantic_encoder=None,
                  audio_start=0.0, audio_end=None) -> dict:
    """Export a frame-contiguous FCPXML, editable OTIO and a review CSV."""
    import csv
    from .sync import align_panels, timing_boundaries
    output_dir, audio_path = Path(output_dir), Path(audio_path)
    if not panels or not audio_path.is_file():
        raise ValueError("Panels and a readable narration file are required.")
    if fps <= 0:
        raise ValueError("Frame rate must be positive.")
    full_seconds = audio_duration(audio_path)
    audio_start = float(audio_start)
    audio_end = full_seconds if audio_end is None else min(float(audio_end), full_seconds)
    if not 0 <= audio_start < audio_end <= full_seconds:
        raise ValueError('Narration range must be within the audio duration.')
    seconds = audio_end - audio_start
    selected_words = [dict(w, start=max(0.0, float(w['start'])-audio_start),
                           end=min(seconds, float(w['end'])-audio_start))
                      for w in words if float(w['end']) > audio_start and float(w['start']) < audio_end]
    if words and not selected_words:
        raise ValueError('No transcribed speech in the selected narration range. Check the start and end times.')
    align_panels(panels, selected_words)
    if semantic_encoder is not None:
        from .sync import align_semantic
        align_semantic(panels, selected_words, semantic_encoder)
    bounds = timing_boundaries(panels, seconds, fps)
    total = bounds[-1]
    for i, panel in enumerate(panels):
        panel["audio_start"] = bounds[i] / fps
        panel["audio_end"] = bounds[i+1] / fps
    root = ET.Element("fcpxml", {"version": "1.10"})
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", {"id": "r1", "name": f"FFVideoFormat{resolution[0]}x{resolution[1]}p{fps}",
        "frameDuration": f"1/{fps}s", "width": str(resolution[0]), "height": str(resolution[1]),
        "colorSpace": "1-1-1 (Rec. 709)"})
    for i, panel in enumerate(panels):
        path = output_dir / panel["crop_path"]
        if not path.is_file():
            raise FileNotFoundError(path)
        asset = ET.SubElement(resources, "asset", {"id": f"r{i+2}", "name": path.name,
            "start": "0s", "duration": _xml_time(total, fps), "hasVideo": "1", "hasAudio": "0", "format": "r1"})
        ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": _file_uri(path)})
    audio_id = f"r{len(panels)+2}"
    asset = ET.SubElement(resources, "asset", {"id": audio_id, "name": audio_path.name, "start": "0s",
        "duration": _xml_time(round(full_seconds*fps), fps), "hasVideo": "0", "hasAudio": "1", "audioSources": "1"})
    ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": _file_uri(audio_path)})
    library = ET.SubElement(root, "library")
    event = ET.SubElement(library, "event", {"name": "MangaSync AI"})
    project = ET.SubElement(event, "project", {"name": "MangaSync AI Chapter"})
    sequence = ET.SubElement(project, "sequence", {"format": "r1", "duration": _xml_time(total, fps),
        "tcStart": "0s", "tcFormat": "NDF", "audioLayout": "stereo", "audioRate": "48k"})
    spine = ET.SubElement(sequence, "spine")
    for i, panel in enumerate(panels):
        clip = ET.SubElement(spine, "asset-clip", {"name": f"Page {panel['page']} Panel {panel['panel']}",
            "ref": f"r{i+2}", "offset": _xml_time(bounds[i], fps), "start": "0s",
            "duration": _xml_time(bounds[i+1]-bounds[i], fps), "tcFormat": "NDF"})
        if i == 0:
            ET.SubElement(clip, "asset-clip", {"name": "Chapter narration", "ref": audio_id,
                "offset": "0s", "start": _xml_time(round(audio_start*fps), fps), "duration": _xml_time(total, fps), "lane": "-1"})
    xml_path = output_dir / "MangaSyncAI_Resolve_Timeline.fcpxml"
    ET.indent(root, space="  ")
    ET.ElementTree(root).write(xml_path, encoding="utf-8", xml_declaration=True)
    csv_path = output_dir / "MangaSyncAI_Timeline.csv"
    fields = ["page", "panel", "source_image", "crop_path", "audio_start", "audio_end",
              "ocr_caption_text", "match_confidence", "sync_status", "crop_status"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(panels)
    otio_path = output_dir / "MangaSyncAI_Timeline.otio"
    otio_error = None
    try:
        import opentimelineio as otio
        rt = lambda frames: otio.opentime.RationalTime(frames, fps)
        tr = lambda start, duration: otio.opentime.TimeRange(rt(start), rt(duration))
        timeline = otio.schema.Timeline(name="MangaSync AI Chapter")
        video = otio.schema.Track(name="Manga panels", kind=otio.schema.TrackKind.Video)
        audio = otio.schema.Track(name="Narration", kind=otio.schema.TrackKind.Audio)
        for i, p in enumerate(panels):
            ref = otio.schema.ExternalReference(target_url=_file_uri(output_dir / p["crop_path"]), available_range=tr(0, total))
            clip = otio.schema.Clip(name=f"Page {p['page']} Panel {p['panel']}", media_reference=ref,
                source_range=tr(0, bounds[i+1]-bounds[i]))
            clip.metadata["mangasync"] = {k: str(p.get(k, "")) for k in ("ocr_caption_text", "sync_status", "crop_status")}
            video.append(clip)
        audio.append(otio.schema.Clip(name="Chapter narration",
            media_reference=otio.schema.ExternalReference(target_url=_file_uri(audio_path), available_range=tr(0, round(full_seconds*fps))),
            source_range=tr(round(audio_start*fps), total)))
        timeline.tracks.append(video)
        timeline.tracks.append(audio)
        otio.adapters.write_to_file(timeline, str(otio_path))
    except ImportError:
        otio_error = "OpenTimelineIO is missing. Install requirements to enable .otio export."
    return {"fcpxml": str(xml_path), "timeline_csv": str(csv_path),
            "otio": str(otio_path) if otio_error is None else None, "otio_warning": otio_error,
            "audio_duration_seconds": seconds, "transcribed_words": len(words), "panel_count": len(panels),
            "fps": fps, "matched_panels": sum(p.get("sync_status") in ("caption_match_review", "semantic_match_review") for p in panels),
            "timing_method": "Ordered OCR token matching with interpolation; review required."}
