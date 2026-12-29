#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON="$SCRIPT_DIR/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
    PYTHON="$(command -v python3)"
fi

PORT=8484
URL="http://127.0.0.1:${PORT}"
PID_FILE="$SCRIPT_DIR/.plexamp-manager.pid"
LOG_FILE="$SCRIPT_DIR/.plexamp-manager.log"

is_managed_process() {
    local pid="$1" cwd args
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    cwd="$(readlink "/proc/$pid/cwd" 2>/dev/null || true)"
    args="$(ps -p "$pid" -o args= 2>/dev/null || true)"
    [[ "$cwd" == "$SCRIPT_DIR" && "$args" == *"app.py"* ]]
}

read_managed_pid() {
    [[ -f "$PID_FILE" ]] || return 1
    local pid
    pid="$(<"$PID_FILE")"
    if is_managed_process "$pid"; then
        echo "$pid"
        return 0
    fi
    rm -f "$PID_FILE"
    return 1
}

find_managed_pids() {
    local proc pid
    for proc in /proc/[0-9]*; do
        pid="${proc##*/}"
        if is_managed_process "$pid"; then
            echo "$pid"
        fi
    done
}

stop_server() {
    local pid
    if ! pid="$(read_managed_pid)"; then
        if curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
            local -a candidates
            mapfile -t candidates < <(find_managed_pids)
            if [[ "${#candidates[@]}" -ne 1 ]]; then
                echo "Plexamp Music Toolkit responds at $URL, but this launcher found ${#candidates[@]} matching app processes. Refusing to stop an ambiguous process."
                return 1
            fi
            pid="${candidates[0]}"
        fi
        if [[ -z "$pid" ]]; then
            echo "Plexamp Music Toolkit is not running."
            return 0
        fi
    fi

    echo "Stopping Plexamp Music Toolkit (PID $pid)..."
    kill -TERM "$pid" 2>/dev/null || true
    for _ in {1..40}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$PID_FILE"
            echo "Stopped."
            return 0
        fi
        sleep 0.25
    done
    echo "Server did not stop in time; sending SIGKILL."
    kill -KILL "$pid" 2>/dev/null || true
    rm -f "$PID_FILE"
}

start_server() {
    if read_managed_pid >/dev/null; then
        echo "Plexamp Music Toolkit is already running at $URL (PID $(<"$PID_FILE"))."
        return 0
    fi
    if curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
        echo "Plexamp Music Toolkit is already responding at $URL (not started by this launcher)."
        return 0
    fi

    echo "=========================================================="
    echo "          Starting Plexamp Music Toolkit                  "
    echo "=========================================================="
    echo "URL: $URL"
    echo "Press Ctrl+C to stop the server."
    echo

    "$PYTHON" "$SCRIPT_DIR/app.py" &
    SERVER_PID=$!
    echo "$SERVER_PID" > "$PID_FILE"

    cleanup() {
        trap - SIGINT SIGTERM EXIT
        if is_managed_process "$SERVER_PID"; then
            echo -e "\nStopping Plexamp Music Toolkit (PID $SERVER_PID)..."
            kill -TERM "$SERVER_PID" 2>/dev/null || true
            wait "$SERVER_PID" 2>/dev/null || true
        fi
        [[ "$(<"$PID_FILE" 2>/dev/null || true)" == "$SERVER_PID" ]] && rm -f "$PID_FILE"
    }
    trap cleanup SIGINT SIGTERM EXIT

    ready=false
    for _ in {1..20}; do
        if curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
            ready=true
            break
        fi
        sleep 0.25
    done

    if [[ "$ready" == true ]]; then
        echo "Server ready! Opening browser..."
        if command -v xdg-open >/dev/null 2>&1; then
            xdg-open "$URL" >/dev/null 2>&1 &
        elif command -v firefox >/dev/null 2>&1; then
            firefox "$URL" >/dev/null 2>&1 &
        fi
    else
        echo "Warning: Server did not respond within 5 seconds."
    fi
    wait "$SERVER_PID"
}

start_daemon() {
    if read_managed_pid >/dev/null; then
        echo "Plexamp Music Toolkit is already running at $URL (PID $(<"$PID_FILE"))."
        return 0
    fi
    if curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
        echo "Plexamp Music Toolkit is already responding at $URL (not started by this launcher)."
        return 0
    fi

    echo "Starting Plexamp Music Toolkit in the background..."
    echo "URL: $URL"
    echo "Log: $LOG_FILE"
    nohup "$PYTHON" "$SCRIPT_DIR/app.py" >>"$LOG_FILE" 2>&1 </dev/null &
    local pid=$!
    echo "$pid" > "$PID_FILE"

    for _ in {1..20}; do
        if curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
            echo "Server ready! Opening browser..."
            if command -v xdg-open >/dev/null 2>&1; then
                xdg-open "$URL" >/dev/null 2>&1 &
            elif command -v firefox >/dev/null 2>&1; then
                firefox "$URL" >/dev/null 2>&1 &
            fi
            echo "Plexamp Music Toolkit is running in the background (PID $pid)."
            return 0
        fi
        if ! is_managed_process "$pid"; then
            rm -f "$PID_FILE"
            echo "Server failed to start. See $LOG_FILE for details." >&2
            return 1
        fi
        sleep 0.25
    done

    echo "Warning: Server did not respond within 5 seconds. Check $LOG_FILE."
    echo "Background process PID: $pid"
}

case "${1:-start}" in
    start) start_server ;;
    daemon|background) start_daemon ;;
    stop) stop_server ;;
    restart)
        stop_server
        start_server
        ;;
    status)
        if pid="$(read_managed_pid)"; then
            echo "Plexamp Music Toolkit is running at $URL (PID $pid)."
        elif curl -s -o /dev/null -m 1 "$URL/api/status" 2>/dev/null; then
            echo "Plexamp Music Toolkit responds at $URL, but is not tracked by this launcher."
        else
            echo "Plexamp Music Toolkit is not running."
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 [start|daemon|stop|restart|status]" >&2
        exit 2
        ;;
esac
