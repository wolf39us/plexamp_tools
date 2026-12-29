#!/usr/bin/env python3
"""
Canonical Album Release Date & MBID Fixer
Unified tool for fixing later remaster dates, split albums, and non-canonical metadata.
Ensures Plexamp and Plex ALWAYS display original release dates and unifies split releases.
"""

import os
import sys
import argparse
from pathlib import Path

# Add project root to path
BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

from core.config import load_config, get_abs_path
from core.release_dates import (
    init_db,
    scan_album,
    resolve_canonical_album,
    apply_canonical_metadata,
    restore_album_backups,
    list_album_backups,
)
from core.plex import refresh_artist, refresh_full_library


def print_banner():
    print("""
===========================================================
  🎵 Canonical Album Release Date & MBID Fixer for Plexamp
  Resolves Remaster Date Jumps & Unifies Split Releases
===========================================================
""")


def scan_library(music_dir, target_artist=None, target_album=None):
    """Walk library and return album directories containing audio files."""
    music_path = Path(music_dir)
    if not music_path.is_dir():
        print(f"❌ Error: Music directory does not exist: {music_dir}")
        return []

    print(f"🔍 Scanning library at {music_path}...")
    album_dirs = []

    for root, dirs, files in os.walk(music_path):
        # Check if current directory has audio files
        has_audio = any(f.lower().endswith((".flac", ".mp3", ".m4a")) for f in files)
        if has_audio:
            p = Path(root)
            rel = p.relative_to(music_path)
            parts = rel.parts

            # Filter if target_artist or target_album specified
            if target_artist and (len(parts) == 0 or target_artist.lower() not in parts[0].lower()):
                continue
            if target_album and (len(parts) < 2 or target_album.lower() not in parts[-1].lower()):
                continue

            album_dirs.append(p)

    return sorted(album_dirs)


