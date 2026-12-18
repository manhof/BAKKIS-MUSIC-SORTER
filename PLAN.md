# BAKKIS MUSIC SORTER v2 — rebuild plan

Status: v3.2.0 minor update implemented on `manhof-3.x-update` (Belter Promo integration with WKWebView JWT auth, per-track Radio/Extended mix deduplication, native Send-to-Dropbox API delivery, and Pass actions).

## Goal

Rebuild and evolve the app with a modern UI (pywebview + HTML/CSS/JS) that is **fast and responsive**, keeps **full feature parity** with v1, integrates unified promo review across Inflyte and Trackstack, and can be **shared with other DJs and friends** as a double-clickable macOS app.

## Decisions

| Topic | Decision |
|---|---|
| UI toolkit | Leave Tkinter. **pywebview** (WKWebView on macOS) with an HTML/CSS/JS frontend, Python backend. |
| Scope of the rebuild | **Full parity** with the old app, redesigned UX, plus encrypted local storage and unified promo review. |
| File handling | **Move by default**, **Copy** as a setting. Warn once that moving breaks Rekordbox/Serato library links. |
| Platform | **macOS only.** |
| Playback | **Drop mpv.** Play audio in WebKit via `<audio>` served by a local HTTP server with Range support. Removes the mpv/dylib packaging problem and makes seeking instant. |
| Branching | Build on a new branch `v2-pywebview` off `main`. Keep v1 working until v2 reaches parity. |
| Language | **English everywhere**: UI, README, docs. No other languages for now. |
| Signing | Build script supports **both**: unsigned (default, free) and Developer ID signed + notarized (when an Apple Developer account exists). |
| Architecture | **Universal** app (Apple Silicon + Intel), built with python.org Python 3.12 universal2. Minimum **macOS 13 Ventura**. |
| Distribution | **GitHub Releases** (zip per version). App name "BAKKIS MUSIC SORTER", version 2.0.0, bundle id `com.bakkis.music-sorter`. |
| License | **Open source, MIT** (decided). The app doubles as a promo tool. BAKKIS name and logo excluded from the license. Audit git history for personal data before the repo goes public. |
| Promo & support | Discreet only, no popups: "Follow BAKKIS" music links + one support link (Buy Me a Coffee / Ko-fi suggested, plus GitHub Sponsors button) in README, Settings → About (see "Ko-fi spots" below; the end screen keeps only the Follow links). Links open in the browser; the app sends no data. In the app: Spotify, SoundCloud, Instagram, Beatport, Traxsource, bakkis.com (done). **README links: bakkis.com (https://bakkis.com), Instagram (https://www.instagram.com/bakkismusic/) and all streaming links via songshare (https://songshare.com/artist/z7iy15wo).** Support: Ko-fi https://ko-fi.com/bakkis (in the app; also in README and a GitHub Sponsor button via .github/FUNDING.yml). |
| Copies (2.0.0) | Copy mode writes to a separate `BAKKIS_SORTED_COPIES` tree (never mixed with moved tracks; safe to delete). Discover's hearted folders go there too. |
| Sorting in steps (2.0.0) | Flexible, no "next step" button. A folder inside a sorted tree is sorted **in place** (`Genre Sort/Techno/Quick Sort/Keep`) and always **moved** (the files are ours). Rescans skip preset folders there. Shown as an example workflow: one line on the end screen after a grid sort, a "Workflows" block in the H guide, and README. |
| Date folders (2.0.0) | Per preset (simple on/off in Edit presets). Settings → "Date folders for new presets" (default off) only sets what new presets start with. Promos and Demos start dated. Presets saved before keep the old global setting. |
| Empty folders (2.0.0) | "Remove source folders that become empty" is **on by default** (move mode only; undo recreates them). |
| Welcome (2.0.0) | Personal "Hi, I'm BAKKIS" card once on first launch (replaces the auto-opening guide; points to H), reopen from Settings → About → "Why I built this". No trademark names ("Tinder") in the app. |
| Ko-fi spots (2.0.0) | Settings → About, a quiet link on the welcome card, one toast after 250 sorted tracks (once), README + FUNDING.yml. **Not** in the top bar or on the end screen. |
| Settings layout (2.0.2) | Main view: Music folder, Sorting (Move/Copy, with "Remove folders that become empty" under Move; Swipe direction), Playback, Presets. Everything else in a collapsed **Advanced** part (Files, Controls, Look and sound, Features, Startup, Reset all settings). Options without effect are hidden (copy-only / move-only). "Show advanced features" is gone: Discover and the BPM/key filter are on by default with their own switches; playlist export is always available. Welcome card closes only via its button, Enter or Esc. |
| Updates (2.1.0) | One-click **Update now** (toast at startup and in About): downloads the release zip, verifies the SHA-256 GitHub publishes for the asset, unpacks next to the app, checks bundle id + version, then a helper swaps the bundles after the app quits and reopens it. Only on the user's click; never in the background. No quarantine on the new app, so no second "Open Anyway". Running from source or from App Translocation falls back to the download link. |
| Version 2.1.2 | Integrated unified promo review queue (`⚡ Review All Promos`) across Inflyte and Trackstack, macOS Keychain 256-bit AES-256 encrypted SQLite database (`bakkis.db`), burst-first token-bucket API rate limiting, live connection indicators, and direct high-quality downloads into `~/Music/Inflyte Music`. |
| Version 2.1.3 | Dedicated promo caught-up empty state ("All Caught Up!"), and in-app Promo Review History drawer with instant search, delivery status indicators (Inflyte Dropbox auto-sync vs Trackstack direct downloads), and SQLite feedback retrieval. |
| Version 2.1.4 | Frontend architecture & style modularization: segmented monolithic `panels.js` into modular `web/drawers/` controllers and monolithic `app.css` into domain `web/css/` stylesheets. |
| Version 2.1.5 | Modularized metadata (`metadata/`), config (`config/`), and segmented server test suite. |
| Version 3.0.0 | Major Milestone (`__version__ = "3.0.0"`). Unified Promo Reviewer across Inflyte + Trackstack, offline stash travel mode, native Apple Silicon `libsonare` BPM/key/drop detection, waveform BLOB storage, 50-track lookahead pipeline, virtual scrolling queue, domain modular stylesheets (`web/css/`) and drawers (`web/drawers/`), and complete subsystem modularization. |
| Version 3.0.1 | Patch Update (`__version__ = "3.0.1"`). Dual-workflow onboarding split (Workflow 1: Local Sorter primary / Workflow 2: Promo Reviewer), completion screen action button isolation between local and promo modes, and explicit Semantic Versioning enforcement (`docs/VERSIONING.md`). |
| Version 3.0.2 | Patch Update (`__version__ = "3.0.2"`). README Getting Started shortcuts formatted onto distinct lines with bullets for improved scannability across both workflows. |
| Version 3.0.3 | Patch Update (`__version__ = "3.0.3"`). Decoupled `libsonare` DSP from synchronous `read_meta()`, split `WarmupEngine` into Fast I/O + windowed DSP worker, converted promo prefetch to priority queue with current-track head-start, added non-blocking WKWebView async `fetch()`, parallelized Inflyte/Trackstack boot, and gated frontend upcoming preloads until `playback:playing`. |
| Version 3.0.4 | Patch Update (`__version__ = "3.0.4"`). Unified promo card breadcrumb root label from `"Inflyte Promo Box"` to `"Promos"` across Inflyte and Trackstack releases, updated done-screen fallback checks, and disabled saving `"Promos"` as a local default folder in Settings. |
| Version 3.1.0 | Minor Update (`__version__ = "3.1.0"`). Rebranded to **Music Sorter**, renamed default sorted output folders to `SORTED_MUSIC` / `SORTED_MUSIC_COPIES` (with backwards-compatible detection for legacy `BAKKIS_SORTED*`), migrated runtime config dir (`~/Library/Application Support/Music Sorter`), SQLite DB (`music_sorter.db`), and macOS Keychain/bundle ID (`com.musicsorter.app`), and added a dedicated Credits & Thanks section honoring BAKKIS in Settings → About and README. |
| Version 3.1.1 | Patch Update (`__version__ = "3.1.1"`). Fixed silent Trackstack session expiration: added JWT `exp` validation, live WebView auth truthiness, HTTP 401/403 & tRPC `UNAUTHORIZED` disconnection (`TrackstackAuthExpiredError`), `app_logs` logging for promo load errors, and an amber `Trackstack · Re-sign in` pill + one-click Sign In warning toast in `"all"` mode. |
| Version 3.1.2 | Patch Update (`__version__ = "3.1.2"`). Added live `vX.Y.Z` version pill badges next to **MUSIC SORTER** on the Welcome Hub hero and top bar (auto-hidden on narrow viewports) populated dynamically from `S.version`. |
| Version 3.2.0 | Minor Update (`__version__ = "3.2.0"`). Integrated **Belter Promo** (`dj.belter.promo`) as a third DJ promo service with JWT auth & session-expiry detection, per-track cards with Radio/Extended mix pairing, native Send-to-Dropbox delivery (with 202 polling & local fallback), Pass (`not_for_me`) actions, and unified Welcome Hub / top bar / Promo History UI support. |
| Contact | `bakkis@bakkis.com` in README, at the bottom of Settings (version + Contact), and a "Report a problem" button (prefilled e-mail with app + macOS version). |

## Problems found in v1 (fix or avoid in v2)

1. **UI freezes on every track change.** `_play_from_position` runs on the Tk main thread: `loadfile`, then a polling loop with `time.sleep` (up to 25 s in `_mpv_poll_until_decoder_ready`), then seek + retries. `shutil.move` also runs on the UI thread (slow on external disks).
2. **mpv packaging is broken for friends.** `build_mac_app.sh` copies only the Homebrew `mpv` binary; its dylibs are not bundled, so playback fails on Macs without Homebrew mpv.
3. **Stale build**: `dist/` zip is from 2026-05-11 (pre-mpv, pre-UI rewrite). `BAKKIS MUSIC SORTER.spec` is stale (old `/Users/andreasbakketeig/...` paths, ffmpeg).
4. **Personal paths in git**: `settings.json` / `bakkis_settings.json` contain `/Users/andreasbakketeig/Desktop/...` (user is now `bakkis`) and get bundled into the app.
5. **Undo can overwrite**: `undo_last` moves back without checking the original path is free. Undo history is memory-only (lost on quit).
6. **Undo shortcuts inconsistent**: tile says ⌘Z, binding is plain Z; ⌃Z undoes the whole session with no confirmation.
7. **Dead code**: `add_date_to_created_sorting_folders` setting + `genre_sort_folder_leaf`, `swipe_sort_folder_leaf`, `get_duration_seconds`, `_dj_button`, etc. are unused. Comments still mention afplay/ffmpeg.
8. **No tests.** `App` class is ~6,800 lines; settings dialog alone ~900 lines.
9. Open PR #1 on GitHub (Cursor-generated `AGENTS.md`) is unmerged.

## Architecture

```
bakkis_sorter/
  __init__.py      version (2.1.2), APP_NAME
  platform.py      Cocoa masks, pywebview dialog IDs, and platform-specific window constants
  types.py         typed frozen dataclasses (WindowLayout, TrackstackAuthState, InflyteAuthState, AppNotice)
  logger.py        structured logging with SQLiteLogHandler rolling buffer in bakkis.db
  bridge.py        BaseWebViewBridge: shared pywebview window lifecycle, PyObjC ordering, and JS timeouts
  config.py        paths (bundle dir, user config dir), settings & presets stored in bakkis.db kv_store
  library.py       supported formats, scanning (thread, cancel, progress), skip-dir rules, BAKKIS_SORTED destination paths,
                   unique_destination, empty-source-folder cleanup chain
  metadata.py      mutagen: duration, title, artist, BPM, key, embedded cover bytes; LRU cache; PeakStore in bakkis.db
  session.py       queue (source of truth), sort/skip/undo/undo-all, single worker thread for file ops,
                   session history in bakkis.db, copy_index in bakkis.db, counters, notices
  storage.py       encrypted SQLite storage (bakkis.db) in WAL mode via macOS Keychain 256-bit AES-256-CBC + HMAC-SHA256,
                   caching promo metadata, review state, waveform peaks, copy index, app logs, and settings
  ratelimit.py     thread-safe token-bucket rate limiter with burst capability, exponential backoff, jitter, and priority lane
  inflyte/         subpackage for Inflyte Promo Box integration:
                   - models.py: InflyteTrack, InflytePromo, InflyteAction
                   - comments.py: CommentPool and promo_comments.txt rotation
                   - bridge.py: InflyteBridge (subclasses BaseWebViewBridge), CSRF tokens, and DOM scrapers
                   - session.py: InflyteSession, multi-track queue, prefetching, and auto-feedback submission
                   - __init__.py: top-level re-exports for seamless imports
  trackstack.py    TrackstackBridge: WKWebView bridge for Trackstack, dynamic cookie/localStorage CUID discovery,
                   pending queue ingestion, Thumbs Up / Down routing, and direct high-quality downloads to ~/Music/Inflyte Music
  server.py        ThreadingHTTPServer on 127.0.0.1:<random port> with a per-launch secret token:
                   GET / and /static/* (UI), GET /audio/<track_id> (Range support), GET /cover/<track_id>,
                   POST /api/<method> (JSON)
  app.py           pywebview window, native folder dialog, fullscreen, window layout persistence, shutdown
  web/             index.html, app.css, app.js, panels.js (no build step, no framework needed)
main.py            entry point
tests/             pytest for config, library, session, storage, rate limiting, logger, Inflyte, and Trackstack
```

Why an HTTP API instead of only `js_api`: the same frontend runs in a normal browser against the server for fast UI development and
Playwright screenshots; in the app, pywebview just loads `http://127.0.0.1:<port>/?t=<token>`. Native-only calls (folder dialog,
fullscreen) go through the API and are executed by `app.py` via pywebview.

Security: bind to 127.0.0.1 only, require the token on every `/api`, `/audio`, `/cover` request, map track ids → paths
(never serve arbitrary paths).

## Performance requirements (Andreas: "fast and responsive is important")

- Sorting a track must show the next track **immediately** (optimistic UI). File ops run on a background worker; failures come back as a toast
  and the track is put back as *next* in the queue.
- Next track is **preloaded**: a second `<audio>` element with `preload="auto"` and `currentTime` set to the start point.
- Start position is set directly (`audio.currentTime = start`) — no poll/seek/retry loop.
- Metadata + cover for the next 5–8 tracks prefetched in a thread pool.
- Waveform: decode in the webview (`fetch` → `AudioContext.decodeAudioData`) after playback starts, compute ~800 peaks, cache peaks on disk
  in the user config dir keyed by path+size+mtime. Skip waveform for files > ~200 MB (show plain progress bar).
- Key repeat ignored for sort actions (`event.repeat`). Backend `sort` requires the current head `track_id` to avoid double sorts.
- No per-frame full re-renders; progress via `requestAnimationFrame` reading `audio.currentTime`.

## UX design (agreed direction)

Main screen (see mockup discussed in chat): one focused column.
- **Top bar**: app name · folder name · active preset (dropdown) · Swipe/Grid switch · thin progress bar · `124 / 812` · queue, settings, help icons.
- **Track card**: cover, title, artist, chips for BPM, key, length, source subfolder. Long titles scroll only when they overflow.
- **Waveform** as the scrubber: click anywhere to seek; markers for jump points 0:00/0:30/1:00/1:30/2:00/3:00/4:00/5:00/outro; active start marked.
- **Decision tiles**: Swipe mode = four big tiles (Archive / Skip / Favorite / Keep) with arrow glyph and live per-folder count.
  Grid mode = 3×3 tiles laid out like a numpad, colored per genre, with counts.
- **Footer**: short shortcut hints + toast "Moved to Keep · Undo".
- Queue, settings, guide are **drawers/overlays**, not permanent rails. Guide = `?`/H cheat-sheet overlay, shown on first launch.
- **Onboarding/empty state**: big "Choose music folder" + drag-and-drop a folder (pywebview exposes `pywebviewFullPath` on dropped files);
  one sentence on where files go (`BAKKIS_SORTED/…`) and that nothing is deleted.
- **Session end screen**: summary per folder, time spent, "Reveal in Finder", "Load another folder".
- Visual: dark theme, SF Pro (`-apple-system`), one accent (teal `#00D6B4` from v1), 8 px spacing grid, max 4 type sizes,
  color only on decision tiles and genre colors.

### Keyboard (v2)

| Key | Action |
|---|---|
| → | Keep (new default; setting `swipe_keep_direction` = right/left lets users keep v1 mapping ← Keep / → Archive) |
| ← | Archive |
| ↑ | Favorite or Archive (setting `swipe_archive_hotkey`, as v1) |
| ↓ | Skip |
| 1–8 (swipe) | Jump to 0:00, 0:30, 1:00, 1:30, 2:00, 3:00, 4:00, 5:00 (red flash if beyond track length) |
| 9 (swipe) | Outro (last 60 s) |
| 1–9 (grid) | Sort to grid slot |
| A / D | −30 s / +30 s |
| Space | Play/pause |
| R | Replay from active jump point |
| ⌘Z or Z | Undo last |
| ⇧⌘Z or ⌃Z | Undo all — **with confirmation** |
| S or T / G | Swipe mode / Grid mode |
| U / O | Random order / In order (reorder queue, keep current track) |
| Q | Queue drawer · H or ? Guide · Tab Focus mode (hide chrome) · ⌘F Fullscreen · Esc exit fullscreen/close overlay |

Gestures (swipe mode): drag the track card in a direction (overlay shows target; threshold ~38 px), trackpad two-finger horizontal flick.

## Full parity checklist (from v1)

Folder & scanning
- [x] Choose folder (native dialog) and drag-and-drop folder
- [x] Default folder: set / clear / load; auto-load on startup; message if missing
- [x] Include subfolders (setting); skip hidden files/dirs, `.DS_Store`, `._*`; skip `BAKKIS_SORTED`, legacy KEEP/ARCHIVE/FAVORITES/SKIPPED/GENRES, and preset folder names
- [x] Supported formats: mp3, wav, aiff, aif, flac, m4a, aac, alac, ogg (playback error → notice + auto-skip with undo, as v1)
- [x] Background scan with progress; cancel when a new folder is loaded
- [x] Track order: random / in order (U/O + setting); reorder preserves current track

Sorting
- [x] Output tree `BAKKIS_SORTED/<preset>/[YYYY-MM-DD/]<target>/…` (date folders per preset since 2.0.0)
- [x] Swipe: Keep / Archive / Favorite (labels, colors, folder names from active swipe preset)
- [x] Grid: 9 slots (labels, colors, folders from active grid preset)
- [x] Skip → `…/Skipped/` preserving relative subfolders
- [x] Name collisions → `name (2).ext`
- [x] Clean up empty source folders after sort (setting; ignores `.DS_Store`, `Thumbs.db`, `desktop.ini`, `._*`); undo recreates them
- [x] **New**: Copy mode; in copy mode remember sorted sources (`BAKKIS_SORTED_COPIES/.bakkis_copied.json`) and hide them on rescan (setting)
- [x] Undo last / undo all; undo never overwrites (unique name + notice); undo of a copy deletes only the copy we made
- [x] **New**: persistent journal `~/Library/Application Support/BAKKIS MUSIC SORTER/journal/YYYY-MM-DD.jsonl`
- [x] Soft click sound on sort/skip (setting) — synthesize in WebAudio, no file
- [x] When a track plays to the end: auto-advance as Skip (v1 behavior); **new** setting: stop instead

Playback
- [x] Default start time (0:00, 0:30, 1:00, 1:30, 2:00, 3:00); if duration < start + 30 s start at 0:00
- [x] Jump keys/markers, outro, ±30 s, replay (R), play/pause, volume (persisted)
- [x] Now playing: title — artist (tags, else "Artist - Title" filename, else filename), BPM, key, duration, cover art

Presets & settings
- [x] Mode presets store `mode_presets.json` (same format as v1): swipe presets (3 labels/colors/folders) and grid presets (9)
- [x] New / edit / delete / select preset per mode; startup preset; reset grid to default genres
- [x] Genre palette (Teal, Blue, Purple, Gray, Orange, Pink, Red, Yellow, Dark)
- [x] Settings: default folder, auto-load, default mode on startup, startup preset, default start time, default order,
      include subfolders, click sound, ↑ target, dated sessions, cleanup empty folders, show guide on startup,
      show queue on startup, volume; **new**: move/copy, keep direction, end-of-track behavior
- [x] Read v1 `settings.json` / `bakkis_settings.json` / `mode_presets.json` / `genre_labels.json` (migrate; drop dead keys)

Panels & stats
- [x] Queue drawer: upcoming tracks (virtualized) + last 5 actions; click a track to play it next (new)
- [x] Session stats (per target, total, elapsed) and per-folder counts on tiles
- [x] Guide / shortcut overlay; focus mode (Tab); fullscreen (⌘F / Esc)


Parity pass done 2026-10-23 (all items implemented and covered by tests or checks in the real window). Deliberate
differences from v1: preset/genre folder names no longer hide source folders from the scan (only v1's flat output
folders at the top level are skipped); start times go up to 6:00 and a too-short track starts about a third in
instead of at 0:00; swipe default is → Keep (v1: ← Keep), switchable in Settings. v1's live session line is shown in
the footer. Still to be checked by hand on Andreas' Mac: picking a folder in the native dialog, a real drag and drop
from Finder, a real two-finger flick, and a first launch on a Mac/user account without his settings.

## Settings & data locations

- Always use `~/Library/Application Support/BAKKIS MUSIC SORTER/` (also in dev), overridable with env `BAKKIS_CONFIG_DIR` (tests).
- On first run, migrate from v1 locations (project folder JSON files) if present.
- Remove personal settings files from git; ship defaults in code (and optional `defaults/` folder).

## Packaging (macOS)

- PyInstaller `--windowed`, bundle id `com.bakkis.music-sorter`, include `bakkis_sorter/web/` and `bakkislogo.png`; pywebview uses the system WebKit, so no extra binaries.
- Proper `.icns` icon from the logo.
- New `build_mac_app.sh`; delete the stale `.spec` (or regenerate it).
- Distribute as zip; document right-click → Open for unsigned apps. Optional later: Developer ID signing + notarization.
- Rewrite `PACKAGING.md` and add a `README.md` (English only: user section, install incl. Gatekeeper steps, contact, license/brand note, dev section).

## Repo hygiene

- `.gitignore`: add `settings.json`, `bakkis_settings.json` if they stay user-specific; keep `dist/`, `build/` ignored.
- Remove `_bakkis_sort_click.wav` from git (sound is synthesized in v2).
- Decide on PR #1 (`AGENTS.md`) — merge or close; this file + `CLAUDE.md` supersede it.

## Features added after the review

1. **Export playlists for Rekordbox / Serato**: M3U8 per destination folder (and Rekordbox XML) after or during a session.
2. **History across sessions**: a view over the journal with "put back" for past sessions; never overwrites.
3. **Filter / order the queue by BPM or key** (BPM range, Camelot order).
4. **Report a problem**: prefilled e-mail with version, macOS and a recent log excerpt.
5. **Update check**: on startup, compare with the latest GitHub Release and show a notice (no auto-update; can be turned off; documented in README since it uses the network).
6. **Duplicate warning**: flag tracks that already exist in BAKKIS_SORTED (title + artist + duration).
7. **Search the queue** by name in the queue drawer.
8. **Unified Promo Reviewer (Inflyte + Trackstack)**:
   - Single unified review queue combining all unreviewed Inflyte and Trackstack promos.
   - Per-platform status chips (`INFLYTE`, `TRACKSTACK`) and topbar/main landing login buttons with live `🟢`/`⚪` indicators.
   - Dynamic track stepping: `Track 1` starts at `2:00`; pressing `↓` (Skip) steps through `Track 2..N` at `2:00` before skipping the promo.
   - Decision mapping:
     - **Inflyte**: `↑` (5/5 + comment + Dropbox sync), `→` (4/5 + comment + Dropbox sync), `←` (dismiss promo).
     - **Trackstack**: `↑` / `→` (Thumbs Up to `Downloaded` inbox + download full-quality audio files directly into `~/Music/Inflyte Music`), `←` (Thumbs Down / decline).
9. **Encrypted SQLite Database (`bakkis.db`)**:
   - Stored in `~/Library/Application Support/BAKKIS MUSIC SORTER/bakkis.db` (WAL mode).
   - Encrypted with AES-256-CBC + HMAC-SHA256 (`CommonCrypto`) via master key managed in macOS Keychain (`service="com.bakkis.music-sorter"`, `account="db-master-key"`).
   - Manages promo caching, review history, key-value state, and automatic media cleanup on review.
10. **Token-Bucket Rate Limiter with Backoff**:
    - Burst-first rate limiter (`burst=10`) with priority bypass lane for active playback/user actions.
    - Exponential backoff with jitter on `HTTP 429` / `5xx` / `Retry-After`.

## Milestones

1. Branch `v2-pywebview`; scaffold package; `config.py` + `library.py` + tests.
2. `session.py` (worker, journal, undo, copy mode) + tests incl. collisions, cross-dir cleanup, failed moves.
3. `metadata.py` + `server.py` (Range requests, token) + tests.
4. Frontend: main screen, playback, preload, waveform, swipe + grid, keyboard, toasts. Measure: sort → next track audible < 150 ms.
5. Drawers/overlays: queue, settings, preset/genre editors, guide, onboarding, session end.
6. `app.py` (pywebview), folder dialog, drag-and-drop, fullscreen, reveal in Finder.
7. Features 1–7 above (approved after the review pass).
7b. Packaging (universal, unsigned + signed/notarized paths) + README/PACKAGING; test on a clean user account without Homebrew.
8. Parity pass against the checklist; then merge to `main` and tag `v2.0.0`.

## Testing

- `pytest` for backend modules (use temp dirs; never touch real music).
- Run the server alone (`python -m bakkis_sorter.server --dev <folder>`) and test the UI in a browser / Playwright.
- Manual test on macOS with a test folder of mixed formats (mp3, wav, aiff, flac, m4a, ogg), long titles, missing tags, nested subfolders, an external disk.
