#!/bin/bash

###########################################
# Plex Music Library Scanner
#
# Option 1:
#   Refresh artists with music modified in the last X minutes.
#
# Option 2:
#   Refresh the entire music library.
###########################################

# ---------------------------
# Configuration
# ---------------------------
PLEX_URL="${PLEX_URL:-}"
PLEX_TOKEN="${PLEX_TOKEN:-}"
SECTION_ID=5

HOST_ROOT="/mnt/data/media/music/"
PLEX_ROOT="/data/media/music/"

MINUTES=30

# ---------------------------
# Functions
# ---------------------------

scan_recent() {

    echo
    echo "=== PLEX MUSIC INCREMENTAL SCAN ==="
    echo

    declare -A ARTISTS

    while IFS= read -r FILE
    do
        RELATIVE="${FILE#$HOST_ROOT}"

        # Artist is always the first directory
        ARTIST="${RELATIVE%%/*}"

        [[ -z "$ARTIST" ]] && continue

        ARTISTS["$ARTIST"]=1

    done < <(find "$HOST_ROOT" -type f -mmin -"$MINUTES")

    if [[ ${#ARTISTS[@]} -eq 0 ]]; then
        echo "No recently modified music found."
        return
    fi

    COUNT=0

    for ARTIST in "${!ARTISTS[@]}"
    do
        ((COUNT++))

        PLEX_PATH="${PLEX_ROOT}${ARTIST}"

        echo
        echo "[$COUNT/${#ARTISTS[@]}] Refreshing:"
        echo "  $PLEX_PATH"

        HTTP=$(curl -s -o /dev/null \
            -w "%{http_code}" \
            -G "$PLEX_URL/library/sections/$SECTION_ID/refresh" \
            --data-urlencode "path=$PLEX_PATH" \
            --data-urlencode "X-Plex-Token=$PLEX_TOKEN")

        if [[ "$HTTP" == "200" ]]; then
            echo "  ✓ Success"
        else
            echo "  ✗ Failed (HTTP $HTTP)"
        fi
    done

    echo
    echo "Finished refreshing ${#ARTISTS[@]} artist(s)."
}

scan_all() {

    echo
    echo "Refreshing entire music library..."
    echo

    HTTP=$(curl -s -o /dev/null \
        -w "%{http_code}" \
        -G "$PLEX_URL/library/sections/$SECTION_ID/refresh" \
        --data-urlencode "X-Plex-Token=$PLEX_TOKEN")

    if [[ "$HTTP" == "200" ]]; then
        echo "✓ Full library refresh started."
    else
        echo "✗ Failed (HTTP $HTTP)"
    fi
}

# ---------------------------
# Menu
# ---------------------------

while true
do
    clear

    echo "========================================="
    echo "        Plex Music Scanner"
    echo "========================================="
    echo
    echo "1) Scan recently modified music"
    echo "2) Scan entire music library"
    echo "3) Quit"
    echo

    read -rp "Choose an option: " CHOICE

    case "$CHOICE" in
        1)
            scan_recent
            read -rp "Press Enter to continue..."
            ;;
        2)
            scan_all
            read -rp "Press Enter to continue..."
            ;;
        3)
            exit 0
            ;;
        *)
            echo
            echo "Invalid option."
            sleep 2
            ;;
    esac
done
