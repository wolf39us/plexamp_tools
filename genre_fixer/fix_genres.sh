
#!/usr/bin/env bash
set -Eeuo pipefail

# ============================================================
# FLAC GENRE FIXER
# ============================================================
#
# Default: DRY RUN
#
# Usage:
#   ./fix_genres.sh
#   ./fix_genres.sh --debug
#   ./fix_genres.sh --apply
#   ./fix_genres.sh --apply --debug
#   ./fix_genres.sh --rescan
#   ./fix_genres.sh --rescan --apply --debug
#   ./fix_genres.sh /path/to/music --apply
#
# Options:
#   --apply          Actually modify FLAC files
#   --rescan         Ignore and clear the existing cache
#   --debug          Show detailed diagnostic output
#   --help           Show usage information
#
# Features:
#   - Incremental SQLite cache
#   - Recursive FLAC scanning
#   - Splits comma and backslash-separated genres
#   - Preserves forward slashes in genre names
#   - Modifies GENRE tags ONLY
#   - Preserves lyrics and all other metadata
#   - Backups stored outside the music directory
#   - Preserves directory structure in backups
#   - Automatic restoration after failed repairs
#   - SQLite batch commits
# ============================================================

# ---------------- CONFIGURATION ----------------

MUSIC_DIR="/mnt/data/media/music"

APPLY=false
RESCAN=false
DEBUG=0
DIR_SET=false

BATCH_SIZE=100
SLOW_WARNING=10
HEARTBEAT=5

# ---------------- SCRIPT LOCATION ----------------

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

CACHE_DB="$SCRIPT_DIR/.fix-flac-genres.sqlite3"
LOCK_FILE="$SCRIPT_DIR/.fix-flac-genres.lock"
BACKUP_DIR="$SCRIPT_DIR/backups"

# ---------------- LOGGING ----------------

log() {
    printf '[%s] %s\n' "$(date '+%H:%M:%S')" "$*"
}

log_info() {
    log "INFO: $*"
}

log_error() {
    log "ERROR: $*" >&2
}

log_debug() {
    if (( DEBUG == 1 )); then
        log "DEBUG: $*"
    fi
}

# ---------------- ARGUMENTS ----------------

for arg in "$@"; do
    case "$arg" in
        --apply)
            APPLY=true
            ;;
        --rescan|--force-rescan)
            RESCAN=true
            ;;
        --debug)
            DEBUG=1
            ;;
        --help|-h)
            cat <<EOF
Usage: $0 [music_directory] [options]

Options:
  --apply       Apply changes to FLAC files
  --rescan      Force a full scan and clear the cache
  --debug       Enable detailed diagnostic output
  --help        Show this help

Examples:
  $0
  $0 --debug
  $0 --apply
  $0 --apply --debug
  $0 --rescan --apply --debug
  $0 /mnt/data/media/music --apply
EOF
            exit 0
            ;;
        -*)
            echo "Unknown option: $arg" >&2
            exit 1
            ;;
        *)
            if [[ "$DIR_SET" == true ]]; then
                echo "ERROR: Only one music directory allowed." >&2
                exit 1
            fi

            MUSIC_DIR="$arg"
            DIR_SET=true
            ;;
    esac
done

# ---------------- DEPENDENCIES ----------------

for cmd in metaflac sqlite3 stat awk find flock cmp realpath \
           grep sed diff cp mkdir mktemp date sleep; do

    command -v "$cmd" >/dev/null 2>&1 || {
        echo "ERROR: Missing dependency: $cmd" >&2
        exit 1
    }
done

[[ -d "$MUSIC_DIR" ]] || {
    echo "ERROR: Directory not found: $MUSIC_DIR" >&2
    exit 1
}

[[ -w "$SCRIPT_DIR" ]] || {
    echo "ERROR: Script directory not writable: $SCRIPT_DIR" >&2
    exit 1
}

# Normalize directory path for consistent backup paths.
MUSIC_DIR="$(realpath "$MUSIC_DIR")"

# ---------------- SINGLE INSTANCE ----------------

exec 9>"$LOCK_FILE"

if ! flock -n 9; then
    log_error "Another instance is already running."
    exit 1
fi

# ---------------- WORKSPACE ----------------

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

