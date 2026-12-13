# syntax=docker/dockerfile:1
#
# Self-contained deploy: this file is all you need. The app's code is cloned
# from GitHub at build time and updated with `git pull` on every container start.
#
#   docker build -t ai-image-explorer .
#   docker run -d --name explorer -p 8081:8000 -v explorer-data:/data -v /path/to/images:/images:ro --restart unless-stopped ai-image-explorer
#
# Restart the container to pick up the latest commit: docker restart explorer
# Set GIT_PULL=false to stay on the current checkout; REPO_URL / REPO_BRANCH to use a fork.
# Set PUID / PGID to make the settings and thumbnail files owned by a specific host user (default 1000).
# Folders can be added in Settings from anywhere under IMAGE_ROOTS (default /images; separate several with ':').

FROM python:3.12-slim

ARG REPO_URL=https://github.com/frankseibel73/ai-generated-image-explorer.git
ARG REPO_BRANCH=main

ENV REPO_URL=${REPO_URL} \
    REPO_BRANCH=${REPO_BRANCH} \
    GIT_PULL=true \
    DATA_DIR=/data \
    IMAGE_ROOTS=/images \
    VIRTUAL_ENV=/srv/venv \
    PATH=/srv/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home explorer \
 && mkdir -p /srv /data /images \
 && chown -R explorer /srv /data

COPY --chmod=755 <<'EOF' /usr/local/bin/start-explorer
#!/bin/sh
set -e

# Starts as root only to fix ownership of the data folder (bind mounts are often
# root-owned), then re-runs itself as the unprivileged 'explorer' user.
# The images are only read, so /images is left alone and can be mounted read-only.
if [ "$(id -u)" = "0" ]; then
  if [ -n "$PGID" ] && [ "$PGID" != "$(id -g explorer)" ]; then groupmod -o -g "$PGID" explorer; fi
  if [ -n "$PUID" ] && [ "$PUID" != "$(id -u explorer)" ]; then usermod -o -u "$PUID" explorer; fi
  if [ "$(stat -c %u:%g /srv/venv)" != "$(id -u explorer):$(id -g explorer)" ]; then
    echo "Updating ownership of /srv for uid $(id -u explorer)"
    chown -R explorer:explorer /srv
  fi
  mkdir -p "$DATA_DIR"
  # The thumbnail cache can hold many files: only walk it when the owner has changed.
  if [ "$(stat -c %u:%g "$DATA_DIR")" != "$(id -u explorer):$(id -g explorer)" ]; then
    chown -R explorer:explorer "$DATA_DIR" \
      || echo "WARNING: couldn't change ownership of $DATA_DIR; saving settings may fail" >&2
  fi
  # setpriv keeps root's environment: point HOME at the user's own so git doesn't try /root.
  export HOME=/home/explorer
  exec setpriv --reuid=explorer --regid=explorer --init-groups "$0" "$@"
fi

cd /srv

if [ ! -d app/.git ]; then
  echo "Cloning $REPO_URL ($REPO_BRANCH)"
  git clone --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" app
elif [ "$GIT_PULL" = "true" ]; then
  echo "Updating from $REPO_URL ($REPO_BRANCH)"
  if git -C app fetch --depth 1 origin "$REPO_BRANCH"; then
    git -C app reset --hard FETCH_HEAD
  else
    echo "WARNING: git fetch failed; starting with the existing checkout" >&2
  fi
fi
echo "Running commit $(git -C app rev-parse --short HEAD)"

# Reinstall Python dependencies only when requirements.txt changes.
REQ_HASH=$(sha256sum app/requirements.txt | cut -d' ' -f1)
if [ "$REQ_HASH" != "$(cat venv/.requirements-hash 2>/dev/null)" ]; then
  echo "Installing Python dependencies"
  pip install --no-cache-dir -r app/requirements.txt
  echo "$REQ_HASH" > venv/.requirements-hash
fi

cd app
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
EOF

USER explorer
WORKDIR /srv

# Pre-clone and install at build time so the first start is fast and works offline.
RUN python -m venv /srv/venv \
 && git clone --depth 1 --branch "$REPO_BRANCH" "$REPO_URL" app \
 && pip install --no-cache-dir -r app/requirements.txt \
 && sha256sum app/requirements.txt | cut -d' ' -f1 > venv/.requirements-hash

# The start script drops back to 'explorer' after fixing folder ownership.
USER root
EXPOSE 8000
VOLUME ["/data"]
CMD ["start-explorer"]
