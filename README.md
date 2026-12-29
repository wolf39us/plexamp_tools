# 🎵 Plexamp Music Toolkit

A local web application for organizing a music library and managing Plex metadata. It runs on Linux or in Docker and stores its configuration, databases, and backups in the application data directory.

---

## Docker

The Compose setup builds the image locally. Install Docker Engine and the Docker Compose plugin for your distribution, then from the project directory run:

```bash
LIBRARY_DIR=/path/to/library-parent docker compose up --build -d
```

Open [http://127.0.0.1:8484](http://127.0.0.1:8484). `LIBRARY_DIR` should be the host directory containing a `music` subdirectory with the artist folders. The Compose file mounts it at `/library`, so the container music path is `/library/music`. Set **Music Directory** and **Host Root** to `/library/music` in Settings. Set **Plex Root** to the corresponding path visible to Plex Media Server.

In Settings, enter the Plex server URL, token, and music section ID. When Plex runs on another machine, use a hostname or LAN address reachable from the container. `localhost` inside the container points back to the container itself.

The named `toolbox-data` volume holds configuration, databases, and backups across restarts. The library mount is writable because some tools edit tags, rename folders, or delete selected files. Keep a separate backup of your music. Mounting the library parent also lets Plex Album Refresh rename folders into a sibling archive on the same filesystem. Stop the service with `docker compose down`. `docker compose down -v` also deletes the stored application data volume.

The Compose port mapping binds the web app to the Docker host’s loopback interface. For access from another machine or an Unraid host, change `127.0.0.1:8484:8484` to `8484:8484` in `compose.yaml`, then restart with `docker compose up --build -d`. Restrict access with your host firewall if the machine is reachable from untrusted networks.

The web app has no built-in sign-in. Keep it on a trusted local network and do not forward port 8484 directly to the internet.

For a direct Docker run, build the image and create persistent storage:

```bash
docker build -t plexamp-toolbox .
docker volume create plexamp-toolbox-data
docker run -d --name plexamp-toolbox --restart unless-stopped \
  -p 8484:8484 \
  -e PLEXAMP_DATA_DIR=/data \
  -e PLEXAMP_MUSIC_DIR=/library/music \
  -e PLEXAMP_HOST=0.0.0.0 \
  -v plexamp-toolbox-data:/data \
  -v /path/to/library-parent:/library:rw \
  plexamp-toolbox
```

Replace `/path/to/library-parent` with the host directory that contains `music`. The app will be available at `http://<docker-host>:8484`.

The image includes FFmpeg, FLAC tools, and Chromaprint. Audio identification additionally needs SongRec, which is not included in the image. The rest of the application can run without it.

## 🚀 Quick Start

### Option 1: One-Click Launch (Browser GUI)
Run the launcher script:
```bash
./launch.sh
```
This automatically starts the local server and opens your default web browser (Firefox / Chromium) to `http://127.0.0.1:8484`.

The launcher also accepts service commands:
```bash
./launch.sh daemon  # start detached so the terminal can close
./launch.sh status
./launch.sh stop
./launch.sh restart
```
The daemon command writes server output to `.plexamp-manager.log`. Use `./launch.sh stop` to stop it.
The web app also has a **Restart Service** button in the top bar; in-progress jobs stop when it is used.

### Option 2: Start from Python

Create a virtual environment and install the project dependencies once:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
./launch.sh
```

The launcher uses `.venv` automatically when it exists. Visit `http://127.0.0.1:8484` in your browser. To run without the launcher, activate `.venv` first and use `python app.py`.

### Option 3: Add to CachyOS / KDE Application Menu
To launch Plexamp Music Toolkit like a native desktop app, update the paths in `plexamp-manager.desktop` to your checkout location before copying it to the application menu:
```bash
cp ./plexamp-manager.desktop ~/.local/share/applications/
update-desktop-database ~/.local/share/applications/ 2>/dev/null || true
```

---

## 🛠️ Included Tools & Features

The current web tools are Duplicate Studio, Global Full Scan, Genre Collapser, Album Genres, Release Dates, Playlist Organizer, Playlist Rating Cleanup, Playlist Moods, Audio Identification, Orphans & Clean, Plex Sync, and Plex Album Refresh. Sidebar and dashboard visibility can be customized in Settings.

### 👥 Duplicate Studio
- **Side-by-side comparison cards**: Compare candidate duplicate tracks across albums, formats, and bitrates.
- **Audio Stream Details**: Displays format (`FLAC`, `MP3`, etc.), sample rate (e.g. `96kHz`), bit depth (`24-bit`, `16-bit`), bitrate (`kbps`), and file size.
- **Built-in Audio Preview Player**: Listen to both tracks right in the browser to compare audio master and quality before making any decision.
- **Decision Persistence**:
  - **Delete File**: Safely removes redundant copies and updates the cache (automatically prevents deleting the last remaining copy).
  - **Keep Both**: Remembers your decision in `duplicates_checker/duplicate_decisions.sqlite3` so you aren't asked again.
- **Instant Filters**: Filter by *Pending Review*, *Format Differences* (e.g. FLAC vs MP3 duplicates), or *Remembered*.
- **Incremental Scan**: Reuses cached metadata when file size and modified time match.
- **Global Full Scan**: Refreshes Duplicate Studio, Album Genres, Genre Collapser, and Release Dates data in one coordinated task. Saved KEEP decisions remain stored and are rechecked against refreshed group fingerprints.
- **Background Scan**: Shows real-time progress.

### Global Full Scan

Use **Global Full Scan** from the top bar or dashboard to refresh Duplicate Studio metadata, album genre tags, the Plex genre catalog and track list, and the local Release Dates audit. Playlist tools, audio identification, and file cleanup read current Plex or filesystem data when opened.

### Genre Collapser

Open **Genre Collapser** and load genres from Plex. The background scan combines genre filters and the Genre tags returned for every artist, album, and track in every music library. All detected spellings appear in the searchable catalog. Unavailable queries are reported. A cancelled or failed scan keeps the previous catalog.

The bundled starter mappings use a primary genre followed by subgenres. For example, East Coast Hip Hop maps to Hip Hop, then Rap. **Load starter mappings** adds missing rules and preserves existing edits. The starter data contains 509 unique source names and a suggested genre tree derived from the supplied YAML.

Select source names and enter the primary genre and optional subgenres. **Maximum genres per track** defaults to 3 and supports 1–10. Matching ignores capitalization. The editor ranks primary genres by the number of distinct file tags that map to them, includes the strongest primary and its best-supported subgenre when space permits, then fills remaining slots by support. Excluded candidates are shown in the preview. Unmapped names compete for space as standalone genres.

Search or edit saved mappings and preview the collapsed catalog. JSON export contains the ordered genre arrays. Catalogs, rules, and the limit are stored in `genre_collapser/catalog.sqlite3` in the application data directory. Refreshing the catalog preserves rules. This feature creates and previews mappings only. It does not rewrite Plex metadata or audio tags.

#### Track review, approval, and restoration

The **Track genre editor** loads Plex track paths and reads the corresponding local file tags. Configure Music directory, Host Root, and Plex Root in Settings so the Plex paths map to local files. FLAC, MP3, and M4A files are supported with Mutagen.

Select tracks, review or edit their proposed genres, and choose **Approve selected**. Approval is saved locally without changing audio. Filter by **Approved**, select the approved tracks, and choose **Apply selected approvals** to write their tags. Each batch saves original genre values in the application data directory under `genre_collapser/backups`. Restoration changes genre tags only. **Approve & apply all** processes all eligible tracks using the current mapping and track limit, with a grouped restore batch.

When a mapping changes, **Mapping changed** lists previously approved or updated tracks whose proposals changed. Proposals are recalculated from the original file genres recorded by the editor. Review and approve again before applying. Files edited outside the toolbox are flagged when their genres differ; use **Use current tags as source** to start from those tags.

Choose a backup batch and **Restore batch** to restore the previous files and review state. Tracks whose genres changed after the batch are skipped for manual inspection. Plex metadata is not edited by this workflow. Refresh the relevant Plex metadata after applying if needed, depending on the library’s genre source settings.

### 🎚️ Album Genres
- Browse and search album folders, and see whether their current genre tags match across tracks.
- Sample any supported track from the selected album with the built-in browser player while checking its RateYourMusic page.
- Set primary genre, subgenre, and style; empty fields are skipped and remaining values are written in that exact order.
- Applies tags to FLAC, MP3, and M4A files in the selected folder, with timestamped backups under `album_genres/backups/`.
- Successfully updated albums move into a persistent **Done** list and can be reopened for later adjustments.
- The last album list is cached in SQLite and loaded on later visits; **Incremental scan** checks file signatures and rereads tags only for new or changed albums.
- Primary genres, subgenres, and styles are freeform fields with alphabetical saved-value dropdowns below; typed values are saved when you leave the field, and the saved lists can be renamed or pruned.
- Optionally apply the chosen ordered genres to every supported audio file under the selected artist folder, with per-file backups and confirmation of the affected album and track count.

### 📅 Canonical Release Dates & MBID Unifier
- **Remaster Date Normalization**: SoulSync / DroppedNeedle often grab later re-releases or remasters (e.g., a 1973 album tagged as 2011). Because Plexamp filters by album release date, this causes tracks to appear in the wrong decades. This tool enforces canonical original release dates across `DATE`, `YEAR`, `ORIGINALDATE`, and `ORIGINALYEAR`.
- **Release ID Unification**: Eliminates split albums in Plex caused by tracks having differing MusicBrainz Release IDs (`MUSICBRAINZ_ALBUMID`). Unifies the album under a canonical official release ID and release group ID (`MUSICBRAINZ_RELEASEGROUPID`).
- **Smart Multi-Provider Engine**:
  - **Smart Hybrid (Recommended)**: Uses Deezer's high-speed API for original release dates combined with MusicBrainz for canonical MBIDs.
  - **Deezer**: High availability, no strict rate-limiting, and reliable original release dates.
  - **MusicBrainz**: Worldwide earliest release groups and official country-prioritized release IDs.
  - **AcoustID & Chromaprint**: Uses `fpcalc` acoustic fingerprinting to identify albums even when tag or folder names are non-standard.
- **Automatic Backups & Restore**: Pre-modification tags are preserved in `release_dates/backups/` and registered in SQLite with one-click restore.

### 🎧 Audio Identification

Lists library audio paths, then fingerprints only the selected file against Shazam using SongRec. Review proposed artist, title, album, date, and ISRC tags before applying. Genre is unchecked by default, and **Remove all other tags** is enabled by default. A backup is created first and can be restored with **Undo**. Install SongRec on Arch/CachyOS with `sudo pacman -S songrec`.

### 🧹 Orphans & Clean

The workflow is staged. First scan for orphaned `.lrc` lyrics, text files, and artwork (`.jpg`, `.png`). Review and delete selected sidecars. Once all detected orphan sidecars are removed, the app scans for empty folders and enables **Prune Empty Folders**. If no orphan sidecars are found, the empty-folder scan starts after the first scan completes. Artist artwork such as `artist.jpg` is protected when audio exists anywhere in that artist folder tree.

### 🔄 Plex Sync

- **Incremental Artist Scan**: Finds recently modified music and asks Plex to refresh only those artist folders.
- **Full Library Refresh**: Triggers a full music section refresh on the configured Plex server.
- **Connection Check**: Test the saved Plex URL and token and confirm the music section ID.

### 📀 Plex Album Refresh

Use **Plex Album Refresh** to find local folders matching duplicate artist/album combinations in the configured Plex music section.

1. In **Settings**, verify the Plex URL, token, music section ID, and **Host Root**. Set Host Root to the directory containing the artist folders on the machine running the toolbox. Set **Duplicate album archive path** to a separate directory, or leave it blank for a sibling such as `music.archive`.
2. Open **Plex Album Refresh** and scan. Review the matching folders, select individual folders or **Select all**, then choose **Process selected**.
3. Each folder is temporarily renamed into the archive, the entire Plex section is scanned, and the folder is restored. The job checks for zero matching Plex entries before restoring and one entry afterward. If removal cannot be verified within 30 seconds, it restores and skips the folder. The post-restore check waits up to 120 seconds. Other matching copies can prevent the zero-count check from succeeding.

The toolbox uses the existing Plex token setting. The source and archive must support direct directory renames between them. Existing archive destinations are skipped. Plex may remove metadata when scanning items out, particularly with automatic trash emptying enabled. Review that Plex setting and back up important metadata before running.

An interrupted move leaves a recovery record at `plex_duplicate_refresh/pending.json`. Open the feature and use **Recover pending folder** after the job has stopped. Recovery uses the recorded paths and refuses conflicting folder locations. If the configured paths have changed or both locations contain folders, inspect them manually before moving anything.

### 🎵 Playlist Organizer

Load regular playlists using the Plex URL and token saved in Settings. Preview and apply playlist sorting, upgrade low bitrate audio tracks to the best higher bitrate match Plex can find, download M3U files using paths reported by Plex, or find low bitrate tracks across the music library. Sorting and upgrades require a preview and confirmation. M3U paths are the media paths visible to Plex, so another player must be able to resolve those paths.

### ⭐ Playlist Rating Cleanup

Select regular audio playlists and set a 0–5 star threshold. Plex's stored 0–10 rating is converted to stars for the control and preview. Preview tracks at or below that rating before confirming removal. Unrated tracks stay in playlists. This removes playlist entries only and uses the Plex URL and token already saved in Settings. Threshold and playlist selections persist in the app configuration.

### 🎼 Playlist Moods

Load regular audio playlists, preview their unique local tracks, and set or replace track moods in Plex. You can keep existing moods and add new ones or replace them. The app verifies writes and backs up previous values under `playlist_moods/backups/`.

### ⚙️ Sidebar & Dashboard Layout

In **Settings**, toggle which tools appear in the sidebar and dashboard. Dashboard and Settings remain available. All tools start enabled in both places, and **Save Layout** stores your choices.







---

## ⚙️ Configuration (`config.json`)

All settings are managed via the **Settings** tab in the GUI or directly in `config.json`:

```json
{
  "music_dir": "/mnt/data/media/music",
  "plex": {
    "url": "http://plex.example.com:32400",
    "token": "YOUR_PLEX_TOKEN",
    "section_id": 5,
    "host_root": "/mnt/data/media/music/",
    "plex_root": "/data/media/music/",
    "recent_minutes": 30
  },
  "duplicates": {
    "artist_threshold": 0.78,
    "title_threshold": 0.90,
    "duration_tolerance": 10.0,
    "flac_size_tolerance_mb": 5.0
  }
}
```

---

## 💻 Standalone CLI Usage (Optional)

The remaining standalone scripts can still be run from a terminal:
- `./find_orphaned_sidecars.sh`
- `./duplicates_checker/duplicate_tracks.sh`
- `./plex_library_scanner.sh`