TAGS="$WORKDIR/tags"
GENRE_LIST="$WORKDIR/genres"
VERIFY="$WORKDIR/verify"
SQL_BATCH="$WORKDIR/batch.sql"

# ---------------- COUNTERS ----------------

total=0
scanned=0
skipped=0
clean=0
found=0
fixed=0
failed=0
queued=0
pending=0

START_TIME=$SECONDS

# ---------------- HELPERS ----------------

elapsed_time() {
    local t=$((SECONDS - START_TIME))

    printf '%02d:%02d:%02d' \
        "$((t / 3600))" \
        "$(((t % 3600) / 60))" \
        "$((t % 60))"
}

sql_quote() {
    local value="$1"

    value="${value//\'/\'\'}"

    printf "'%s'" "$value"
}

# Run a command while periodically checking whether it is still running.
# Debug output is used for operation details.
run_with_heartbeat() {
    local description="$1"
    shift

    local started=$SECONDS
    local last_report=$SECONDS
    local pid
    local rc

    log_debug "Starting: $description"

    "$@" &
    pid=$!

    while kill -0 "$pid" 2>/dev/null; do
        sleep 0.2

        local now=$SECONDS
        local duration=$((now - started))
        local since_report=$((now - last_report))

        if (( duration >= SLOW_WARNING &&
              since_report >= HEARTBEAT )); then

            log_debug "STILL WORKING: $description (${duration}s)"
            last_report=$now
        fi
    done

    if wait "$pid"; then
        rc=0
    else
        rc=$?
    fi

    local duration=$((SECONDS - started))

    log_debug "Completed: $description (${duration}s, exit=$rc)"

    return "$rc"
}

# ---------------- DATABASE ----------------

log_info "Initializing database: $CACHE_DB"

sqlite3 -cmd ".timeout 30000" "$CACHE_DB" <<'SQL'
PRAGMA busy_timeout=30000;
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS scans (
    path TEXT PRIMARY KEY,
    signature TEXT NOT NULL
);
SQL

if [[ "$RESCAN" == true ]]; then
    log_info "Force rescan requested. Clearing cache."

    sqlite3 -cmd ".timeout 30000" "$CACHE_DB" \
        "DELETE FROM scans;"
fi

declare -A CACHE=()

log_debug "Loading cached signatures..."

while IFS=$'\t' read -r path signature; do
    [[ -n "$path" ]] && CACHE["$path"]="$signature"
done < <(
    sqlite3 -separator $'\t' "$CACHE_DB" \
        "SELECT path, signature FROM scans;"
)

log_info "Loaded ${#CACHE[@]} cached entries."

# ---------------- DATABASE BATCHING ----------------

echo "BEGIN IMMEDIATE;" > "$SQL_BATCH"

flush_cache() {
    (( pending > 0 )) || return 0

    log_debug "DATABASE: Committing $pending updates..."

    echo "COMMIT;" >> "$SQL_BATCH"

    if ! sqlite3 -cmd ".timeout 30000" "$CACHE_DB" < "$SQL_BATCH"; then
        log_error "Database commit failed."
        return 1
    fi

    log_debug "DATABASE: Commit successful."

    pending=0

    echo "BEGIN IMMEDIATE;" > "$SQL_BATCH"
}

queue_cache() {
    local quoted_path
    local quoted_signature

    quoted_path="$(sql_quote "$1")"
    quoted_signature="$(sql_quote "$2")"

    printf \
        "INSERT OR REPLACE INTO scans (path, signature) VALUES (%s, %s);\n" \
        "$quoted_path" "$quoted_signature" >> "$SQL_BATCH"

    ((queued+=1))
    ((pending+=1))

    log_debug "DATABASE: Queued cache entry: $1"

    if (( pending >= BATCH_SIZE )); then
        flush_cache
    fi
}

# ---------------- GENRE EXTRACTION ----------------

extract_genres() {
    awk '
    function trim(s) {
        sub(/^[[:space:]]+/, "", s)
        sub(/[[:space:]]+$/, "", s)
        return s
    }

    {
        if (toupper(substr($0, 1, 6)) != "GENRE=")
            next

        value = substr($0, 7)

        start = 1
        len = length(value)

        for (i = 1; i <= len + 1; i++) {
            ch = substr(value, i, 1)

            if (i > len || ch == "," || ch == "\\") {
                part = trim(substr(value, start, i - start))

                if (part != "")
                    print "GENRE=" part

                start = i + 1
            }
        }
    }
    ' "$TAGS" > "$GENRE_LIST"
}

