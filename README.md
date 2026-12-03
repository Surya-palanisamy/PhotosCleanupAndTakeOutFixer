# Takeout Manager for Google Photos and Ente Photos

**Version 3.13 — Ente Export Support**

A local-first Windows application that restores capture dates and metadata from **Google Takeout** and **Ente Photos** exports. The Google workflow can also correct filenames; Ente copies preserve the names and folders from the export. It also helps you find duplicate images, inspect your media library and recover previous restoration sessions.

Takeout Manager combines a Python processing engine with a responsive HTML, CSS and JavaScript interface. It can run in a web browser on your computer or as a standalone Windows desktop application.

> **Important:** Your media is processed locally. No photo upload or cloud account is required. Filesystem dates can be restored without ExifTool; writing embedded metadata requires ExifTool and your permission. Keep a backup of your original export before applying changes.

## Quick start: Ente Photos Export

1. In Ente Photos Desktop, open **Settings → Export data**, choose an export folder, and complete the export. An [Ente CLI export](https://help-content.ente.io/help/cli/photos) works too. Pause continuous exports while you restore.
2. Extract this application's source ZIP and open **start.bat** on Windows (Python 3.10+). In **Restore dates**, set **Source type → Ente Photos Export**.
3. Select **one Ente export folder or one ZIP** containing that folder, with album structure intact. Do not move, merge, or rename its JSON sidecars.
4. Choose a separate **Destination** folder, not inside or above the export. Keep **Embedded dates** off for filesystem-only restoration. Enable embedded dates for supported files, and GPS or captions as needed; ExifTool requires permission.
5. Select **Scan & preview**, review **Export capture date**, **Export GPS**, and **Export caption** on the preview, then **Apply / resume**. Unmatched or conflicting metadata is reported; those files are not copied.

For example, `Holidays/photo.jpg` matches `Holidays/metadata/photo.jpg.json`; earlier CLI exports use `Holidays/.meta/photo.jpg.json`. The app uses `photoTakenTime` first and falls back to `creationTime` for older Ente sidecars; it does not infer dates from filenames in Ente mode. Existing GPS stays in place if the sidecar has no usable location. The restored copies preserve album paths and filenames, including split Live Photo components when each has usable sidecar metadata. Separate album copies remain separate, even when the exports share hard links. Export and album bookkeeping JSON and `Trash/` are ignored.

The app never writes into the Ente export, never removes its JSON, and never reuses or overwrites existing Ente output media. Unmatched files and metadata stay in the original export, so the restored folder is **not** a replacement for that backup. No direct server backup, sign-in, upsync, or Ente database access is included. See [Ente’s export documentation](https://help-content.ente.io/help/photos/features/backup-and-sync/export).

## The issue

When you export your Google Photos library using Google Takeout, the downloaded or extracted files may show the date they were downloaded instead of the date they were originally taken. Photos may also have missing or incorrect embedded dates, GPS information or filenames.

Google Takeout stores additional information in separate JSON sidecar files. Takeout Manager reads these files, prepares a restoration plan and verifies the supported changes after applying them.

## Features

### Date and metadata restoration

- **Restore original capture dates** using `photoTakenTime.timestamp` from Google Takeout.
- **Restore Windows file timestamps:** Created, Modified and Accessed.
- **Restore embedded metadata:** supported EXIF and video dates, timezone offsets and GPS using ExifTool.
- Preserve existing GPS when Google Photos has no usable location, unless clearing it is explicitly enabled.
- Match standard, numbered, shortened and edited-file JSON sidecars where supported; review ambiguous matches manually.
- **Correct filenames** using the original capture date, including custom names and UUIDs without recognizable dates.
- Repair supported incorrect file extensions without converting media.
- Process ZIP archives directly, extracted folders or multiple explicitly selected sources.
- Preview proposed changes before applying them; detect destination conflicts without overwriting unrelated files.
- Keep, archive or delete eligible JSON sidecars. Keeping them is the default.

### Duplicate detection and library tools

- **Exact file duplicates:** SHA-256 matching, including videos.
- **Identical image content:** orientation-normalized pixel hashing, independent of filename and date-only metadata changes.
- **Visually similar images:** 256-bit visual fingerprints using luminance and colour information, with an adjustable threshold.
- **Comprehensive scan:** combines the available duplicate detection methods.
- Compare images side by side with high-quality previews, linked zoom, metadata details and Windows Explorer shortcuts.
- Analyse media health, storage usage, file signatures and potential Motion Photo or Live Photo candidates.
- Benchmark worker counts using read-only hashing tests.
- Browse existing media, sizes and available metadata even when JSON sidecars have already been removed.

### Reliability and recovery

- Scan reports, CSV backups and SQLite checkpoints.
- Pause, resume and safely stop supported operations.
- Retry failed files without reprocessing previously verified files.
- Stage JPEG metadata edits on copies and verify protected image data before committing changes.
- Preserve recognized Vivo panorama trailers using a guarded recovery method.
- Verify primary EXIF dates separately from thumbnail metadata; distinguish recoverable warnings from genuine errors.
- Undo supported filesystem dates, filenames and backed-up embedded tags; recover archived JSON sidecars.
- Keep recovery records when clearing the current run or archiving execution history.

### Interface and performance

- Responsive light and dark themes, colourful navigation icons and styled Settings dropdowns.
- Animated processing pipeline, skeleton loaders, progress animations, processing tips and completion confetti.
- Top-right overlapping toast notifications with success, warning and error colours.
- Real processing statistics, activity logs and optional CPU/RAM graphs.
- Native Windows file and folder selection dialogs.
- 30-file preview pagination, lazy thumbnails and persistent duplicate fingerprint caching.
- A 40-megapixel image hashing limit and a maximum of two concurrent image hashing workers to protect memory.
- Explicit ExifTool execution consent, with optional portable-tool installation.

## Preview

A typical restoration workflow looks like this:

```text
Takeout Manager  /  Workspace

Restore dates
  Sources:       D:\takeout.zip
  Destination:   D:\Restored Photos
  Timezone:      Asia/Kolkata
  Embedded tags: Enabled (ExifTool permission required)
  JSON cleanup:  Keep JSON files

  [Scan & preview]

Scan complete
  Images:        1,624
  Videos:        62
  Ready:         1,686

  [Apply / resume]

Restoration complete
  Verified:      1,686
  Errors:        0
  Progress:      100%
```

The counts above are illustrative. Actual progress and verification results are supplied by the Python engine. A progress bar reaching 100% does not by itself mean every file was successfully restored.

## Tutorial

### 1. Prepare your Google Takeout export

1. Visit [Google Takeout](https://takeout.google.com/).
2. Click **Deselect all**.
3. Select **Google Photos**.
4. Click **Next step**, choose your export preferences and create the export.
5. Download all archive parts once Google makes them available.
6. Keep the original ZIP files as backups.

You can select the ZIP archives directly in Takeout Manager. If you prefer extracted folders, preserve the original directory structure and keep the JSON sidecars beside their media files. Review any overlapping paths when combining multiple archives.

### 2. Download and launch Takeout Manager

There are two ways to run the application.

#### Option A — Windows executable (recommended for normal users)

After a successful GitHub build, open the repository's **Releases** page or the corresponding **Actions** build artifacts.

| Download | How to use |
| --- | --- |
| `TakeoutManagerPortable.exe` | Run the single-file executable. |
| `TakeoutManagerDesktop.zip` | Extract the entire archive, then run `TakeoutManager.exe` inside the extracted application directory. |
| `SHA256SUMS.txt` | Compare SHA-256 hashes to verify the downloaded release files. |

The compiled application includes its Python runtime. You do not need to install Python separately. Windows 10/11 x64 and [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) are required for the desktop interface.

> The source ZIP is not itself an executable. If no build assets have been published, use Option B or the build instructions below. Unsigned executables may produce a Windows SmartScreen warning; only run trusted builds.

#### Option B — Run from source

Install [Python](https://www.python.org/downloads/) 3.10 or newer (Python 3.12 x64 is recommended for consistent desktop builds). Enable **Add Python to PATH** if offered by the installer.

Extract the complete project, open Command Prompt or PowerShell inside its root directory and run:

```powershell
python --version
python -m pip install -r requirements-optional.txt
python app.py
```

Alternatively, double-click `start.bat` after installing the recommended optional dependencies.

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) and keep the Python terminal running. Do not open `web/index.html` directly: the interface requires the local Python API.

To run the dedicated desktop window from source instead, close the browser-mode server first, install Python 3.12 x64 and WebView2, then run:

```powershell
py -3.12 -m pip install -r requirements-desktop.txt
py -3.12 desktop.py
```

### 3. Configure ExifTool (optional)

ExifTool is necessary for embedded date, GPS and supported video metadata restoration. It is not necessary for filesystem-only restoration.

Takeout Manager searches for an existing executable without launching it. If you want to use embedded restoration, open the ExifTool setup dialog and choose one of the following:

- **Allow & verify:** approve execution of a trusted executable and verify its version.
- **Browse executable:** select your existing `exiftool.exe`.
- **Download & allow:** download the pinned official Windows x64 portable distribution and verify its checksum before installation.
- Choose filesystem-only restoration if you do not want to use ExifTool.

You can also download ExifTool manually from [exiftool.org](https://exiftool.org/). Rename `exiftool(-k).exe` to `exiftool.exe` and keep the accompanying `exiftool_files` folder beside it.

The binary is **not bundled** in the current source distribution. The portable installer and instructions are included; internet access is required for its initial download. After setup, normal restoration works offline.

Remembering the executable location does not remember execution permission. Approval expires when the server closes and must be renewed if the checked executable changes. Permission can also be revoked while no job is active. This is application-level consent, not a Windows security sandbox.

### 4. Restore your photos and videos

1. Open **Restore dates**.
2. Select your ZIP archive(s) or extracted folder(s). For ZIP processing, choose an output directory. Selecting a folder operates on the existing media in that folder, so use a copied folder for your first test.
3. Review the restoration options: embedded metadata, GPS, filenames, timezone, workers and JSON cleanup.
4. Click **Scan & preview**.
5. Review the planned dates, filenames, metadata and any issues. Missing JSON or ambiguous matches should be investigated before applying changes.
6. Click **Apply / resume** to apply the saved plan.
7. Review the final results and inspect sample files in Windows Properties. For errors, open the reports and use **Retry failed files** where appropriate.

Start with a small test collection. A new restoration starts with a clean source selection; previous sessions are available under **Runs & reports**.

### 5. Find duplicates

Open **Find duplicates**, select the intended sources (folders only, ZIPs only, or both), and choose a detection method.

| Method | What it finds |
| --- | --- |
| Exact file duplicates | Byte-for-byte identical media, regardless of filename. |
| Identical image content (default) | Matching decoded image content, even if capture dates or GPS tags differ. |
| Visually similar images | Potential resized, recompressed or edited copies. |
| Comprehensive scan | The available exact, pixel and visual matching methods. |

Click **Find duplicates** and review the report. Use **Compare** to inspect the matched files and their metadata. For ZIP members, opening an original image creates a bounded temporary copy; revealing the archive opens its location in Explorer.

Visual similarity is a heuristic, not proof that two images are identical. A Hamming distance of zero means the fingerprints match, not necessarily that all original pixels or metadata match. No duplicate scan automatically deletes media.

### 6. Analyse your library and recover previous runs

Open **Library & recovery** for health and storage reports, worker benchmarking and supported recovery operations. Open **Runs & reports** to revisit saved sessions and download CSV reports.

Use **Clear current run** to clear the dashboard without removing saved reports. Clearing execution history or resetting all application data archives session records rather than deleting your restored media or recovery backups.

## Restoration settings

| Setting | Default / purpose |
| --- | --- |
| Embedded metadata | Enabled; requires ExifTool consent. |
| Restore GPS locations | Enabled when embedded restoration is enabled. |
| Clear missing GPS | Disabled; existing GPS is preserved. |
| Restore descriptions | Disabled; opt in when needed. |
| Rename mismatched filenames | Enabled. |
| Rename files without dates | Enabled. |
| Force filename standardization | Disabled; matching recognizable names are preserved. |
| Filename date fallback | Disabled; optional for supported dated filenames. |
| Fixed timezone | `Asia/Kolkata`; configurable. |
| Restoration workers | 8 by default; adjustable from 1 to 32. |
| Adaptive workers | Disabled by default; bounded adjustment when enabled. |
| JSON cleanup | Keep. |
| Image hash limit | 40 MP, with two concurrent image hashing workers. |
| Animation intensity | Enhanced; Balanced, Minimal and Disabled are available. |
| Resource-aware animations | Reduce decorative effects at high CPU/RAM usage when monitoring is available. |
| Confetti | Always show for successful verified restoration by default; separately configurable. |

Existing saved plans retain the configuration used when they were created.

## Warning: backups and JSON cleanup

Keep your original Takeout archives and application recovery records. If you enable JSON deletion, eligible sidecars are permanently deleted after applicable successful processing and safety checks. Unresolved issues can block cleanup. Archive mode provides an alternative that allows supported recovery.

**Recommended first run:**

1. Preserve the original export and use a small copied sample.
2. Keep all JSON sidecars.
3. Review the proposed changes before applying.
4. Verify dates, location, filenames and image readability after restoration.
5. Keep the complete saved session folder and original backups.
6. Only enable deletion if you are sure you no longer require the original JSON files.

JPEG restoration may create byte-for-byte recovery copies and temporary staging files. Allow additional free disk space. Embedded metadata undo restores supported backed-up tags; it does not guarantee the exact original file bytes or every proprietary tag. Original media backups remain essential.

## Which dates are restored?

| Date or metadata | Method |
| --- | --- |
| Windows Created, Modified and Accessed | Windows filesystem APIs. |
| Image Date taken, CreateDate and ModifyDate | ExifTool, for supported formats and tags. |
| Supported video creation metadata | ExifTool, depending on the video container. |
| GPS latitude, longitude and altitude | Edited Google Photos `geoData`, where available and supported. |

The primary target is `photoTakenTime.timestamp`. The original `creationTime` may be recorded in reports but is **not automatically used as a fallback capture date** in this release. A filename-based fallback can be enabled separately for supported filenames.

The Unix timestamp represents an absolute instant. Windows displays it in the computer's configured timezone. Embedded local dates use the selected fixed timezone and supported offset fields; automatic location-based timezone detection is not implemented.

## How it works

A Google Takeout media file and its sidecar may look like this:

```text
IMG_1234.jpg
IMG_1234.jpg.supplemental-metadata.json
```

For a restoration, Takeout Manager:

1. Enumerates selected folders or ZIP members and records their media inventory.
2. Matches JSON sidecars using supported names, titles and other matching rules.
3. Reads capture timestamps and edited location information.
4. Builds a restoration plan, checks destination conflicts and reserves filenames.
5. Extracts applicable ZIP entries safely and validates their CRCs.
6. Backs up existing timestamps and supported original metadata.
7. Verifies existing tags and performs necessary embedded metadata writes with authorized ExifTool.
8. Applies filename changes and restores filesystem timestamps.
9. Verifies the result, updates checkpoints and records successes, warnings and failures.

JPEG writes use staging and integrity checks. Recognized Vivo panorama trailers can be preserved using a guarded fallback; unknown trailers are not automatically removed. No resizing or recompression is performed by the restoration engine.

### JSON name matching

| Media file | Example matching sidecar |
| --- | --- |
| `photo.jpg` | `photo.jpg.supplemental-metadata.json` |
| `photo.jpg` | `photo.jpg.json` |
| `photo(1).jpg` | `photo.jpg.supplemental-metadata(1).json` |

Matching also handles supported shortened and edited-file patterns. Ambiguous matches require review instead of guessing.

### Filename correction

Standardized filenames use the capture date and time:

```text
IMG_20250611_220851.jpg
VID_20250611_220851.mp4
```

Collision suffixes are used where necessary. Existing date/time names and matching date-only names are preserved unless the selected settings require renaming. File extension repair changes recognized incorrect extensions without converting the underlying media.

## Application data and privacy

| Running mode | Application data root |
| --- | --- |
| Python source | The application project directory. |
| Compiled Windows EXE | `%LOCALAPPDATA%\TakeoutManager` |

For the compiled edition, press **Win + R** and enter `%LOCALAPPDATA%\TakeoutManager` to open the data root.

```text
TakeoutManager/
├── data/
│   ├── settings.json
│   ├── <session-id>/
│   │   ├── config.json
│   │   ├── inventory.csv
│   │   ├── plan.csv
│   │   ├── backup.csv
│   │   ├── results.csv
│   │   ├── issues.csv
│   │   ├── summary.json
│   │   └── jpeg_recovery/
│   └── recovery_archive/
├── tools/
│   └── exiftool/
├── webview_profile/
└── desktop.log
```

Session files appear as needed. Restored media remains in your selected destination or source folder, not inside the application data directory by default.

The application serves an authenticated local API on `127.0.0.1:8765`. Do not expose it through port forwarding or a public tunnel. Normal media processing requires no internet connection. Optional ExifTool downloads and explicitly authorized OpenStreetMap location viewing require network access; map requests may disclose the displayed coordinates to that service.

Never commit personal photos, original archives, backup CSVs, recovery records or application data to a public repository. Import CSV report fields as text in spreadsheet software.

## Build the Windows executable

Install Python 3.12 x64 on a Windows computer. Open Command Prompt in the project folder and run:

```cmd
py -3.12 --version
build_windows.bat
```

The build script creates a virtual environment, installs dependencies, runs regression tests and builds both executable editions using PyInstaller. Run it from an open terminal so errors remain visible.

After a successful build:

```text
dist/
├── TakeoutManager/
│   └── TakeoutManager.exe
└── TakeoutManagerPortable.exe
```

Distribute the complete `TakeoutManager/` directory for the desktop edition. The portable executable can be distributed by itself, but it still stores persistent data under `%LOCALAPPDATA%\TakeoutManager`.

An optional Inno Setup script, `installer.iss`, is included for generating a Windows setup installer. Compile it separately after a successful directory build. Neither the source package nor the automatic GitHub workflow includes a precompiled setup installer.

## Automatic builds with GitHub Actions

The repository includes `.github/workflows/build-windows.yml`.

| Trigger | Result |
| --- | --- |
| Push to `main` | Run tests on Linux and compile Windows executables on a Windows runner. |
| Push a `v*` tag | Run tests, build and publish release assets. |
| Manual workflow dispatch | Build on demand. |

Create a GitHub repository and push the project files, including `.github/` and `.gitignore`. Review staged files before publishing to avoid exposing private data.

For an existing repository:

```cmd
git add .
git status
git commit -m "Update Takeout Manager"
git push origin main
```

Open **Actions → Build Takeout Manager for Windows**, select a successful run and download `TakeoutManager-Windows-x64` from Artifacts. Artifacts are configured to expire after 14 days.

To publish a release, push a new, unused version tag (for example `v3.12` if it does not exist yet):

```cmd
git tag v3.12
git push origin v3.12
```

The workflow publishes the portable EXE, desktop ZIP and `SHA256SUMS.txt` to GitHub Releases. It does not bundle ExifTool or generate the Inno Setup installer.

Standard GitHub-hosted runners are generally free for public repositories, subject to GitHub's applicable terms and limits. A private repository may have usage quotas or charges. The workflow must complete successfully before its executable assets exist.

## Dependencies

| Dependency | Purpose |
| --- | --- |
| Python standard library | Local server, ZIP/JSON processing, hashing, database and file operations. |
| Pillow | Image thumbnails, pixel hashes, visual matching and deeper integrity checks. |
| psutil | Optional CPU/RAM monitoring and resource-aware effects. |
| tzdata | Timezone database on systems without one. |
| ExifTool | Optional for filesystem-only use; required for supported embedded metadata writes. |
| FFmpeg | Optional video thumbnail support when available on PATH. |
| PyWebView / WebView2 | Dedicated Windows desktop interface. |
| PyInstaller | Developer-only Windows executable packaging. |

No Node.js, Docker, external animation framework or cloud backend is required.

## Run the tests

Install the optional test dependencies and run:

```powershell
python -m pip install -r requirements-optional.txt
python -m unittest discover -s tests -v
```

You can also use `run_tests.bat`. The feature-organized suite contains 113 test cases in this release, covering restoration, metadata, recovery, duplicates, permissions, file browsing, library analysis and UI source checks. Some tests use simulated ExifTool responses, and platform-specific tests may be skipped. Passing tests does not certify every real-world image or Windows runtime operation.

## Limitations

- The desktop edition targets Windows x64. Windows Created timestamps and native Windows dialogs are platform-specific. Non-Windows source/Colab operation has reduced filesystem capabilities.
- Missing JSON or missing capture dates cannot be reconstructed reliably without an alternative trusted target. Previewing existing media remains available.
- ExifTool and format support determine which embedded tags can be written and verified. Unsupported or malformed media may need manual review.
- Image hashing and larger comparison previews have a **40 MP** safety limit. Some multi-frame, HEIC/RAW or unsupported images cannot be pixel-hashed; exact-file hashing remains available when files are readable.
- Pixel matching is not a guarantee of identical EXIF, proprietary trailers or animation content. Visual candidates may contain false matches or miss edited copies.
- Library health checks are diagnostic, not complete media integrity certification. Worker benchmarks measure sampled hash throughput, not actual metadata restoration speed.
- Fingerprint cache invalidation uses file/archive signatures; edits that deliberately preserve those signatures may require clearing the cache.
- Browser drag-and-drop does not disclose arbitrary absolute paths; ambiguous drops may require folder selection. Archive preview and extraction sizes are bounded.
- Copying files, cloud sync and external applications can change filesystem timestamps after restoration.
- Actual Windows dialogs, live metadata writes and packaged EXE operation should be validated on a copied sample. Unsigned executables may trigger security warnings.

## Troubleshooting

| Message or symptom | What it means / what to do |
| --- | --- |
| `python` is not recognized | Install Python and enable PATH, or use the `py` launcher. |
| `No runtime installed that matches 3.12` | Install Python 3.12 x64 before building; with the Python install manager, use `py install 3.12`. |
| No `dist/` folder | Build did not complete. Run `build_windows.bat` from an open terminal and inspect the first error. |
| Desktop window does not open | Check WebView2 Runtime, whether port 8765 is in use and `desktop.log`. Close any existing Takeout Manager instance. |
| ExifTool unavailable or permission required | Select a trusted executable or use Download & allow. Grant approval, or start a new filesystem-only plan. |
| No JSON / date | No reliable Takeout capture timestamp was found. Keep the existing media unchanged and inspect the sidecars. |
| Destination conflict | A planned output path is occupied or unsafe. Choose a new destination, skip conflicting files or use verified reuse when offered. |
| Image hash unavailable | Click View reasons or inspect `issues.csv`. The image may exceed 40 MP or have an unsupported format. This is not proof of corruption. |
| Date-edited duplicate not detected | Use Identical image content or Visually similar images instead of exact SHA-256 alone. |
| Preview unavailable | Check Pillow, the file format, size limits and access permissions. FFmpeg may be needed for video thumbnails. |
| Finished with errors | Review `issues.csv`, `results.csv` and `errors.log`. Preserve the session and original export; retry failed files rather than reprocessing the whole library. |
| Confetti does not play | Check the Celebration animations preference. Confetti requires a qualifying verified restoration without failures. |
| Old interface after updating | Stop the old server, start the new version and refresh with Ctrl+F5 in browser mode. |

## Updating Takeout Manager

1. Stop the existing application safely.
2. Back up the original media and complete application data directory.
3. Extract the new source or desktop ZIP into a separate folder, or replace the portable executable while it is closed.
4. For source updates, copy the old `data/` and installed `tools/exiftool/` directories if required. Frozen desktop builds use the same persistent LocalAppData root.
5. Start the new version, verify saved sessions and renew ExifTool consent when needed.

Already verified photos do not need another restoration just because the application was updated.

## Contributing

Suggestions, bug reports and pull requests are welcome. When reporting an issue, include the application version, Windows and Python versions where relevant, steps to reproduce, and a sanitized error message. Remove personal filenames, GPS coordinates and private recovery records before posting publicly.

Please preserve the existing safety checks and add regression tests for new changes. See `CHANGELOG.md` for the release history.

## License

A project license has not yet been selected. Add a `LICENSE` file and update this section before granting redistribution or reuse rights. Python, Pillow, ExifTool, PyWebView and other dependencies have their own applicable licenses and notices.

## Disclaimer

Takeout Manager is an independent project and is not affiliated with, endorsed by or sponsored by Google LLC. Google Photos and Google Takeout are names of Google products.

The application is provided as-is, without warranty. Always keep original media and recovery backups, review the restoration plan and test on copied files before applying changes to an important collection.
