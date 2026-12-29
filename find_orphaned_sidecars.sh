#!/bin/bash

MUSIC_DIR="/mnt/data/media/music"

echo "Searching for orphan .txt, .lrc, .jpg, and .png files..."
echo

count=0
declare -a ORPHANS=()


while IFS= read -r -d '' file; do
    dir="$(dirname "$file")"
    name="$(basename "$file")"
    base="${file%.*}"

    case "$name" in
        artist.jpg|artist.JPG|Artist.jpg|Artist.JPG|ARTIST.JPG)
            # Keep artist.jpg if audio exists anywhere in this folder tree.
            if find "$dir" -type f \
                \( -iname "*.flac" -o -iname "*.mp3" \) \
                -print -quit | grep -q .; then
                continue
            fi
            ;;
        *)
            case "${name##*.}" in
                [jJ][pP][gG]|[pP][nN][gG])
                    # Images need audio in the same folder.
                    if find "$dir" -maxdepth 1 -type f \
                        \( -iname "*.flac" -o -iname "*.mp3" \) \
                        -print -quit | grep -q .; then
                        continue
                    fi
                    ;;
                *)
                    # LRC files need a matching audio filename.
                    if [[ -f "${base}.flac" || -f "${base}.mp3" ]]; then
                        continue
                    fi
                    ;;
            esac
            ;;
    esac

    echo "$file"
    ORPHANS+=("$file")
    ((count++))
done < <(
    find "$MUSIC_DIR" -type f \
        \( -iname "*.txt" -o -iname "*.lrc" -o -iname "*.jpg" -o -iname "*.png" \) \
        -print0
)

echo
echo "Found $count orphan sidecar file(s)."

if (( count > 0 )); then
    echo
    read -rp "Delete all orphan sidecar files? [y/N]: " answer

    case "$answer" in
        [Yy]|[Yy][Ee][Ss])
            for file in "${ORPHANS[@]}"; do
                rm -f -- "$file"
                echo "Deleted: $file"
            done
            echo "Deleted $count orphan sidecar file(s)."
            ;;
        *)
            echo "No orphan files were deleted."
            ;;
    esac
fi

echo
echo "Searching for empty folders..."
echo

# Collect empty folders deepest-first.
mapfile -d '' EMPTY_DIRS < <(
    find "$MUSIC_DIR" -mindepth 1 -depth -type d -empty -print0
)

dir_count=${#EMPTY_DIRS[@]}

if (( dir_count == 0 )); then
    echo "Found 0 empty folders."
    exit 0
fi

printf '%s\n' "${EMPTY_DIRS[@]}"
echo
echo "Found $dir_count empty folder(s)."
echo

read -rp "Delete all empty folders listed above? [y/N]: " answer

case "$answer" in
    [Yy]|[Yy][Ee][Ss])
        deleted_dirs=0
        for dir in "${EMPTY_DIRS[@]}"; do
            if [[ -d "$dir" ]] && rmdir -- "$dir" 2>/dev/null; then
                echo "Deleted folder: $dir"
                ((deleted_dirs++))
            fi
        done
        echo
        echo "Deleted $deleted_dirs empty folder(s)."
        ;;
    *)
        echo "No empty folders were deleted."
        ;;
esac