# ---------------- BACKUP HANDLING ----------------

create_backup() {
    local file="$1"
    local relative_path
    local backup

    relative_path="$(realpath --relative-to="$MUSIC_DIR" "$file")"

    backup="$BACKUP_DIR/$relative_path.genre-fix.bak"

    mkdir -p -- "$(dirname "$backup")"

    if [[ -e "$backup" ]]; then

        if cmp -s -- "$file" "$backup"; then
            log_debug "Backup already exists and matches original: $backup"
            printf '%s\n' "$backup"
            return 0
        fi

        log_error "Existing backup differs from current file."
        log_error "Refusing to overwrite: $backup"
        return 1
    fi

    log_debug "Creating backup: $backup"

    if ! run_with_heartbeat \
        "Creating backup" \
        cp -p -- "$file" "$backup"; then

        log_error "Backup creation failed: $file"
        return 1
    fi

    printf '%s\n' "$backup"
}

restore_backup() {
    local backup="$1"
    local file="$2"

    log_info "Attempting to restore original file."

    if cp -p -- "$backup" "$file"; then
        log_info "Original file successfully restored."
        return 0
    fi

    log_error "CRITICAL: Could not restore original file: $file"
    return 1
}

# ---------------- HEADER ----------------

echo
echo "============================================================"
echo "                    FLAC GENRE FIXER"
echo "============================================================"
echo
echo "Music directory: $MUSIC_DIR"
echo "Database:        $CACHE_DB"
echo "Backup folder:   $BACKUP_DIR"
echo "Mode:            $([[ "$APPLY" == true ]] && echo APPLY || echo DRY RUN)"
echo "Scan:            $([[ "$RESCAN" == true ]] && echo FULL RESCAN || echo INCREMENTAL)"
echo "Debug:           $([[ "$DEBUG" == 1 ]] && echo ENABLED || echo DISABLED)"
echo "Batch size:      $BATCH_SIZE"
echo

log_info "Starting recursive scan..."

# ---------------- MAIN SCAN ----------------

