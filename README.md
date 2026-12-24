# pdf-dispatch

[![Release](https://img.shields.io/github/v/release/Lheriss/pdf-dispatch?sort=semver)](https://github.com/Lheriss/pdf-dispatch/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Build](https://github.com/Lheriss/pdf-dispatch/actions/workflows/docker-build.yml/badge.svg)](https://github.com/Lheriss/pdf-dispatch/actions/workflows/docker-build.yml)
[![Container](https://img.shields.io/badge/ghcr.io-pdf--dispatch-2496ED?logo=docker&logoColor=white)](https://github.com/Lheriss/pdf-dispatch/pkgs/container/pdf-dispatch)

Self-hosted Docker service that splits multi-page PDFs on detection of barcodes or QR codes. A web interface lets you configure everything without restarting the container.

## Screenshots

<p align="center">
  <img src="docs/img/main-interface.png" alt="pdf-dispatch main interface" width="800"><br>
  <em>Main interface — drag-and-drop upload zone, live statistics and activity log</em>
</p>

<p align="center">
  <img src="docs/img/triggers.png" alt="Split trigger and filename configuration" width="800"><br>
  <em>Split triggers and filename builder — drag tokens to compose output names, with a live preview</em>
</p>

<p align="center">
  <img src="docs/img/options.png" alt="Options panel" width="800"><br>
  <em>Options — separator placement, per-trigger subfolders, source archiving, and the configuration sub-panels</em>
</p>

<p align="center">
  <img src="docs/img/email.png" alt="Email (IMAP) polling configuration" width="800"><br>
  <em>Email input — poll an IMAP mailbox for PDF attachments, with sender/subject filters and TLS control</em>
</p>

## Features

- **Automatic splitting** — monitors a folder; every PDF dropped in is processed immediately
- **Three input sources** — watched folder, web interface (drag-and-drop or API upload), IMAP email
- **Flexible trigger matching** — exact codes, glob patterns (`INVOICE*`, `[A-Z][0-9]`), case-insensitive
- **Blank-page separators** — split on plain blank sheets from the paper tray, office-copier style, with no printed barcode pages to manage (opt-in)
- **Detection test panel** — drop a page to see which codes are found and whether they match a trigger, without processing anything
- **Configurable filename construction** — tokens (trigger, date, counter, free text) drag-and-drop reordered
- **Outbound notifications** — HTTP webhook and/or post-processing shell script after each file
- **Automatic retention** — optionally delete old `processed/` and `error/` files so the disk never fills silently
- **REST API** — full programmatic control; OpenAPI 3.1 spec + Swagger UI built in
- **Multi-architecture image** — published for `linux/amd64` and `linux/arm64` (Raspberry Pi, ARM NAS)
- **Bilingual interface** — French and English

---

## How it works

```
[Watched folder /data/input/]  ─┐
[Web interface / API upload]   ─┼─→ [pdf-dispatch] → /data/output/             (split documents)
[IMAP email attachments]       ─┘                  → /data/output/no_code/      (no trigger found)
                                                   → /data/output/error/        (invalid files)
                                                   → /data/output/processed/    (archived sources)
                                                   → /data/output/<trigger>/    (if subfolders on)
```

After each file: optional **post-processing script** and/or **outbound webhook** — see the Advanced sections.

---

## 1. Deployment — Quick guide

### Prerequisites

- Docker + Docker Compose (or Portainer)
- A data folder on the host, readable/writable by the container user

The image is published for both `linux/amd64` and `linux/arm64`, so it runs on a typical x86 NAS as well as on ARM hardware (Raspberry Pi 4/5, ARM-based NAS) — Docker pulls the right architecture automatically.

```bash
# Create the data folder (adapt the path to your setup)
mkdir -p /your/data/path
```

> ⚠️ **Synology NAS** — if permissions revert to `d---------+` after `chmod`, set them via DSM → Control Panel → Shared Folder → Permissions → Read/Write, then apply to child folders.

### docker-compose.yml

```yaml
services:
  pdf-dispatch:
    image: ghcr.io/lheriss/pdf-dispatch:latest
    container_name: pdf-dispatch
    restart: unless-stopped

    environment:
      DATA_DIR: /data

      # ⚠️ Adapt to your system — run 'id <youruser>' to find these values
      PUID: "${PUID:-1000}"
      PGID: "${PGID:-1000}"

      # ⚠️ Required if you use email retrieval — generate once and never change
      # Generate with: openssl rand -hex 32
      EMAIL_SECRET: "${EMAIL_SECRET:-}"

      TZ: "${TZ:-Europe/Zurich}"

      # Optional — see Environment variables section for the full list
      # APP_USERNAME: "${APP_USERNAME:-}"
      # APP_PASSWORD: "${APP_PASSWORD:-}"
      # BARCODE_DPI: "300"

    volumes:
      # ⚠️ Replace DATA_VOLUME with your actual data folder path
      # Example: DATA_VOLUME=/opt/pdf-dispatch/data
      - "${DATA_VOLUME:-/data}:/data"
      # Writable scratch space for PDF page rendering — keeps the rest
      # of the container filesystem effectively read-only.
      - type: tmpfs
        target: /tmp
        tmpfs:
          size: "${TMP_SIZE:-512m}"

    ports:
      - "${PORT:-5880}:5000"

    # ── Resource limits ────────────────────────────────────────────────────
    # A single malicious or oversized PDF can exhaust all available RAM
    # during barcode rasterisation (300 DPI, ~26 MB per A4 page).
    # These limits contain the damage to this container only.
    mem_limit: "${MEM_LIMIT:-2g}"
    memswap_limit: "${MEM_LIMIT:-2g}"   # = mem_limit → swap disabled
    cpus: "${CPU_LIMIT:-2.0}"
    pids_limit: "${PIDS_LIMIT:-256}"

    # ── Hardening ─────────────────────────────────────────────────────────
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    cap_add:
      - CHOWN      # entrypoint.sh: chown /data to PUID/PGID
      - SETUID     # gosu: drop from root to PUID after setup
      - SETGID
      - DAC_OVERRIDE
      - FOWNER
    # Note: the container is NOT read_only because entrypoint.sh writes to
    # /etc/passwd and /etc/group during PUID/PGID setup (before gosu drops
    # privileges). The application itself only writes to /data and /tmp.
```

### ⚠️ Critical first-time configuration

These three items **must** be adapted before first launch — the defaults will not work for your system:

| Item | Why | How |
|------|-----|-----|
| `PUID` / `PGID` | Files must be owned by your user, not root | Run `id <youruser>` on the host |
| Volume path | Points to your actual data folder | Replace `/your/data/path` |
| `EMAIL_SECRET` | Required to store IMAP passwords — without it, saving one is refused | `openssl rand -hex 32` |

### First sign-in

The web interface is protected by an administrator account that you create on first start (or that you predefine with `APP_USERNAME` / `APP_PASSWORD`, in which case this step is skipped):

1. Read the one-time **setup code** from the container log:
   ```bash
   docker logs pdf-dispatch 2>&1 | grep "setup code"
   ```
   It proves you have access to the server, so nobody else on the network can claim the instance before you. A new code is printed at each start until setup is completed.
2. Open `http://<host>:5880`. You land on **Initial setup**: enter the code, choose a username (default `admin`) and a password (at least 8 characters).

You are then signed in. The browser stays signed in (session cookie, renewed while you use the interface; it expires after `SESSION_LIFETIME_DAYS` of inactivity, 30 by default) and across container restarts and image updates. **Sign out** is in the header; the password can be changed in the **API access** panel.

#### Resetting the administrator password

If the password is lost, either:
- set `APP_USERNAME` and `APP_PASSWORD` in the container environment and recreate it — they take precedence over the stored account; or
- stop the container, empty the `admin_username` and `admin_password_hash` values in `.splitter_config.json`, and start it again — a new setup code is printed and the setup page reappears.

Both require access to the server, as intended.

### Container hardening and resource limits

The `docker-compose.yml` shipped with the project applies several layers of
protection out of the box. All numeric limits are tunable via environment
variables.

#### Resource limits — why they matter

At `BARCODE_DPI=300`, rasterising one A4 page to a PIL image requires
approximately **26 MB of RAM**. Without limits:

| Scenario | Peak RAM | Risk |
|----------|----------|------|
| 10-page PDF, 1 concurrent | ~260 MB | Low |
| 60-page PDF, 2 concurrent | ~3 GB | Container OOM kill (exit 137) |
| Malicious 1000-page PDF | ~26 GB | Entire host OOM |

The default `MEM_LIMIT=2g` **contains** an OOM event to this container only.
`MAX_PAGES=100` and `MAX_UPLOAD_MB=50` reject oversized inputs before any
rendering begins, so normal workloads never approach the memory cap.

> **Exit code 137** means the Linux OOM killer terminated the process.
> If you see this in Portainer or `docker ps`, lower `MAX_PAGES` /
> `MAX_CONCURRENT_PROCESSING`, or raise `MEM_LIMIT` to match your hardware.

#### Automatic retention

Over months of use, `/data/output/processed/` and `/data/output/error/`
grow without bound and can silently fill the disk. Set a retention in days
to have old files deleted automatically by a background thread:

| Variable | Applies to | Default |
|----------|-----------|---------|
| `RETENTION_DAYS_PROCESSED` | `/data/output/processed/` | `0` (keep forever) |
| `RETENTION_DAYS_ERROR` | `/data/output/error/` | `0` (keep forever) |
| `RETENTION_SCAN_INTERVAL` | seconds between cleanup scans | `21600` (6h) |

A value of `0` disables cleanup for that folder, so existing installs keep
every file unless you opt in. Files are removed once their modification
time is older than the threshold; emptied per-trigger sub-folders are
pruned, and the folder roots themselves are never deleted. Each cleanup
that removes anything is logged (count and MB freed).

A cleanup can also be triggered on demand — without waiting for the scan
interval — via `POST /api/retention/run`, which returns a per-folder
summary of what was removed.

#### Capability model

The entrypoint runs briefly as `root` to fix ownership of the bind-mounted
`/data` directory (`chown -R PUID:PGID /data`) and to remap the internal user
account to match `PUID`/`PGID` (writes to `/etc/passwd` and `/etc/group`).
It then calls `gosu PUID:PGID` to drop permanently to the unprivileged user
before starting Flask — the application itself never runs as root.

The `cap_drop: ALL` + `cap_add` block retains only the five capabilities
actually used during that startup phase:

| Capability | Used for |
|------------|----------|
| `CHOWN` | `chown /data` to PUID/PGID |
| `SETUID` / `SETGID` | `gosu` identity switch |
| `DAC_OVERRIDE` | Override permissions when `chown` sees files owned by another UID |
| `FOWNER` | `chmod` on files not owned by the current UID |

`no-new-privileges:true` prevents any process inside the container from
gaining additional capabilities via `setuid` binaries.

#### Why not `read_only: true`

The entrypoint must write `/etc/passwd` and `/etc/group` to remap the
internal `nobody` user to `PUID`/`PGID`. These files are on the root
filesystem (not on `/data` or `/tmp`), so `read_only` would break every
container start. The application phase only ever writes to `/data` (bind
mount) and `/tmp` (tmpfs), which are separately mounted and controlled.

#### Tuning for your hardware

```bash
# Light NAS (2 GB RAM, 2 cores) — conservative
MEM_LIMIT=1g  CPU_LIMIT=1.0  MAX_PAGES=50  MAX_CONCURRENT_PROCESSING=1

# Desktop / server (16 GB RAM, 8 cores) — generous
MEM_LIMIT=8g  CPU_LIMIT=4.0  MAX_PAGES=200 MAX_CONCURRENT_PROCESSING=4
```

Set these in Portainer's **Environment variables** section or in a `.env`
file alongside `docker-compose.yml`.

---

### Deploying with Portainer

Create a **Stack** and either paste the contents of `docker-compose.yml`
(Web editor) or point the stack at this repository (Repository method):

| Field | Value |
|-------|-------|
| Repository URL | `https://github.com/Lheriss/pdf-dispatch` |
| Repository reference | `refs/heads/main` |
| Compose path | `docker-compose.yml` |
| Authentication | None — the repository and the image are public |

Set your environment variables (`DATA_VOLUME`, `PUID`, `PGID`,
`EMAIL_SECRET`, …) in the stack's **Environment variables** section.

> **Updating**: pull the new image and redeploy the stack (Portainer:
> *Recreate* with *Re-pull image* checked). Portainer's automatic GitOps
> polling also works, but be aware that tracking `main` redeploys your
> container on **every** upstream commit, including documentation changes.
> If you prefer explicit upgrades, deploy from the Web editor and update
> manually when a [new release](https://github.com/Lheriss/pdf-dispatch/releases)
> is published.

### Automatically created subfolders

On first startup, pdf-dispatch creates all required subfolders inside `/data`:

```
/data/
├── .splitter_config.json   ← all settings (persistent across restarts)
├── input/                  ← drop PDFs here to process them
└── output/
    ├── error/              ← invalid or unreadable files
    ├── processed/          ← archived source files (if archiving is on)
    └── no_code/            ← PDFs where no trigger code was detected
```

### Environment variables

| Variable | Default | Description |
|----------|---------|-------------|
| `DATA_DIR` | `/data` | Root data folder — all subfolders are managed beneath it |
| `PUID` | — | UID of the host user who should own the output files |
| `PGID` | — | GID of the host user |
| `TZ` | `Europe/Zurich` | Container timezone |
| `EMAIL_SECRET` | — | Encryption key for stored IMAP passwords. **Required for email polling**: without it, saving an IMAP password is refused with an explicit error (no temporary key is generated, and the key is never written to the log). **Set this once and never change it** — a different key makes stored passwords unreadable; the activity log then says so explicitly, and re-entering the passwords fixes it. Generate with `openssl rand -hex 32`. |
| `APP_LANGUAGE` | `fr` | Interface language at first startup (`fr` or `en`). After first launch the saved value in the config file takes precedence. |
| `APP_USERNAME` | — | Predefined administrator username (with `APP_PASSWORD`). When both are set, the first-run setup is skipped, these credentials are used on the sign-in page and accepted in an HTTP Basic `Authorization` header, and they cannot be changed from the interface. |
| `APP_PASSWORD` | — | Predefined administrator password (see `APP_USERNAME`). Changing it signs every browser out. |
| `API_KEY` | — | Override the auto-generated API key. If absent, a key is generated at first startup and stored in `.splitter_config.json`. The API key is for scripts and integrations (`X-API-Key` header); people sign in with the administrator account. |
| `SESSION_LIFETIME_DAYS` | `30` | How long the web-interface session stays valid after sign-in. |
| `SESSION_COOKIE_SECURE` | `false` | Set to `true` when the interface is served over HTTPS (e.g. behind a reverse proxy) so the session cookie is only sent over HTTPS. Leave `false` for plain HTTP on a LAN, otherwise sign-in will not stick. |
| `SESSION_COOKIE_NAME` | `pdf_dispatch_session_<id>` | Name of the session cookie. By default it ends with a short identifier derived from the instance's own secret, so several instances on the same host (different ports) keep separate sign-ins — browsers do not separate cookies by port. Set it only to force a specific name (1-64 letters, digits, `_` or `-`). |
| `POST_PROCESS_SCRIPT` | — | Path (inside the container) to a script run after every file. See [Post-processing hook](#3-post-processing-hook). |
| `POST_PROCESS_TIMEOUT` | `30` | Seconds before the script is killed |
| `BARCODE_SCANNER` | `ZXING` | `ZXING` (recommended) or `PYZBAR` |
| `BARCODE_DPI` | `300` | Increase to `600` if codes are not detected |
| `BARCODE_DPI_SCAN` | `200` | DPI used for the fast first pass over all pages. Pages where a barcode is detected are re-decoded at `BARCODE_DPI` for accuracy. Pages with no code (content pages) are never rasterised at full DPI, making large all-content PDFs ~4× faster to process. Set equal to `BARCODE_DPI` to disable two-pass mode and always scan at full DPI. Increase this value if codes are missed during the first pass — typically when the code occupies a small area of the page (e.g. QR codes embedded in email attachments rather than on dedicated separator sheets), or when codes are small or printed at low quality. |
| `BARCODE_UPSCALE` | `1.0` | Upscale factor applied before detection |
| `BLANK_PAGE_SPLIT` | `false` | Enable blank-sheet separators (see [Blank-page separators](#blank-page-separators)). Off by default. |
| `BLANK_PAGE_THRESHOLD` | `0.005` | Ink ratio below which a page is treated as blank. Lower = stricter (only near-empty pages); higher = more lenient. Calibrate with the Detection test panel. |
| `BLANK_PAGE_OFFSET` | `50` | How much darker than the page's own average brightness (0–255 scale) a pixel must be to count as ink. Raise it if paper texture or show-through makes blank sheets look inked; lower it for very faint content. |
| `BLANK_PAGE_LR_MARGIN` | `0.10` | Fraction of the page width cropped from the left **and** right edges before measuring ink (ignores scanner edge streaks, punch holes). |
| `BLANK_PAGE_TB_MARGIN` | `0.05` | Fraction of the page height cropped from the top **and** bottom edges before measuring ink. |
| `FILE_STABLE_TIMEOUT` | `60` | Max seconds to wait for a file to stop changing before processing. Files that exceed this timeout (zero bytes, or still growing) are moved to `/data/output/error/`. |
| `FILE_STABLE_INTERVAL` | `2` | Seconds between two file-size checks during stabilisation |
| `MAX_LOG_ENTRIES` | `200` | Maximum number of entries kept in the activity log |
| `HEALTHZ_MIN_FREE_MB` | `100` | Free space in `DATA_DIR` (MB) below which `/healthz` reports the `disk` check as failed (HTTP 503) |
| `MAX_UPLOAD_MB` | `50` | Maximum file size accepted by `/api/upload` and the web drag-and-drop. Files exceeding this limit are rejected immediately (HTTP 400 with a clear error message) — no bytes are written to disk. Reduce if memory is constrained. |
| `MAX_PAGES` | `100` | Maximum number of pages a PDF may contain. Checked after upload using pypdf (no rendering — cheap) and before the watchdog starts barcode scanning. PDFs over the limit are deleted and an error is returned to the caller. At `BARCODE_DPI=300`, each A4 page requires ~26 MB of RAM during scanning; a 200-page PDF would need ~5 GB and crash the container. |
| `DETECT_MAX_PAGES` | `10` | Maximum number of pages analysed by the **Detection test** panel / `POST /api/detect` (also capped by `MAX_PAGES`). Detection rasterises every page at full DPI, so keep it small. |
| `MAX_CONCURRENT_PROCESSING` | `2` | Maximum number of PDFs processed simultaneously. All three processing modes (watchdog/file-drop, API upload, email attachment) funnel through the same `process_file` function; this setting limits how many run concurrently regardless of source. At `BARCODE_DPI=300` each concurrent render occupies ~26 MB per page; more than 2–3 simultaneous renders can saturate the NAS CPU/RAM and make the Flask API unresponsive (GET `/api/tasks` latency spikes from 2 ms to tens of seconds). Increase only if your hardware has spare capacity. |
| `MAX_WORKER_THREADS` | `max(8, MAX_CONCURRENT_PROCESSING + 4)` | Size of the internal thread pool shared between the file-drop watchdog and `scan_existing`. Each incoming file consumes one worker slot while waiting for stabilisation; the rendering concurrency is further limited by `MAX_CONCURRENT_PROCESSING`. Reducing this value limits memory pressure on very constrained hardware (each thread has ~8 MB of virtual stack); increasing it allows more files to be queued in parallel before hitting the pool limit. Default is at least 8 to handle normal spikes at startup. |
| `API_TASK_TIMEOUT` | `120` | Hard deadline in seconds for processing a single PDF. Checked immediately before and after `find_split_pages` (the DPI-render step). If the deadline is exceeded the file is moved to `/data/output/error/` and the task is marked `error`. Cannot interrupt an ongoing page render (Python threads cannot be killed), but prevents post-processing of a result that arrived after the deadline and releases the concurrency slot. |
| `MAX_REQUEST_MB` | `500` | Global ceiling on the HTTP request body size across **all** endpoints (in megabytes). Flask's WSGI layer buffers the full request body before any application code runs; without this cap a single oversized JSON body could exhaust memory regardless of `MAX_UPLOAD_MB`. The upload route applies its own `MAX_UPLOAD_MB` limit per file on top of this ceiling, so a multipart batch of several files can legitimately exceed `MAX_UPLOAD_MB` in aggregate without hitting `MAX_REQUEST_MB`. Reduce on very memory-constrained hardware; increase only if you routinely upload very large batches. |
| `APP_VERSION` | — | Version string shown in the footer and injected into `/api/openapi.json`. Set automatically at build time from the commit SHA — do not override in production. |
| `PORT` | `5880` | Host port mapped to the container's internal port 5000. Change if 5880 conflicts with another service. |
| `DATA_VOLUME` | `/data` | Host path mounted as `/data` inside the container. Set this in Portainer's environment variables instead of editing `docker-compose.yml` directly. |
| `TMP_SIZE` | `512m` | Size of the tmpfs mount at `/tmp`. `pdf2image` writes rendered page images here during barcode scanning. Increase if you process very large PDFs at high DPI, or if the rasteriser crashes with "no space left on device" errors. |
| `MEM_LIMIT` | `2g` | Hard memory cap for the container (`mem_limit` + `memswap_limit`). At 300 DPI each A4 page requires ~26 MB of RAM during rasterisation; a 60-page PDF with `MAX_CONCURRENT_PROCESSING=2` can peak at ~3 GB. **If this limit is exceeded, Docker kills the container with exit code 137 (OOM kill)** — increase the limit on machines with more RAM, or lower `MAX_PAGES` and `MAX_CONCURRENT_PROCESSING` to reduce peak usage. Setting `memswap_limit` equal to `mem_limit` disables swap for this container, which avoids latency spikes from disk-backed memory. |
| `CPU_LIMIT` | — | CPU quota (`cpus`), expressed in fractional cores (`1.5` = 1.5 cores). **Not set by default** — requires `CONFIG_CFS_BANDWIDTH` kernel support and mounted cgroup CPU controllers. Absent from the default `docker-compose.yml` because it causes a fatal error on NAS kernels that lack this support (Synology DSM, some ARM boards). To enable it on a compatible host, add `cpus: "${CPU_LIMIT:-2.0}"` to the compose file. |
| `PIDS_LIMIT` | `256` | Maximum number of processes and threads (`pids_limit`). Protects against runaway thread creation from a defective PDF or a bug in the thread pool. Reduce on very constrained devices; increase if you see "fork: Resource temporarily unavailable" errors under heavy load. |
| `SSRF_PROTECTION` | `off` | When set to `block`, every outbound connection pdf-dispatch makes from its configuration — webhook deliveries, webhook test, IMAP connection test **and IMAP polling** — is restricted to public addresses. The host is resolved to all its IPv4/IPv6 addresses; the connection is refused (HTTP 400 on the test routes) if resolution fails or if any address is private, loopback, link-local, multicast, reserved, unspecified (`0.0.0.0`, `::`), in the shared CGNAT/Tailscale range `100.64.0.0/10`, or an IPv4-mapped form of those. The socket connects to the address that was checked (no second lookup, so DNS rebinding cannot slip through), and `HTTP(S)_PROXY` variables are ignored for webhooks. To reach specific local services in this mode, list them in `SSRF_ALLOW`. Set to `off` (default) to allow every destination. In both modes webhook redirects are never followed. |
| `SSRF_ALLOW` | — | Exceptions to `SSRF_PROTECTION=block`: comma- or space-separated IP addresses or CIDR ranges, optionally restricted to one port — e.g. `192.168.1.10:8123` (Home Assistant), `192.168.1.20:993` (LAN mail server), `[fd00::5]:993`, `10.0.0.0/24`. Matched against the addresses the host **resolves to**, never against host names (a host-name entry is ignored), so a name cannot be re-pointed to an unlisted internal address. Invalid entries are ignored and reported in the log at startup. Shown in `/api/runtime`. |

---

## 2. Web interface

Access the interface at `http://<host>:5880`. All configuration is applied immediately — no restart needed.

### Split triggers

The trigger list defines which barcode/QR code values cause a split. If the list is empty, **every detected code** triggers a split.

**Glob patterns** are supported: `INVOICE*` matches `INVOICE`, `INVOICE_2025`, etc. Patterns `*`, `?`, `[A-Z]`, `[0-9]` follow standard Unix glob syntax.

Each trigger in the list shows indicator badges:

| Badge | Meaning |
|-------|---------|
| `~` | Glob pattern |
| `Aa` | Case-insensitive matching active |
| `✂` | Separator page will be deleted |

Clicking a trigger opens its configuration panel:

| Option | Default | Description |
|--------|---------|-------------|
| Delete the separator page | No | When enabled, the page containing the code is removed from the output. A document that consists only of the code page is discarded entirely. |
| Case-sensitive matching | Yes | When disabled, `INVOICE` also matches `invoice`. Has no effect on glob patterns. |

**Multiple triggers on the same page** — one output document is produced per matching trigger, each with its own options applied. Identical duplicate codes on the same page (the same value decoded more than once, e.g. a separator sheet scanned with the same barcode printed twice) are deduplicated and produce a single document.

#### Downloading the separator page

The **⬇ Download PDF** button inside a trigger's panel generates a printable A4 page containing that trigger's code as a QR code or Code128 barcode. Insert it between documents before scanning. This button is disabled for glob patterns (no fixed value to encode).

### Blank-page separators

Instead of printed barcode sheets, you can separate documents with a **plain blank sheet** from the paper tray — the way office copiers do. Enable it with `BLANK_PAGE_SPLIT=true`. When on, a blank page acts as a separator exactly like a barcode: it splits the batch and is always discarded (nobody wants the blank sheet in the output). It honours the global **Separator placement** (before/after). Documents produced this way carry the trigger value `blank` (so they land in `output/blank/` when *Sort into subfolders* is on).

Detection is designed for real scans, not just pristine PDFs: it measures the fraction of "ink" pixels on the page (`ink_ratio`) using a threshold **relative to the page's own average brightness**, so recycled or cream paper is handled, and it crops the page margins and ignores isolated specks so scanner edge streaks and dust don't count as content. A page is treated as blank when its `ink_ratio` falls below `BLANK_PAGE_THRESHOLD` (default `0.005`).

**Consecutive blanks are grouped**: the back side of a duplex-scanned separator (two blank pages in a row) produces a single split, not two, and every blank sheet of the run is discarded.

> **Reserved value `blank`.** You cannot create a trigger whose value is `blank` (it is rejected on save). If a real barcode happens to encode the literal text `blank` — or `no_code` — and is matched by a trigger (including a glob such as `*`), it is still split on normally, but its filename token is written as `code_blank` (resp. `code_no_code`) so it can't be confused with a blank-page separator. Real separators keep the `blank` value.

> **Calibrating the threshold.** The **Detection test panel** reports each page's `ink_ratio`, page mean, and whether it would be treated as blank at the current threshold. Drop a representative scan (including a real separator sheet and your lightest content page) to pick a threshold that cleanly separates them before enabling the feature in production. A page with very little content (e.g. only a page number) has a low `ink_ratio` and may be read as blank — raise the threshold if that is a concern for your documents.

### Options

| Option | Default | Description |
|--------|---------|-------------|
| Separator placement | Before | Whether the separator page precedes (`before`) or follows (`after`) the document it names. Combined with the per-trigger delete option, this gives four behaviours: keep-before (first page of output), delete-before (removed), keep-after (last page of output), delete-after (removed, names preceding content). |
| Sort into subfolders | No | Creates one subfolder per trigger code inside `/data/output/`. |
| Archive source file | No | Moves the source file to `/data/output/processed/` after processing. When off, the source is deleted. |
| Detailed log | No | Also shows verbose events (email polling, stabilisation waits, etc.) in the activity log. |
| Interface language | French | **FR** / **EN** buttons switch the interface language. The choice is saved immediately. |

### Configuration panels

Five expandable panels live in the Options section — click their button to open them. Only one panel can be open at a time.

#### 📁 Folders

Shows the current path of each folder (relative to `DATA_DIR`) and lets you rename them individually. Changes take effect immediately on disk. If a folder has been accidentally deleted, a **Recreate** button recreates it.

#### ✉ Email (IMAP)

Configure one or more IMAP accounts to poll for PDF attachments. Each configuration is independent:

| Field | Description |
|-------|-------------|
| Name | Display name (must be unique) |
| Host / Port | IMAP server address and port (default: 993) |
| Username / Password | Account credentials — password is stored encrypted |
| IMAP folder | Folder to monitor (default: `INBOX`) |
| Poll interval | Minutes between checks (minimum 1) |
| Filter — From | Only process emails whose sender contains this string |
| Filter — Subject | Only process emails whose subject contains this string |
| Action after download | Mark as read / Delete / Leave untouched |
| TLS mode (`use_ssl`) | **On** (IMAP4_SSL, port 993) by default. Set to **Off** for plain IMAP without TLS (IMAP4, port 143) — useful for local test servers (Greenmail, MailHog) confined to an internal network. |
| Default trigger | Applied to attachments that contain no barcode |

The **Test connection** button verifies the parameters without saving.

Each configuration tracks processed Message-IDs to avoid duplicates. An ID is forgotten once its message has not been seen in the folder for 30 days; a message that is still there is never forgotten. As a runaway guard, retrieval is blocked when 1000 IDs are stored, and a **Reset processed IDs** button appears.

**Accounts requiring an app password (Gmail, Outlook, etc.)**

Many providers no longer accept the regular account password for IMAP.

- **Gmail**: enable 2-step verification → https://myaccount.google.com/apppasswords → create an app password → use it in the Password field. Server: `imap.gmail.com`, port `993`.
- **Microsoft 365**: https://account.live.com/proofs/AppPassword — same principle.

#### 🔗 Webhook HTTP

See [Advanced — Webhook HTTP](#advanced--webhook-http) below.

#### 🔑 API access

Displays the current API key, with options to reveal it, copy it, or regenerate it. The key is auto-generated at first startup and stored in `.splitter_config.json`; it is meant for scripts and integrations (Home Assistant, n8n, …). Regenerating it immediately invalidates the old key for those clients; browser sessions are not affected. To use a fixed key instead, set the `API_KEY` environment variable — regeneration from the UI is then disabled.

The panel also lets you **change the administrator password** (current password required). Other browsers are signed out; yours stays signed in. Not shown when the account comes from `APP_USERNAME` / `APP_PASSWORD`.

See [Advanced — REST API](#advanced--rest-api) for usage.

#### 🔎 Detection test

Drop a test page (PDF) to see, page by page, every barcode/QR code found — its value, symbology, and position — and whether it matches a configured trigger. The file is **analysed only**: nothing is written to `/data/input/`, no document is produced, and statistics are untouched.

Unlike the processing pipeline, the diagnostic rasterises every page at full DPI, so it flags the classic silent failure where a code decodes at `BARCODE_DPI` but is missed by the `BARCODE_DPI_SCAN` fast scan (the page would then be skipped in production). Each result shows whether the code would be detected by the pipeline and whether it would trigger a split. For blank-page splitting, each page also reports its `ink_ratio` and whether it would be treated as a blank separator at the current threshold — use this to calibrate `BLANK_PAGE_THRESHOLD`. Backed by the `POST /api/detect` endpoint.

### Filename construction

Build the output filename by combining tokens, separated by a configurable character (`_`, `-`, `.`, or none). Drag tokens to reorder them.

| Token | Required | Description |
|-------|----------|-------------|
| Trigger | No | The detected trigger code value, or `no_code` |
| Free text | No | Any fixed string; multiple tokens allowed |
| Timestamp | No | Date/time in strftime format. Presets: **Date** (`%Y%m%d`), **Date+time** (`%Y%m%d-%H%M`) |
| Counter | **Yes** | Sequential number, 3–8 digits, global and persistent across restarts |

The counter can be reset independently via the **Reset counter** button.

**Preview** updates in real time. Click **Save format** to persist the configuration.

### PDF metadata

Every output file receives metadata:

| Field | Value |
|-------|-------|
| Title | Output filename |
| Subject | Trigger code value |
| Author | `pdf-dispatch` |
| Creation date | Processing date and time |

### Statistics

| Counter | Description |
|---------|-------------|
| Processed | Total source files processed |
| Produced | Total output documents generated |
| Errors | Total errors encountered |
| Last file | Name and timestamp of the last processed file |

**Reset statistics** resets all counters to zero (does not affect the filename counter).

### Activity log

Shows recent events: file processing, configuration changes, email polling, errors. Displayed newest-first. Use the **Detailed log** toggle to also see verbose events. The number of retained entries is controlled by `MAX_LOG_ENTRIES`.

### Special cases

| Situation | Behaviour |
|-----------|-----------|
| PDF with no trigger code | Copied to `/data/output/no_code/` |
| Corrupted or unreadable PDF | Moved to `/data/output/error/` |
| Non-PDF file dropped in the input folder | Moved to `/data/output/error/` |
| Upload (API or drag-and-drop) of a file not named `*.pdf` | Rejected at upload: listed in the response `errors[]`, nothing is written |
| Files present at startup | Processed automatically |
| File that never stabilises (zero bytes or still growing after `FILE_STABLE_TIMEOUT` s) | Moved to `/data/output/error/` with a stabilisation timeout reason |
| Separator page only + delete enabled | Discarded, warning logged |
| Multiple triggers on one page | One output document per trigger. Identical duplicate codes are deduplicated (one document per distinct code) |
| Upload exceeds `MAX_UPLOAD_MB` | Rejected with HTTP 400 before writing to disk. The `errors[]` array in the response contains the filename and the limit. |
| PDF exceeds `MAX_PAGES` | Accepted by the upload endpoint, then immediately deleted. A task is created with `status: error` and a descriptive message. The watchdog never processes it. |
| Container stopped while writing an output (e.g. OOM kill) | No partial PDF appears (outputs are written to a hidden `.part` file, then renamed); the leftover temporary file is removed at the next start |
| Webhook endpoint answers with a redirect (3xx) | Not followed; logged as a failed attempt naming the redirect target (configure the final URL) |
| Stored IMAP password cannot be decrypted (`EMAIL_SECRET` changed or missing) | Polling of that account is skipped with an explicit error in the activity log; restore the original key or enter the password again |
| Output subdirectory not writable (owner mismatch after PUID/PGID change) | Automatically removed and recreated if **empty**. If non-empty, a warning is logged with the `chown` command to run manually. |

---

## Advanced — Webhook HTTP

After every processed file, pdf-dispatch can POST a JSON payload to any URL. Configure it in the **Webhook HTTP** panel (inside Options).

| Field | Description |
|-------|-------------|
| Enable | Toggle the webhook on or off without losing other settings |
| URL | Any HTTP/HTTPS endpoint |
| Events | `All (success + errors)` / `Success only` / `Errors only` |
| HMAC-SHA256 secret | Optional. When set, every request includes `X-Signature: sha256=<hmac>` |
| Test | Sends a synchronous test payload and shows the response code |

Destination rules (see [Security](#security)):

- **Redirects are never followed.** A 3xx answer counts as a failure and names the redirect target — configure the final URL.
- With `SSRF_PROTECTION=block`, the URL must resolve to public addresses only, unless the address is listed in `SSRF_ALLOW` (e.g. `192.168.1.10:8123` for a local Home Assistant). A refused destination is reported by the Test button (HTTP 400) and in the activity log; deliveries are not retried.

### Payload

The payload is a "fat event" — the receiver needs no follow-up call to the API.

```json
{
  "event":       "file.processed",
  "timestamp":   "2025-01-15T10:30:00",
  "source_file": "batch_scan.pdf",
  "status":      "success",
  "triggers":    ["INVOICE"],
  "documents":   [
    {
      "filename": "INVOICE_000042.pdf",
      "path":     "output/INVOICE_000042.pdf"
    }
  ],
  "docs_count":  1,
  "error":       ""
}
```

`status` is `"success"` or `"error"`. On error, `error` contains a description.

When a file was uploaded via API with a [per-file config override](#per-file-configuration-override), the payload also includes:

```json
"config_override": {
  "separator_placement": "after",
  "split_values": [{"value": "FACTURE", "page_handling": "delete", "case_sensitive": true}]
}
```

### Signature verification

```js
// Node.js
const sig = crypto.createHmac('sha256', secret).update(body).digest('hex');
if (!crypto.timingSafeEqual(
  Buffer.from(`sha256=${sig}`),
  Buffer.from(req.headers['x-signature'])
)) {
  return res.status(401).send('Invalid signature');
}
```

### Delivery

Asynchronous (daemon thread) — never blocks document processing. Up to 3 attempts with exponential backoff (0 s, 2 s, 4 s). Results are logged in the activity log.

### Home Assistant example

```yaml
automation:
  trigger:
    platform: webhook
    webhook_id: pdf_dispatch
  action:
    service: notify.mobile_app
    data:
      message: >
        {{ trigger.json.docs_count }} doc(s) —
        {{ trigger.json.triggers | join(', ') }}
        from {{ trigger.json.source_file }}
```

---

## Advanced — Post-processing hook

Run an arbitrary script after every file processed by pdf-dispatch. Useful for custom notifications, file routing, DMS ingestion, or any downstream automation.

### Configuration

| Variable | Default | Description |
|----------|---------|-------------|
| `POST_PROCESS_SCRIPT` | — | Absolute path inside the container to an executable script |
| `POST_PROCESS_TIMEOUT` | `30` | Seconds before the script is killed |

The script must be executable (`chmod +x`). Its stdout and stderr are forwarded line-by-line to the activity log. A non-zero exit code logs a warning but does not affect document processing.

The script runs in its own process group: on timeout, it is killed **together with any background process it started**. It inherits the container environment — so variables you add for it (a notification token, for example) are available — **except pdf-dispatch's own secrets**: `EMAIL_SECRET`, `API_KEY` and `APP_PASSWORD` are removed before the script starts. Only the host administrator can set `POST_PROCESS_SCRIPT` (environment variable, not configurable through the API or the interface).

**docker-compose.yml setup:**

```yaml
environment:
  POST_PROCESS_SCRIPT: /data/scripts/notify.sh
volumes:
  - /your/data/path:/data
```

Place your script in `/your/data/path/scripts/` so it persists across container recreations.

### Variables available in the script

| Variable | Description |
|----------|-------------|
| `PDF_DISPATCH_STATUS` | `success` or `error` |
| `PDF_DISPATCH_SOURCE` | Original filename (basename only) |
| `PDF_DISPATCH_TRIGGERS` | Comma-separated detected trigger codes |
| `PDF_DISPATCH_OUTPUTS` | Comma-separated absolute paths of produced files |
| `PDF_DISPATCH_DOCS_COUNT` | Number of output documents produced |
| `PDF_DISPATCH_TIMESTAMP` | ISO 8601 timestamp |
| `PDF_DISPATCH_ERROR` | Error description (empty on success) |
| `PDF_DISPATCH_DATA_DIR` | Value of `DATA_DIR` |

### Examples

**Pushover notification:**
```bash
#!/bin/bash
[ "$PDF_DISPATCH_STATUS" = "success" ] || exit 0
curl -s \
  -F "token=YOUR_APP_TOKEN" \
  -F "user=YOUR_USER_KEY" \
  -F "message=[$PDF_DISPATCH_TRIGGERS] $PDF_DISPATCH_SOURCE → $PDF_DISPATCH_DOCS_COUNT doc(s)" \
  https://api.pushover.net/1/messages.json
```

**Home Assistant REST call:**
```bash
#!/bin/bash
curl -s -X POST \
  -H "Authorization: Bearer $HA_TOKEN" \
  -H "Content-Type: application/json" \
  -d "{\"source\":\"$PDF_DISPATCH_SOURCE\",\"trigger\":\"$PDF_DISPATCH_TRIGGERS\"}" \
  http://homeassistant.local:8123/api/webhook/pdf_dispatch
```

---

## Advanced — REST API

pdf-dispatch exposes a REST API covering all operations available from the web interface, plus file upload and async task tracking.

### Authentication

Every endpoint requires authentication except `/healthz`, the sign-in pages (`/login`, `/logout`, `/setup`) and the API description (`/api/openapi.json`, `/api/openapi.yaml`, `/api/docs`). Accepted credentials, checked in order:

1. **API key** (recommended for scripts and integrations): `X-API-Key: <key>` header.
   The key is auto-generated at first startup and shown in the **API access** panel. Override with the `API_KEY` environment variable.
   If `X-API-Key` is present but wrong, the request is **always rejected** — no fall-through to the other methods.

2. **Session cookie** (web interface): set when the administrator signs in. Scripts should not rely on it.

3. **HTTP Basic `Authorization` header** with the administrator account (stored or `APP_USERNAME`/`APP_PASSWORD`). Useful for clients that only support Basic auth; the server never sends a Basic challenge.

Unauthenticated requests get **HTTP 401** with a JSON body (`{"ok": false, "error": "Authentication required."}`).

### Quick start

```bash
KEY="your-api-key"
BASE="http://your-server:5880"

# Upload a PDF
curl -F "file=@invoice.pdf" -H "X-API-Key: $KEY" $BASE/api/upload

# Poll until done
curl -H "X-API-Key: $KEY" $BASE/api/tasks/<task_id>

# Download result
curl -H "X-API-Key: $KEY" "$BASE/api/file/output/INVOICE_000042.pdf" -o result.pdf

# List recent output files
curl -H "X-API-Key: $KEY" "$BASE/api/recent?n=10"

# Read current configuration
curl -H "X-API-Key: $KEY" $BASE/api/state | jq .app_config

# Update a setting
curl -X POST -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"separator_placement":"after"}' $BASE/api/config
```

### Async upload workflow

`POST /api/upload` saves the file and returns immediately with a `task_id`. Poll `GET /api/tasks/<id>` to follow the processing:

```python
import requests, time

headers = {"X-API-Key": "your-key"}
base    = "http://your-server:5880"

# Upload
r       = requests.post(f"{base}/api/upload",
                        files={"file": open("batch.pdf", "rb")},
                        headers=headers)
task_id = r.json()["saved"][0]["task_id"]

# Poll (typically 2–10 s depending on PDF size)
while True:
    task = requests.get(f"{base}/api/tasks/{task_id}", headers=headers).json()["task"]
    if task["status"] in ("success", "error"):
        break
    time.sleep(1)

# Download results
for doc in task["outputs"]:
    data = requests.get(f"{base}{doc['download_url']}", headers=headers).content
    open(doc["filename"], "wb").write(data)
```

Task states: `pending` → `processing` → `success` / `error`

### Per-file configuration override

Pass temporary configuration overrides at upload time — they apply only to the files in that request and never modify the global configuration.

```bash
curl -F "file=@batch.pdf" \
     -F 'split_values=[{"value":"FACTURE","page_handling":"delete","case_sensitive":true}]' \
     -F "separator_placement=after" \
     -F "subdirs_by_trigger=true" \
     -H "X-API-Key: $KEY" \
     http://your-server:5880/api/upload
```

| Override field | Type | Description |
|----------------|------|-------------|
| `split_values` | JSON string | Trigger list. `[]` = split on every code. |
| `separator_placement` | `"before"` \| `"after"` | Overrides global placement |
| `subdirs_by_trigger` | `"true"` \| `"false"` | Overrides subfolder routing |
| `delete_source` | `"true"` \| `"false"` | Overrides source-file handling |
| `log_verbose` | `"true"` \| `"false"` | Overrides log verbosity |

The override is echoed in the upload response (`saved[n].override`), stored in the task (`config_override`), and included in the webhook payload when active.

The `trigger` field (no-barcode fallback) and `split_values` are independent — both can be provided together.

### Key endpoints

| Method | Route | Description |
|--------|-------|-------------|
| `GET` | `/healthz` | Health check (no auth) — `200` when healthy, `503` with the failed checks otherwise. See [Monitoring](#monitoring) |
| `GET` | `/api/state` | Full state: stats, log, config, email status |
| `POST` | `/api/config` | Update any config key(s) |
| `POST` | `/api/upload` | Upload PDFs → returns `task_id` per file |
| `POST` | `/api/detect` | Analyse a PDF and report detected codes (diagnostic; nothing is processed) |
| `GET` | `/api/recent?n=20` | List recent output files with download URLs |
| `GET` | `/api/file/<path>` | Download an output file (`?download=1` forces attachment) |
| `GET` | `/api/tasks?n=20` | List recent upload tasks |
| `GET` | `/api/tasks/<id>` | Get task status |
| `GET` | `/api/separator/<idx>` | Download separator PDF for trigger at index `idx` |
| `POST` | `/api/webhook/test` | Send test payload to the configured webhook URL |
| `POST` | `/api/settings/regenerate-api-key` | Generate a new API key |
| `POST` | `/api/settings/password` | Change the administrator password (`current_password`, `new_password`) |
| `POST` | `/api/retention/run` | Run one retention cleanup cycle now (see [Automatic retention](#automatic-retention)) |
| `POST` | `/api/stats/reset` | Reset processing statistics |

### Monitoring

`GET /healthz` is public (no credential) and meant for the Docker `HEALTHCHECK` and external monitors (Uptime Kuma, Healthchecks, …). It runs real checks, not just "the web server answers":

| Check | Fails when |
|-------|------------|
| `watcher` | the watcher on the input folder has stopped |
| `input_dir` | the input folder is missing |
| `data_dir` | a file cannot be created in `DATA_DIR` (volume missing, read-only, permissions) |
| `disk` | less than `HEALTHZ_MIN_FREE_MB` (default 100) MB free in `DATA_DIR` |
| `email_poller` | an email account is enabled but the IMAP thread is dead or its loop has been silent for 30 min |
| `retention` | retention is enabled but its thread is dead |

Healthy: HTTP `200` `{"ok": true, "checks": {...}, "failed": []}`. Unhealthy: HTTP **`503`** with the failed check names in `failed`. A check that does not apply reports `disabled`. The response carries no path, version or error detail; details are written to the container log when the state changes.

Uptime Kuma: monitor type *HTTP(s)*, URL `http://<host>:5880/healthz` — an unhealthy instance answers 503, which Kuma reports as down. (With *HTTP(s) – Keyword*, use the keyword `"ok":true`, without a space: the response is compact JSON.) Do not monitor an `/api/…` route: those require authentication and answer 401.

### Full API reference

The complete API is documented in an **OpenAPI 3.1 specification** served by the application itself:

| URL | Description |
|-----|-------------|
| `/api/docs` | Swagger UI — interactive documentation (requires internet for CDN) |
| `/api/openapi.json` | Spec as JSON — import into Postman, Insomnia, etc. |
| `/api/openapi.yaml` | Same spec as YAML |

```bash
# Generate a typed Python client
npx @openapitools/openapi-generator-cli generate \
  -i http://your-server:5880/api/openapi.json \
  -g python -o ./pdf-dispatch-client
```

---

## Security

- **IMAP passwords** are encrypted (Fernet/AES) with a key derived from `EMAIL_SECRET`. They are never transmitted to the browser. The key is never written to the log. Without `EMAIL_SECRET`, storing a password is refused (fail-closed) instead of using a throwaway key; a password that can no longer be decrypted (key changed or lost) is reported as such in the activity log and by the connection test.
- **Two separate credentials**: people sign in with the **administrator account** (username + password); scripts and integrations use the **API key**. A leaked API key does not open the web interface, and regenerating it does not sign anyone out.
- **First-run setup** (same approach as Jenkins): until the administrator account exists, a one-time setup code is printed in the container log and required by the setup page, so nobody else on the network can claim a fresh instance. The code is kept in memory only and is regenerated at each start until setup is completed.
- **Administrator password** is stored as a salted **scrypt** hash (`werkzeug.security`), never in clear; minimum 8 characters. It can be changed from the interface (current password required), which signs every other browser out. `APP_USERNAME` / `APP_PASSWORD`, when set, take precedence and are never written to disk.
- **API key** is auto-generated at first startup if none is configured (stored in `.splitter_config.json`, never written to the log). Override with the `API_KEY` env var to supply it outside the config file.
- **No anonymous access**: every route except `/healthz`, `/login`, `/logout`, `/setup` and the API description requires the API key, a web-interface session, or the administrator account in a Basic header.
- **Session cookie**: signed, `HttpOnly`, `SameSite=Lax`, `Secure` with `SESSION_COOKIE_SECURE=true`. Its name is unique per instance (`pdf_dispatch_session_<id>`), so two instances on the same host — browsers ignore the port for cookies — do not sign each other out. It holds a keyed fingerprint of the current credentials — never the password — so changing the password ends every session. The signing secret is generated at first start, persisted, and never exposed by the API.
- **CSRF protection**: write requests authenticated by the session cookie must carry an `X-Requested-With` header (added by the interface), which a foreign site cannot send without a CORS preflight; otherwise they are rejected with HTTP 403. Sign-in redirects only to local paths (no open redirect).
- **Protected settings**: `api_key`, the administrator account and the session secret cannot be read or changed through `POST /api/config` / `GET /api/state` — only through their dedicated endpoints (`/setup`, `/api/settings/password`, `/api/settings/regenerate-api-key`).
- **`X-API-Key`**: if provided and invalid, the request is rejected immediately — no fall-through to the session or Basic auth.
- **Folder paths** are validated to stay within `DATA_DIR` — path traversal is blocked.
- **IMAP field validation** — `host`, `username`, and `folder` reject CRLF characters (`\r`, `\n`) to prevent IMAP injection. `port` is validated to `1–65535` and `poll_interval` must be ≥ 1.
- **`password_enc`** is never returned by any API endpoint — the encrypted field is stripped before serialisation.
- **`POST /api/config`** rejects attempts to overwrite internal-only keys (`email_configs`, `stats`, `counter`) and validates folder paths before applying.
- **Reserved trigger values** — a trigger whose value equals a reserved routing label (`no_code`, `blank`, case-insensitive) is rejected on save. Such a value would collide with the internal output routing (a real code could not be told apart from the no-code or blank-separator case). Enforced server-side in config validation; the UI also blocks it on entry.
- **Activity log** — control characters in messages posted via `/api/log` are sanitised (replaced with spaces) to prevent log injection and terminal escape sequences.
- **Webhook URL sanitisation** — `webhook_url` and `webhook_secret` are stripped of CR (`\r`) and LF (`\n`) characters on every config update to prevent HTTP header injection. A value such as `"\r\nX-Inject: bad"` is stored and delivered as `"X-Inject: bad"` (CRLF prefix removed).
- **`/api/recent?n=`** — non-integer values return HTTP 400 instead of 500.
- **Outbound connections (SSRF)** — webhook deliveries, the webhook test, the IMAP connection test and IMAP polling all go through one guard (`dispatch/netguard.py`). Webhook redirects (3xx) are **never followed**, in any mode: the response is reported as a failure naming the redirect target. With `SSRF_PROTECTION=block`, destinations are restricted to public addresses — fail-closed resolution of every IPv4/IPv6 address, private/loopback/link-local/CGNAT/reserved ranges refused, connection made to the checked address only (DNS rebinding resistant). The default is `off` because sending webhooks to a local Home Assistant or polling a LAN mail server is a common, legitimate setup. **Recommended:** `block` with the few local services you use listed in `SSRF_ALLOW` (for example `192.168.1.10:8123`) — the rest of your network stays out of reach of a misconfigured or malicious webhook URL.
- **Dependency and image scanning** — every CI run audits the Python dependencies with `pip-audit` (no advisory ignored) and scans the built image (Debian packages + installed Python libraries) with Trivy, failing on any CRITICAL or HIGH vulnerability that has a fix. The image build applies pending Debian security updates (`apt-get upgrade`), so a fix published by Debian reaches the image without waiting for a rebuilt `python:3.12-slim` base; CI passes the current date as the `APT_REFRESH` build argument, so this layer is rebuilt at least once a day instead of being reused from the build cache. The Trivy action is pinned to a commit SHA. For a reproducible deployment, pin the image by version tag (`:v1.8.1`) or digest rather than `:latest`.
- **IMAP connection** — plain (`use_ssl: false`, port 143) or SSL/TLS (`use_ssl: true`, default, port 993). Use plain only for servers on a trusted internal network (Docker, VPN). Combine with `verify_ssl: false` only for self-signed certificates on private infrastructure.
- **Resource limits** — several env vars protect against resource exhaustion:
  - `MAX_UPLOAD_MB` (default 50) and `MAX_PAGES` (default 100): reject oversized files before any rendering. A 200-page PDF at 300 DPI needs ~5 GB of RAM and can crash Docker.
  - `MAX_CONCURRENT_PROCESSING` (default 2): limits concurrent DPI renders across all input modes (file-drop, API, email). Without this cap, simultaneous uploads saturate the CPU/RAM and make the Flask API unresponsive even for lightweight requests.
  - `API_TASK_TIMEOUT` (default 120 s): moves a task to `/error/` if processing takes too long, preventing a single stuck PDF from occupying a concurrency slot indefinitely.
  - `RETENTION_DAYS_PROCESSED` / `RETENTION_DAYS_ERROR` (**disabled by default**): the memory/CPU limits above protect against exhaustion *per request*, but `output/processed/` and `output/error/` grow indefinitely and can silently fill the disk over months — a slow denial-of-service against the volume, which on a shared NAS can also starve co-located services. Set a retention in days to bound this (see [Automatic retention](#automatic-retention)). Unlike the other limits, this one is opt-in, so the disk is **not** protected until you enable it.
- **Credentials travel in clear over plain HTTP** (sign-in form, Basic headers, API key). Combine with HTTPS if exposed beyond a trusted network — for example via the Synology reverse proxy (DSM → Control Panel → Application Portal → Reverse Proxy) with a Let's Encrypt certificate.
- For SSO or multi-factor authentication, place the service behind an authentication reverse proxy (Authelia, Authentik, etc.).

### Container-level hardening

| Protection | Mechanism |
|------------|-----------|
| **No privilege escalation** | `no-new-privileges:true` — no `setuid` binary can grant extra capabilities |
| **Minimal capabilities** | `cap_drop: ALL` + five capabilities for startup only; dropped after `gosu` |
| **Unprivileged runtime** | `gosu PUID:PGID` drops from root before Flask starts — all file I/O runs as `PUID:PGID` |
| **Scratch space isolation** | `/tmp` is a `tmpfs` (in-memory, size-bounded) — rendered page images never touch the host disk |
| **Memory ceiling** | `mem_limit` + `memswap_limit` — a malicious PDF that exhausts RAM kills only this container, not the host |
| **CPU cap** | `cpus` — prevents barcode rasterisation from starving co-located services |
| **Process count cap** | `pids_limit` — bounds thread creation regardless of load |

> ℹ️ **Output files appear complete**: each document is written to a hidden temporary file (`.<name>.pdf.part`) in the target folder, then renamed into place in one step. A program watching the output folder — Paperless-ngx consume folder, a sync tool, a script — never sees a half-written PDF, and temporary files do not match `*.pdf`. Leftovers from an interrupted run are removed at the next start.

> ⚠️ **OOM kill (exit code 137)**: if a PDF exceeds the memory ceiling during
> rasterisation, Docker sends SIGKILL. The container restarts automatically
> (`restart: unless-stopped`). The file is **not** moved to `/error/` — on
> restart pdf-dispatch will attempt it again. Prevent this by setting
> `MAX_PAGES` and `MAX_UPLOAD_MB` conservatively, or by raising `MEM_LIMIT`
> to accommodate your largest expected PDFs.

> ⚠️ **`Permission denied` on output subfolder**: if the container is recreated with a different `PUID`/`PGID`, existing output subdirectories may be owned by the old UID. pdf-dispatch detects this on the next write attempt: if the directory is **empty**, it removes and recreates it automatically (a warning appears in the activity log). If it is **not empty**, it logs an error with the exact `chown -R PUID:PGID <path>` command to run on the host to restore ownership.

---

## Development

### Project structure

```
pdf-dispatch/
├── Dockerfile
├── docker-compose.yml
├── pytest.ini
├── tests/
│   ├── conftest.py              ← pytest fixtures (Flask test client, webhook receiver)
│   ├── test_api.py              ← API route tests (Flask test client, 44 tests)
│   ├── test_webhook.py          ← webhook integration tests (local HTTP receiver, 37 tests)
│   ├── test_auth.py             ← authentication matrix: setup, sign-in, sessions, CSRF, password change, API key, Basic
│   ├── test_blank_split.py      ← blank-page separators through the real pipeline (rendering stubbed)
│   ├── test_ssrf.py             ← outbound-connection guard: address policy, fail-closed DNS, rebinding, redirects, IMAP
│   ├── test_hardening.py        ← EMAIL_SECRET fail-closed, hook environment and timeout, anonymous access refused on every route
│   ├── test_health.py           ← /healthz: each check driven into its failing state (503)
│   ├── test_email_ids.py        ← IMAP Message-ID tracking: expiry, runaway guard, lifted age blocks
│   ├── test_atomic_output.py    ← outputs only appear complete (temporary file + rename)
│   ├── test_python_core.py      ← unit tests for core Python functions (86 tests)
│   ├── test_js_t_collision.py   ← detects t() key shadowing bugs in app.js
│   ├── test_i18n_keys.py        ← verifies FR/EN key consistency
│   └── test_js_functional.js    ← Node.js functional tests (no browser)
└── splitter/
    ├── app.py              ← service entry point (~120 lines); re-exports symbols for tests
    ├── openapi.yaml        ← OpenAPI 3.1 source (human-readable)
    ├── openapi.json        ← pre-built JSON version (served by /api/openapi.json)
    ├── entrypoint.sh       ← UID/GID management + app launch
    ├── requirements.txt
    ├── dispatch/           ← application package (modular architecture)
    │   ├── __init__.py     ← create_app() Application Factory
    │   ├── config.py       ← environment constants, persistent config, counter, stats
    │   ├── crypto.py       ← Fernet/AES password encryption (EMAIL_SECRET)
    │   ├── credentials.py  ← administrator account, scrypt hashing, first-run setup code
    │   ├── i18n.py         ← translation loader and t() function
    │   ├── state.py        ← in-memory shared state (locks, log, task tracking)
    │   ├── hook.py         ← post-processing hook (POST_PROCESS_SCRIPT)
    │   ├── netguard.py     ← SSRF guard for every outbound connection (webhooks, IMAP)
    │   ├── health.py       ← /healthz checks (watcher, DATA_DIR, disk, IMAP poller, retention)
    │   ├── webhook.py      ← outbound webhook (payload, HMAC, async delivery)
    │   ├── processing.py   ← full PDF pipeline (stabilisation, barcode scan, blank-page detection, split, write)
    │   ├── retention.py    ← background retention thread (deletes old processed/error files)
    │   ├── email_poller.py ← background IMAP poller (threading, deduplication, limits)
    │   ├── watcher.py      ← watchdog observer on /data/input/, startup scan
    │   └── routes/         ← Flask Blueprints (one per concern)
    │       ├── auth.py         ← before_app_request (X-API-Key, session, Basic header) + /setup, /login, /logout, /api/settings/password
    │       ├── docs.py         ← /healthz, /api/runtime, /api/openapi.*, /api/docs
    │       ├── core.py         ← /api/state, /api/config, /api/log, /api/dirs, /api/recent, /api/retention/run
    │       ├── upload.py       ← /api/upload, /api/tasks, /api/file
    │       ├── detect.py       ← /api/detect (barcode + blank-page detection diagnostic)
    │       ├── email_routes.py ← /api/email/configs, /api/email/test, /api/email/reset_ids
    │       ├── separator.py    ← /api/separator/<idx>
    │       └── webhook_routes.py ← /api/webhook/test
    ├── i18n/
    │   ├── fr.json         ← French translations
    │   ├── en.json         ← English translations (kept in key-parity with fr.json)
    │   └── check_keys.py   ← verifies key consistency between FR/EN files
    ├── templates/
    │   ├── index.html      ← single-page app HTML skeleton (rendered with Jinja2)
    │   ├── login.html      ← web-interface sign-in page (administrator account → session cookie)
    │   └── setup.html      ← first-run setup page (one-time code → administrator account)
    └── static/
        ├── css/style.css   ← theme (CSS variables, layout)
        └── js/app.js       ← all frontend logic (no build step, no dependencies)
```

### `splitter/dispatch/` — module map

`app.py` is a thin entry point (~120 lines): it calls `create_app()` and
re-exports symbols for the test suite. The application logic lives in the
`dispatch/` package:

| Module | Responsibility |
|--------|----------------|
| `__init__.py` | `create_app()` — Flask Application Factory: request-size cap, 413 handler, auth logging, Blueprint registration |
| `config.py` | Environment constants, persistent config (`load_config` / `save_config` / `get_config` / `update_config`), path helpers, trigger matching, document counter, statistics |
| `crypto.py` | Fernet/AES password encryption; `EMAIL_SECRET` → SHA-256 key derivation |
| `i18n.py` | Loads `fr.json` / `en.json`; `t(key, **kwargs)` with cascade fallback |
| `state.py` | In-memory shared state: locks, processing semaphore, activity log, async task store, per-file config overrides |
| `hook.py` | `_run_post_process_hook` — runs `POST_PROCESS_SCRIPT` after each file |
| `netguard.py` | Outbound-connection guard (SSRF): address policy, fail-closed resolution, connection to the checked address only, no redirects; guarded `urlopen` and IMAP classes |
| `webhook.py` | Payload builder, async HMAC-signed delivery with retries (through `netguard`) |
| `health.py` | `/healthz` checks: watcher alive, input folder, `DATA_DIR` writable, free disk space, IMAP poller and retention threads when enabled |
| `processing.py` | Full PDF pipeline: filename construction, folder routing, file stabilisation, two-pass barcode scan, blank-page detection, split/atomic write, metadata, separator generation, `process_file` |
| `retention.py` | Background retention thread: deletes files older than `RETENTION_DAYS_*` from `output/processed/` and `output/error/`, prunes emptied per-trigger subfolders; on-demand cycle for `/api/retention/run` |
| `email_poller.py` | Background IMAP thread: polling, filters, attachment download, Message-ID deduplication (30-day expiry), 1000-ID runaway guard |
| `watcher.py` | `watchdog.Observer` on `/data/input/`, processing thread pool, startup scan and banner |
| `credentials.py` | Administrator account (stored scrypt hash or `APP_USERNAME`/`APP_PASSWORD`), credential verification, one-time first-run setup code |
| `routes/auth.py` | `before_app_request` hook (X-API-Key, then session cookie, then Basic header; CSRF check for session writes), `/setup`, `/login`, `/logout`, `/api/settings/password` |
| `routes/docs.py` | `/healthz`, `/api/runtime`, `/api/openapi.*`, `/api/docs` |
| `routes/core.py` | `/api/state`, `/api/config`, `/api/log`, `/api/dirs/*`, `/api/recent`, `/api/retention/run`, `/api/stats/reset` |
| `routes/upload.py` | `/api/upload`, `/api/tasks`, `/api/file/<path>` |
| `routes/detect.py` | `/api/detect` — barcode + blank-page detection diagnostic (nothing is processed) |
| `routes/email_routes.py` | `/api/email/configs` CRUD, `/api/email/test`, `/api/email/reset_ids/<id>` |
| `routes/separator.py` | `/api/separator/<idx>` — printable separator PDF |
| `routes/webhook_routes.py` | `/api/webhook/test` |

### Frontend

- **`index.html`** — HTML skeleton only. Translations for the active language are injected server-side into `window.I18N`.
- **`app.js`** — all frontend logic, no external dependencies, no build step. Global state in `cfg` and `state`; rendering functions (`renderTriggers`, `renderOptions`, `renderDirs`, `renderEmailConfigs`, `renderWebhook`, `renderApiKey`, `renderTokens`, …); action functions (save, validate, upload, testWebhook, …). `t('key', {param: value})` translates via `window.I18N`.
- **`style.css`** — theme via CSS variables (`:root`). Dark mode by default.

No build step: edit source files and restart the container.

### Updating `openapi.json`

`openapi.yaml` is the source of truth (human-readable). `openapi.json` is the pre-built version served by the API. After editing the YAML, regenerate the JSON:

```bash
python3 -c "
import yaml, json
json.dump(
  yaml.safe_load(open('splitter/openapi.yaml')),
  open('splitter/openapi.json', 'w'),
  ensure_ascii=False, indent=2
)"
```

### Running tests locally

```bash
pip install pytest reportlab
pytest                    # API, webhook and authentication tests
pytest tests/test_auth.py # authentication tests only (no server needed)
pytest -v -k "webhook"    # filter by name

# Legacy test runners (output pass/fail summary)
python3 tests/test_python_core.py
node tests/test_js_functional.js
```

### CI/CD

GitHub Actions (`.github/workflows/docker-build.yml`) runs on pushes to `main` and `dev`, on `v*` tags, and on pull requests:

1. Dependency security audit (`pip-audit`)
2. Python syntax check; JS syntax check
3. i18n key consistency; `t()` collision detection
4. Python core unit tests (`test_python_core.py`), JS functional tests, and the pytest suite (API, webhook and authentication tests)
5. Docker image build (with smoke test: container starts and `/healthz` reports healthy). Pull requests build for `linux/amd64` only and do not push.
6. On push (not PRs), build and push a multi-architecture image (`linux/amd64`, `linux/arm64`) to `ghcr.io/lheriss/pdf-dispatch` with tags by ref:
   - push to `main` → `:latest` + `:<sha8>`
   - push to `dev` → `:dev` + `:<sha8>`
   - push of a `v*` tag → `:latest` + `:vX.Y.Z` + `:<sha8>`

The `:<sha8>` tag (short commit SHA) is published on every push, giving a unique immutable reference for each build. Pin production to a `:vX.Y.Z` tag for a fixed, traceable version.

