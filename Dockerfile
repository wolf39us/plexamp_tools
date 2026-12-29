FROM rust:1.92-bookworm AS songrec-builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential gettext libasound2-dev libclang-dev libglib2.0-dev \
    libpipewire-0.3-dev libsoup-3.0-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN cargo install --git https://github.com/marin-m/SongRec.git --tag 0.7.5 \
    --no-default-features --root /songrec-install

FROM python:3.12-slim-bookworm

LABEL org.opencontainers.image.source="https://github.com/wolf39us/plexamp_tools" \
      org.opencontainers.image.title="Plexamp Toolbox" \
      org.opencontainers.image.description="Local web tools for managing a Plex music library"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLEXAMP_DATA_DIR=/config \
    PLEXAMP_MUSIC_DIR=/data/media/music \
    PLEXAMP_HOST=0.0.0.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    bash ca-certificates curl ffmpeg flac libasound2 libchromaprint-tools \
    libglib2.0-0 libpipewire-0.3-0 libsoup-3.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=songrec-builder /songrec-install/bin/songrec /usr/local/bin/songrec

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py fix_release_dates.py ./
COPY core/*.py ./core/
COPY core/genre_mapping_seed.json ./core/
COPY web/ ./web/
COPY assets/ ./assets/
COPY duplicates_checker/duplicate_tracks.sh ./duplicates_checker/
COPY find_orphaned_sidecars.sh plex_library_scanner.sh launch.sh ./
VOLUME ["/config"]
EXPOSE 8484
CMD ["python", "app.py"]