while IFS= read -r -d '' file; do

    ((total+=1))

    # Detailed per-file information only in debug mode.
    log_debug "------------------------------------------------------------"
    log_debug "FILE #$total: $file"

    # Normal mode: occasional progress updates.
    if (( DEBUG == 0 && total % 250 == 0 )); then
        log_info "Progress: $total files encountered | Scanned: $scanned | Fixed: $fixed | Errors: $failed | Elapsed: $(elapsed_time)"
    fi

    if ! signature="$(stat -c '%s:%y' -- "$file")"; then
        log_error "Cannot stat file: $file"
        ((failed+=1))
        continue
    fi

    # ---------------- CACHE CHECK ----------------

    if [[ "$RESCAN" == false ]] &&
       [[ -n "${CACHE["$file"]+exists}" ]] &&
       [[ "${CACHE["$file"]}" == "$signature" ]]; then

        ((skipped+=1))

        log_debug "Cache HIT: $file"
        log_debug "Result: SKIPPED"

        continue
    fi

    ((scanned+=1))

    log_debug "Cache MISS: $file"
    log_debug "Reading FLAC metadata..."

    # ---------------- EXPORT TAGS ----------------

    if ! run_with_heartbeat \
        "Exporting metadata" \
        metaflac --export-tags-to="$TAGS" "$file"; then

        log_error "Could not read metadata: $file"
        ((failed+=1))
        continue
    fi

    # ---------------- DETECT BROKEN GENRES ----------------

    if ! grep -Eiq '^GENRE=.*(,|\\)' "$TAGS"; then

        ((clean+=1))

        log_debug "Result: CLEAN"

        queue_cache "$file" "$signature"

        continue
    fi

    ((found+=1))

    echo
    echo "============================================================"
    echo "GENRE PROBLEM DETECTED"
    echo "============================================================"
    printf 'File: %s\n' "$file"

    # ---------------- EXTRACT GENRES ----------------

    if ! extract_genres; then
        log_error "Genre extraction failed: $file"
        ((failed+=1))
        continue
    fi

    echo
    echo "BEFORE:"
    grep -i '^GENRE=' "$TAGS" | sed 's/^/  /'

    echo
    echo "AFTER:"
    sed 's/^/  /' "$GENRE_LIST"

    mapfile -t genre_tags < "$GENRE_LIST"

    if (( ${#genre_tags[@]} == 0 )); then
        log_error "No valid genres extracted: $file"
        ((failed+=1))
        continue
    fi

    # ---------------- DRY RUN ----------------

    if [[ "$APPLY" == false ]]; then

        echo
        echo "ACTION: DRY RUN - NO CHANGES"
        echo "This file will be checked again on the next run."

        continue
    fi

    # ---------------- BACKUP ----------------

    log_debug "Preparing backup..."

    if ! backup="$(create_backup "$file")"; then
        ((failed+=1))
        continue
    fi

    echo "Backup: $backup"

    # ---------------- WRITE GENRE TAGS ----------------

    # Remove ONLY GENRE tags.
    # Preserve lyrics and all other metadata.
    metaflac_args=(--remove-tag=GENRE)

    for tag in "${genre_tags[@]}"; do
        metaflac_args+=("--set-tag=$tag")
    done

    echo
    echo "Writing individual GENRE tags..."
    log_debug "Preserving all non-GENRE metadata."

    if run_with_heartbeat \
        "Updating FLAC genre tags" \
        metaflac "${metaflac_args[@]}" "$file"; then

        # ---------------- VERIFY ----------------

        log_debug "Exporting metadata for verification..."

        if metaflac --export-tags-to="$VERIFY" "$file" 2>/dev/null &&
           diff -q <(grep -i '^GENRE=' "$GENRE_LIST") \
                   <(grep -i '^GENRE=' "$VERIFY") >/dev/null; then

            ((fixed+=1))

            echo "RESULT: SUCCESS - VERIFIED"

            log_debug "Genre verification successful."

            if signature="$(stat -c '%s:%y' -- "$file")"; then
                queue_cache "$file" "$signature"
            else
                log_error "Could not obtain updated file signature."
                ((failed+=1))
            fi

        else
            log_error "Verification failed: $file"

            if restore_backup "$backup" "$file"; then
                log_info "Original restored after verification failure."
            fi

            ((failed+=1))
        fi

    else
        log_error "Metadata update failed: $file"

        if restore_backup "$backup" "$file"; then
            log_info "Original restored after update failure."
        fi

        ((failed+=1))
    fi

    # ---------------- RUNNING TOTALS ----------------

    echo
    echo "---- RUNNING TOTAL ----"

    printf 'Total: %d | Scanned: %d | Skipped: %d\n' \
        "$total" "$scanned" "$skipped"

    printf 'Clean: %d | Needs repair: %d | Fixed: %d | Errors: %d\n' \
        "$clean" "$found" "$fixed" "$failed"

    printf 'DB updates: %d | Elapsed: %s\n' \
        "$queued" "$(elapsed_time)"

done < <(find "$MUSIC_DIR" -type f -iname '*.flac' -print0)

# ---------------- FINAL COMMIT ----------------

echo
echo "============================================================"
echo "                  DATABASE FINALIZATION"
echo "============================================================"

if (( pending > 0 )); then
    flush_cache
else
    log_debug "No pending database updates."
fi

# ---------------- SUMMARY ----------------

echo
echo "============================================================"
echo "                     FINAL SUMMARY"
echo "============================================================"

printf 'Total FLAC files:          %d\n' "$total"
printf 'Files scanned:             %d\n' "$scanned"
printf 'Unchanged files skipped:   %d\n' "$skipped"
printf 'Clean files:               %d\n' "$clean"
printf 'Files needing repair:      %d\n' "$found"
printf 'Files repaired:            %d\n' "$fixed"
printf 'Errors:                    %d\n' "$failed"
printf 'Database updates:          %d\n' "$queued"
printf 'Elapsed time:              %s\n' "$(elapsed_time)"

echo
echo "Database: $CACHE_DB"
echo "Backups:  $BACKUP_DIR"

if [[ "$APPLY" == false ]]; then
    echo
    echo "DRY RUN ONLY - NO FLAC METADATA WAS MODIFIED."
    echo "Run with --apply to make changes."
fi

echo
echo "============================================================"
echo "                       FINISHED"
echo "============================================================"
