# AI Image Explorer

A self-hosted, dark-themed viewer for folders of AI-generated images. Add folders in **Settings**; they
appear in a collapsible menu on the left, with their subfolders as a tree. The right side shows the selected folder as a masonry grid,
with as many columns as fit and every preview in its true aspect ratio.

- Hover an image and click the icon in its upper-left corner, or double-click it, to open the viewer.
- The viewer shows the image large with its **prompt**, negative prompt and generation settings read
  from the file's metadata. Close it with the icon in the upper left or **Esc**.
- The **‹ ›** arrows (or ← →) step through the folder and wrap around: previous on the first image goes
  to the last, next on the last goes to the first.

Prompts are read from AUTOMATIC1111 / Forge / SD.Next (`parameters`), ComfyUI (`prompt` node graph),
InvokeAI, NovelAI, SwarmUI and Fooocus PNGs, and from EXIF `UserComment` / `ImageDescription` in JPEG and
WebP. The viewer's **Raw metadata** section shows everything else in the file.

## Deploy (Dockerfile only)

The Dockerfile is self-contained: it clones this repo when the image is built and runs `git pull`
every time the container starts. On any server with Docker, copy just the `Dockerfile` and run:

```sh
docker build -t ai-image-explorer .
docker run -d --name explorer -p 8081:8000 \
  -v explorer-data:/data -v /path/to/your/images:/images:ro \
  --restart unless-stopped ai-image-explorer
```

Open http://<server>:8081, then **Settings → Add a folder** and pick any folder under `/images`.
To update to the latest commit: `docker restart explorer`.
Python dependencies are reinstalled on start only when `requirements.txt` changes.

| Setting | Default | Purpose |
|---|---|---|
| `GIT_PULL` (env) | `true` | `false` keeps the current checkout on restart |
| `REPO_URL` / `REPO_BRANCH` (build arg or env) | this repo / `main` | deploy a fork or another branch |
| `PUID` / `PGID` (env) | `1000` | owner of the settings and thumbnail files (match your host user for bind mounts) |
| `IMAGE_ROOTS` (env) | `/images` | folders may be added from anywhere under these; separate several with `:` |
| `/data` (volume) | | `settings.json` (the folder list) and the `thumbs/` preview cache |
| `/images` (volume) | | your images; mount read-only, the app never writes to them |

To use several image locations, mount each under `/images`, e.g.
`-v /mnt/comfy/output:/images/comfy:ro -v /mnt/a1111/outputs:/images/a1111:ro`.

### docker compose

```sh
IMAGES_DIR=/path/to/your/images docker compose up -d --build
```

This keeps settings and thumbnails in `./data` next to the compose file and mounts `IMAGES_DIR`
(default `./images`) at `/images`. On Windows with Docker Desktop, a path such as `D:/AI/outputs` works.
Note that the container runs the code **from GitHub**, not your local working copy: push changes, then
`docker compose restart`.

## Run locally without Docker

```sh
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8081
```

Run locally, any folder on the machine can be added (set `IMAGE_ROOTS` to restrict it). Settings and
thumbnails go in `./data`.

## Notes

- Previews are 480px-wide WebP thumbnails, made on first view and cached in `/data/thumbs`. Delete that
  folder to clear the cache; it is rebuilt as needed. A changed file gets a new thumbnail automatically.
- Each added folder's subfolders appear as a tree in the menu (expand with the arrow, a double-click, or
  → / ←). Selecting a folder shows only the images directly inside it, not those in its subfolders.
- Folders named with a leading date (`2026-12-11`, `20261211`) are listed first, newest first; the
  button at the top of the tree reverses them. Other folders follow A–Z.
- Press the refresh button in the toolbar to pick up new images in the current folder.
- Supported files: PNG, JPEG, WebP, GIF, BMP.

## Layout

- `app/main.py`: FastAPI. Folder settings, folder browser, image list, thumbnails and originals.
- `app/metadata.py`: prompt and settings extraction for each generator's metadata format.
- `app/static/`: the UI (plain HTML/CSS/JS, no build step).
