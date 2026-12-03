# Release history

## V3.13 — Ente Export Support

- Added an Ente Photos Export source in Restore dates for an export folder or ZIP.
- Reads per-album `metadata/` and legacy `.meta/` sidecars. Preserves paths and names in a separate destination; never edits the Ente export or deletes its sidecars.
- Added coverage for duplicate names across albums, Live Photo component filenames, changed or conflicting sidecars, hard-linked exports, and output conflicts.
- Google Takeout remains the default.

## V3.12 — Motion Edition settings polish

- Theme-aware native Settings dropdowns with aligned labels, matching control sizes, custom chevrons, keyboard focus and responsive wrapping.
- Existing preference values and handlers, GitHub Actions workflow and processing engine unchanged.

## V3.12 — Motion Edition

- Theme-aware colourful icons, overlapping toasts, real-state processing animations, startup feedback, skeleton loading and motion settings.
- Clean extended-length Windows paths in the UI; preserve raw paths in reports and recovery records.
- Optional Windows desktop shell and EXE/installer build scripts; existing processing engine unchanged.

## V3.12 — duplicate comparison improvements

- Serial numbers and clickable file names in both report views; native Windows reveal and open actions with bounded temporary archive copies.
- Higher-quality pair previews, synchronized zoom and scroll, fullscreen, and inline scan diagnostics.
- Versioned 256-bit colour-aware duplicate visual fingerprint. Older reports are unchanged. Retain the 40 MP limit and two-worker cap.
- ExifTool permission and restoration logic unchanged.

## V3.1.2 — explicit ExifTool consent

- Non-executing discovery; opt-in version validation and local execution for the current server lifetime.
- Explicit download permission, revocation, reapproval after executable changes, and no implicit execution in previews or filesystem-only jobs.
- CLI consent controls and permission regression tests.

## V3.1.1 — codebase cleanup

- All 86 existing regression cases reorganized into eight feature-based test modules under `tests/`; one additional served-version consistency test.
- Central `version.py`, updated startup and browser version labels, Windows test runner and current-only README.
- Restoration, duplicate, recovery, picker and other feature modules retained. The optional Colab CLI and fallback path browser remain supported.

## V3.1 — advanced duplicate detection and portable ExifTool

- Exact file, identical image content, visual similarity and comprehensive scan modes; distinct confirmed groups and similarity candidates.
- Metadata-independent pixel hashing, bounded image workers/decoding, SQLite fingerprint cache, ZIP support and comparison metadata.
- Portable ExifTool detection and checksum-verified installer; executable not bundled. Installer tests used fixtures, not the real Windows download.
- 86 regression tests in the prior build.

## V3.0 — restoration reliability

- Primary EXIF group verification rather than thumbnail date comparison; repaired IFD0 warning accepted only after verification.
- Skip unnecessary embedded writes; staged JPEG safety, before-copies, rollback and interrupted-write protection.
- Narrow known Vivo panorama trailer recovery and integrity checks; failed-record-only retries; warning counts and version label correction.
- 75 regression tests in the prior build.

## V2.1.4 — native picker and source isolation

- Native Windows COM file/folder dialogs, separate fresh source drafts and clear sources.
- Warn for destination path conflicts, not unrelated files. Media inventory independent of restoration plan enables previews and metadata without JSON.
- Removed unavailable controls. 63 regression tests in the prior build.

## V2.1.3 — compact interface and data management

- Segoe UI, muted status colors, compact progress, responsive layout, 30-row pagination and visible thumbnails.
- Celebration preferences independent of OS settings, test confetti, dashboard reset, recoverable archived history, cache and preference reset.
- Destination conflict policy including verified reuse, skip and new output subfolder; rename undated files enabled by default.
- 55 regression tests in the prior build.

## V2.1.2 — session and duplicate corrections

- Independent duplicate sources, accurate matching and extra-copy counts, Windows preview normalization, scan progress, navigation and completion events.
- Bounded ZIP drag/drop source resolution. 45 regression tests in the prior build.

## V2.1.1 — working analysis tools and setup

- Dedicated duplicate, health and benchmark results, ZIP benchmarking, ExifTool path detection and validation, compact toasts and native Canvas confetti.
- 37 regression tests in the prior build.

## Earlier releases — restoration and local application foundation

- Integrated approved frontend and local Python API, split ZIP and sidecar matching, date/GPS restoration, filename planning, extension repair and optional JSON cleanup.
- CSV/SQLite checkpoints, recovery and undo, partial apply, portable CSV import, archived JSON recovery, persistent ExifTool workers, resource graphs, health analysis and duplicate reports.
- Local path browser and preview support; later Windows builds use the native picker and preserve the fallback.

Historical tests are retained in the current feature-based suite. Current setup and limitations are in `README.md`.
