#!/bin/sh
# Builds AI Image Explorer from GitHub and (re)starts it as the container "ai-img-explorer".
#
#   sh docker-run.sh            build the image if needed, then start the container
#   sh docker-run.sh --build    rebuild the image first (after changing the Dockerfile)
#
# Code-only updates don't need a rebuild: `docker restart ai-img-explorer` pulls the latest commit.
set -e

NAME=ai-img-explorer
IMAGE=ai-image-explorer
REPO=https://github.com/frankseibel73/ai-generated-image-explorer.git#main
PORT=${PORT:-8081}

CONFIG_DIR=${CONFIG_DIR:-/media/frank/4tb/apps/ai-img-explorer}   # settings.json and the thumbnail cache
PHOTOS_DIR=${PHOTOS_DIR:-/media/frank/8tb/plex/photos}            # shown in the app as /images/photos

# Files in CONFIG_DIR are owned by this user (the one running the script, even under sudo).
RUN_AS=${SUDO_USER:-$(id -un)}
PUID=${PUID:-$(id -u "$RUN_AS")}
PGID=${PGID:-$(id -g "$RUN_AS")}

if [ ! -d "$PHOTOS_DIR" ]; then
  echo "Image folder not found: $PHOTOS_DIR" >&2
  exit 1
fi
mkdir -p "$CONFIG_DIR"

if [ "$1" = "--build" ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker build -t "$IMAGE" "$REPO"
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true

# Add more image folders with extra lines like:  -v /path/to/other:/images/other:ro \
docker run -d \
  --name "$NAME" \
  -p "$PORT:8000" \
  -e PUID="$PUID" \
  -e PGID="$PGID" \
  -v "$CONFIG_DIR:/data" \
  -v "$PHOTOS_DIR:/images/photos:ro" \
  --restart unless-stopped \
  "$IMAGE"

IP=$(hostname -I 2>/dev/null | cut -d' ' -f1)
echo "Started $NAME: http://${IP:-localhost}:$PORT"
echo "In Settings, add /images/photos (or any folder under it)."
