# MangaSync AI v0.7.1

Local Streamlit app for cropping manga pages, matching visible captions to narration and exporting editable timelines.

## Setup on Windows

1. Extract the ZIP to a folder.
2. Install Python 3.11 with the Windows Python launcher and install Tesseract OCR. Add Tesseract to PATH or set `TESSERACT_CMD` to the full path of `tesseract.exe`.
3. Double-click `run_windows.bat`. It creates a local virtual environment and installs the requirements. Internet access is needed for installation and the first Whisper model download.
4. Open the local Streamlit address shown in the terminal. Select the manga folder or archive, enter the chapter number and select the narration MP3.
5. Press **Find chapter + Crop panels + Sync + Export FCPXML**. The page shows stage counts, a recent activity log, cropped previews and transcription progress.

For large sources, use a local folder and an MP3 path to avoid browser uploads. The app saves each run separately under `%USERPROFILE%\MangaSyncAI_Projects`. Reset clears the screen and inputs without deleting saved runs.

## Cropping and review

- Chapter and page labels are detected from filenames or OCR. Clearly labelled edge text is trimmed before panel detection. The app avoids guessing at labels inside artwork.
- Every selected page is processed in order. Unclassified pages are included by default and flagged for chapter review. In a multi-chapter folder this can include pages from other chapters. Check the source selection and reports.
- Missing numbered pages and failed crops pause export by default. Review `edit_plan.json` and `crop_review.csv` in the run's output folder. The optional incomplete-export setting allows an explicitly reviewed draft.
- Panel detection uses white gutters. Irregular layouts, embedded labels and unclear lettering may need correction. The app offers all contact sheets for review.
- To correct a page crop, download `crop_review.csv`, edit its left, top, right and bottom pixel coordinates, and upload it under **Optional corrected crop_review.csv** on the next run. Coordinates refer to the original, orientation-corrected image. You may keep only the rows you want to override.

## Timing and exports

Caption OCR runs in a small worker pool and is enabled by default. Whisper supplies word timestamps. The app matches OCR tokens in narration order, then interpolates between matches. This works best when narration repeats the visible text. Paraphrases, translations and weak OCR may remain unmatched. Review all timings, especially rows marked `interpolated_review`, in `MangaSyncAI_Timeline.csv`. No image is deliberately dropped to improve a match.

For optional multilingual paraphrase matching, activate the project virtual environment and run `python -m pip install -r requirements-semantic.txt`, then enable **Match paraphrases with optional multilingual model** in Project settings. This installs additional dependencies and downloads a model on first use. Semantic matches are also marked for review.

The output folder contains:

- `MangaSyncAI_Resolve_Timeline.fcpxml` — editable FCPXML with stills and narration
- `MangaSyncAI_Timeline.otio` — editable OpenTimelineIO timeline
- `MangaSyncAI_Timeline.csv` — timing, caption and crop review table
- `panel_crops_16x9/` and `chapter.mp3` — media
- `edit_plan.json`, `crop_review.csv`, `panel_caption_ocr.csv`, `transcript_words.json` and paginated contact sheets

Import FCPXML or OTIO into a compatible editor. Media references use absolute local file URLs. Relink the media if you move or unzip the package elsewhere. A native DaVinci Resolve `.drp` must be saved from Resolve after import.

## Checks

Run `python -m unittest discover -s tests -v` from the project directory after installing requirements. Tests cover timing, CSV parsing, export structure and selected-page bookkeeping with mocked detection. Actual OCR, Whisper transcription and editor import depend on installed tools and should be checked with your own sample chapter.

## v0.7.1 header fix

Chapter-range filenames such as `737-748 (71).png` are no longer interpreted as chapter 737, page 748. Header OCR now focuses on the top strip and accepts common OCR errors. Suspicious page labels are flagged instead of creating hundreds of false missing pages.

Use **Scan chapter headers for review** to download chapter_review.csv. Correct the chapter and page columns for uncertain images, or enter `exclude` in the chapter column for an image that should be left out. Upload the reviewed CSV before running. Unclassified images near the selected chapter pause processing by default so they can be reviewed.

For an existing installation, stop Streamlit, extract the hotfix ZIP directly into the folder containing app.py, and replace the code files when prompted. Keep the existing .venv folder. Then run start_existing.bat. For a fresh installation use run_windows.bat.

If the narration covers multiple chapters, set the chapter's start and end seconds under Narration range for this chapter. The app currently transcribes the full recording before selecting that range.