def main():
    parser = argparse.ArgumentParser(
        description="Fix album dates to original release dates and unify split MusicBrainz release IDs in Plex/Plexamp."
    )
    parser.add_argument("--scan", action="store_true", help="Scan library and display issues without querying APIs.")
    parser.add_argument("--dry-run", action="store_true", help="Query canonical releases and preview changes without modifying files.")
    parser.add_argument("--apply", action="store_true", help="Apply canonical dates and unified MBIDs with automatic backups.")
    parser.add_argument("--provider", choices=["smart", "deezer", "musicbrainz"], default="smart", help="Metadata provider (default: smart [Deezer date + MusicBrainz MBID]).")
    parser.add_argument("--artist", type=str, default=None, help="Filter to specific artist name.")
    parser.add_argument("--album", type=str, default=None, help="Filter to specific album name.")
    parser.add_argument("--list-backups", action="store_true", help="List all album backups.")
    parser.add_argument("--restore", type=str, default=None, metavar="ALBUM_DIR", help="Restore album tags from backup.")
    parser.add_argument("--sync-plex", action="store_true", help="Trigger Plex refresh for modified artists.")

    args = parser.parse_args()
    print_banner()

    cfg = load_config()
    music_dir = cfg["music_dir"]
    rel_cfg = cfg.get("release_dates", {})
    db_path = get_abs_path(rel_cfg.get("db_path", "release_dates/release_dates.sqlite3"))
    backup_dir = get_abs_path(rel_cfg.get("backup_dir", "release_dates/backups"))

    conn = init_db(db_path)

    # Handle Backup Listing
    if args.list_backups:
        backups = list_album_backups(conn)
        print(f"📦 Total album backups: {len(backups)}")
        for b in backups:
            print(f"  • {b['artist_name']} / {b['album_name']} ({b['file_count']} files) - Status: {b['status']}")
        return

    # Handle Restore
    if args.restore:
        target = Path(args.restore).resolve()
        print(f"🔄 Restoring tags for album: {target}...")
        res = restore_album_backups(str(target), conn)
        if res.get("ok"):
            print(f"✅ Successfully restored {res['restored']} file(s)!")
            if args.sync_plex:
                artist_name = target.parent.name
                plex_cfg = cfg.get("plex", {})
                refresh_artist(plex_cfg["url"], plex_cfg["token"], plex_cfg["section_id"], plex_cfg["plex_root"], artist_name)
                print(f"🔄 Notified Plex to refresh artist: {artist_name}")
        else:
            print(f"❌ Restore failed: {res.get('error', 'unknown error')}")
        return

    # Scan directories
    album_dirs = scan_library(music_dir, target_artist=args.artist, target_album=args.album)
    print(f"📂 Found {len(album_dirs)} album directory(ies).\n")

    problematic_albums = []
    for ad in album_dirs:
        info = scan_album(ad)
        if info and info["is_problematic"]:
            problematic_albums.append(info)

    print(f"⚠️  Found {len(problematic_albums)} album(s) with date mismatches or split MBIDs.")

    if args.scan and not (args.dry_run or args.apply):
        for info in problematic_albums:
            issues = []
            if info["has_date_mismatch"]:
                issues.append(f"Date Mismatch (DATE={info['current_date']} vs ORIG={info['current_orig_date']})")
            if info["has_split_mbids"]:
                issues.append(f"Split Album ({len(info['album_mbids'])} distinct MBIDs across {info['track_count']} tracks)")
            print(f"  • {info['artist']} - {info['album']}:")
            for iss in issues:
                print(f"      ↳ {iss}")
        return

    # If neither --dry-run nor --apply was passed, default to dry-run preview
    is_apply = args.apply
    mode_label = "APPLYING FIXES WITH AUTOMATIC BACKUP" if is_apply else "DRY-RUN PREVIEW (No files modified)"
    print(f"\n🚀 Running {mode_label} using provider: {args.provider.upper()}...\n")

    modified_artists = set()
    fixed_count = 0

    for i, info in enumerate(problematic_albums, 1):
        print(f"[{i}/{len(problematic_albums)}] {info['artist']} - {info['album']}")
        print(f"    Current Date: {info['current_date']} | Original Date: {info['current_orig_date']}")
        if info["has_split_mbids"]:
            print(f"    ⚠️ Split MBIDs: {len(info['album_mbids'])} distinct release IDs!")

        # Query canonical release
        canonical = resolve_canonical_album(info, preferred_provider=args.provider, db_conn=conn)
        if not canonical:
            print("    ❌ Could not resolve canonical release from provider.\n")
            continue

        canon_date = canonical.get("canonical_date")
        canon_mbid = canonical.get("release_id")
        canon_country = canonical.get("country", "US")
        disambig = canonical.get("disambiguation", "")

        print(f"    👉 Canonical Match ({canonical['provider']}):")
        print(f"       Date: {canon_date} ({canonical.get('canonical_year')})")
        print(f"       Country: {canon_country} | MBID: {canon_mbid or 'N/A'}")
        if disambig:
            print(f"       Disambiguation: {disambig}")

        if is_apply:
            res = apply_canonical_metadata(info["album_dir"], canonical, music_dir, backup_dir, db_conn=conn)
            if res.get("ok"):
                print(f"    ✅ Successfully updated {res['applied_files']} tracks (backup created)!")
                fixed_count += 1
                modified_artists.add(info["artist"])
            else:
                print(f"    ❌ Failed: {res.get('errors')}")
        else:
            print("    ℹ️ [Dry Run] Would update DATE, ORIGINALDATE, YEAR, ORIGINALYEAR, and unify MBID.")

        print()

    if is_apply:
        print(f"\n✨ Done! Updated {fixed_count} album(s) with verified pre-modification backups.")
        if args.sync_plex and modified_artists:
            plex_cfg = cfg.get("plex", {})
            print(f"🔄 Triggering Plex refresh for {len(modified_artists)} modified artist(s)...")
            for art in modified_artists:
                refresh_artist(plex_cfg["url"], plex_cfg["token"], plex_cfg["section_id"], plex_cfg["plex_root"], art)
            print("✅ Plex sync initiated.")
    else:
        print(f"\n✨ Dry-run preview complete for {len(problematic_albums)} album(s).")
        print("To apply these changes with automatic backups, re-run with: --apply")


if __name__ == "__main__":
    main()
