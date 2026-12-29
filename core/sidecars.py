import os
from pathlib import Path

AUDIO_EXTS = {".flac", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
SIDECAR_EXTS = {".txt", ".lrc", ".jpg", ".jpeg", ".png"}


def has_audio_in_tree(folder_path):
    for root, _, files in os.walk(folder_path):
        for f in files:
            if Path(f).suffix.lower() in AUDIO_EXTS:
                return True
    return False


def has_audio_in_dir(folder_path):
    try:
        for entry in os.scandir(folder_path):
            if entry.is_file() and Path(entry.name).suffix.lower() in AUDIO_EXTS:
                return True
    except OSError:
        pass
    return False


def scan_orphaned_sidecars(music_dir, progress_cb=None, entries=None):
    """
    Scan for orphaned sidecars (.txt, .lrc, .jpg, .png).
    """
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return {"orphans": [], "empty_dirs": [], "error": f"Directory not found: {music_dir}"}

    orphans = []

    # Materialize the directory listing once so the scan can report useful
    # progress instead of leaving the task modal at a fixed percentage.
    walk_entries = entries if entries is not None else list(os.walk(music_path))
    audio = {Path(folder): {Path(n).stem.casefold() for n in names if Path(n).suffix.lower() in AUDIO_EXTS}
             for folder, _, names in walk_entries}
    tree = {parent for folder, names in audio.items() if names for parent in (folder, *folder.parents)}
    total_dirs = len(walk_entries)
    if progress_cb:
        progress_cb({"phase": "sidecars", "scanned": 0, "total": total_dirs})

    for index, (root, dirs, files) in enumerate(walk_entries, start=1):
        folder = Path(root)
        for filename in files:
            file_path = folder / filename
            ext = file_path.suffix.lower()
            if ext not in SIDECAR_EXTS:
                continue

            base = file_path.stem
            name_lower = filename.lower()

            is_orphan = False
            reason = ""

            # Check artist artwork
            if name_lower in ("artist.jpg", "artist.png", "artist.jpeg"):
                if folder not in tree:
                    is_orphan = True
                    reason = "No audio tracks found anywhere in artist folder tree"
            elif ext in IMAGE_EXTS:
                # Images need audio in the same folder
                if not audio[folder]:
                    is_orphan = True
                    reason = "No audio tracks found in this folder"
            else:
                # LRC or TXT files need a matching audio file (base.flac, base.mp3, etc.)
                has_matching_audio = base.casefold() in audio[folder]
                if not has_matching_audio:
                    is_orphan = True
                    reason = f"No matching audio track named '{base}' found in folder"

            if is_orphan:
                try:
                    stat = file_path.stat()
                    size = stat.st_size
                except OSError:
                    size = 0

                file_type = "image" if ext in IMAGE_EXTS else ("lyrics" if ext == ".lrc" else "text")

                orphans.append({
                    "path": str(file_path),
                    "name": filename,
                    "folder": str(folder),
                    "relative_path": str(file_path.relative_to(music_path)),
                    "size": size,
                    "type": file_type,
                    "reason": reason,
                })

        if progress_cb and (index % 25 == 0 or index == total_dirs):
            progress_cb({"phase": "sidecars", "scanned": index, "total": total_dirs})

    return {
        "orphans": orphans,
        "empty_dirs": [],
    }


def scan_empty_directories(music_dir, progress_cb=None):
    """Find directories that will be empty after their empty child folders are removed."""
    music_path = Path(music_dir)
    if not music_path.is_dir():
        return {"empty_dirs": [], "error": f"Directory not found: {music_dir}"}

    walk_entries = list(os.walk(music_path, topdown=False))
    empty_dirs = []
    empty_set = set()
    candidates = [entry for entry in walk_entries if Path(entry[0]) != music_path]
    total = len(candidates)
    if progress_cb:
        progress_cb({"phase": "empty_dirs", "scanned": 0, "total": total})

    for index, (root, dirs, files) in enumerate(candidates, start=1):
        folder = Path(root)
        child_dirs = [folder / name for name in dirs]
        if not files and all(child in empty_set for child in child_dirs):
            empty_dirs.append(str(folder))
            empty_set.add(folder)
        if progress_cb and (index % 25 == 0 or index == total):
            progress_cb({"phase": "empty_dirs", "scanned": index, "total": total})

    return {"empty_dirs": empty_dirs}


def delete_files(file_paths, cfg):
    """Safely delete specified files."""
    deleted = []
    errors = []
    for fp in file_paths:
        p = Path(fp)
        try:
            if p.is_file():
                from core.library import remove
                remove(cfg, p)
                deleted.append(fp)
        except Exception as e:
            errors.append({"path": fp, "error": str(e)})
    return {"deleted": deleted, "errors": errors}


def delete_empty_directories(dir_paths):
    """Safely delete empty directories."""
    deleted = []
    errors = []
    # Sort by length descending to delete subdirectories first
    for dp in sorted(dir_paths, key=lambda x: len(x), reverse=True):
        p = Path(dp)
        try:
            if p.is_dir() and not any(p.iterdir()):
                p.rmdir()
                deleted.append(dp)
        except Exception as e:
            errors.append({"path": dp, "error": str(e)})
    return {"deleted": deleted, "errors": errors}
