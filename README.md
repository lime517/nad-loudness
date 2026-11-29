<p align="center">
  <img src="icon.svg" width="88" alt="NAD M10 Loudness Icon" />
</p>

<h1 align="center">NAD M10 DIY Loudness</h1>

<p align="center">
  DIY Yamaha YPAO-style bidirectional dynamic loudness compensation for <strong>NAD M10</strong> (and other BluOS players with tone controls).
</p>

---

## How It Works

Human hearing loses bass and treble sensitivity at low volumes (ISO 226 / Fletcher-Munson equal-loudness contours) and becomes more sensitive to them at high volumes.

`nad-loudness` listens to your BluOS player over its local HTTP API using `/Status` long-polling (instant updates, zero noisy polling) and smoothly adjusts hardware **Bass** and **Treble** around your neutral listening volume:

* **Quieter than neutral** → boosts Bass and Treble (bass more than treble) so late-night listening still sounds full.
* **Louder than neutral** → gently cuts Bass and Treble so high-volume listening stays balanced instead of boomy or harsh.
* **Built-in Web UI (`:8787`)** → toggle Loudness On/Off, set your current volume as neutral in one click, reset tone to `0 dB`, or live-tune the curve (persisted to `/data/config.json`).
* **Zero hardcoded IPs** → auto-discovers your BluOS player over mDNS (`_musc._tcp.local.`), with automatic fallback to unicast mDNS when TrueNAS's `avahi-daemon` holds UDP port `5353`.

> **BluOS Headroom Note:** Enabling Tone Controls in BluOS applies a one-time `-6 dB` digital headroom reduction. This daemon keeps Tone Controls **ON** and tapers Bass/Treble to `0.0 dB` at neutral rather than toggling Tone Controls off/on, avoiding sudden volume jumps.

---

## TrueNAS SCALE Install (Copy-Paste)

1. In the TrueNAS SCALE web UI, go to **Apps → Discover Apps → (⋮) → Install via YAML**.
2. Set the App Name to **`nad-loudness`**.
3. Paste the YAML below (optionally set `BLUOS_MAC` if you have multiple BluOS players on your network; leave it empty to auto-pick the first one found):

```yaml
services:
  nad-loudness:
    image: ghcr.io/lime517/nad-loudness:latest
    pull_policy: always
    container_name: nad-loudness
    restart: unless-stopped
    network_mode: host
    volumes:
      - nad_loudness_data:/data
    environment:
      # Optional: pin to a specific BluOS player MAC (e.g. "90:56:82:00:C9:CD")
      BLUOS_MAC: ""
      # Optional: set BLUOS_HOST only if mDNS is blocked across VLANs
      BLUOS_HOST: ""
      WEB_PORT: "8787"
      CONFIG_PATH: "/data/config.json"
      # Neutral volume (dB) where Bass & Treble are 0.0 dB
      REF_VOLUME_DB: "-47.0"
      # Quiet side (below neutral): boost Bass & Treble
      MIN_VOLUME_DB: "-58.0"
      QUIET_BASS_DB: "6.0"
      QUIET_TREBLE_DB: "3.5"
      QUIET_EXPONENT: "0.75"
      # Loud side (above neutral): cut Bass & Treble
      MAX_VOLUME_DB: "-30.0"
      LOUD_BASS_DB: "-6.0"
      LOUD_TREBLE_DB: "-2.5"
      LOUD_EXPONENT: "1.0"
      DEBOUNCE_SEC: "0.4"
      AUTO_ENABLE_TONE: "true"
      LOG_LEVEL: "INFO"

volumes:
  nad_loudness_data:

x-portals:
  - host: 0.0.0.0
    name: "Web UI"
    path: /
    port: 8787
    scheme: http

x-notes: |
  # NAD M10 DIY Loudness
  Dynamic bidirectional loudness compensation for BluOS / NAD M10 players.

  - **Web UI:** Click the **Web UI** button (port `8787`) to toggle loudness, set your current volume as neutral, reset tone to `0 dB`, or live-tune the curve.
  - **Auto-Discovery:** Uses `network_mode: host` + mDNS so no static IP is required.
  - **Updates:** Configured with `pull_policy: always` — hit **Edit → Save** (or **Stop → Start**) in TrueNAS to pull the latest image from GHCR.
```

4. Click **Install**, then click the **Web UI** button (or browse to `http://<your-truenas-ip>:8787`).

### Optional: Add the Custom App Icon on TrueNAS SCALE

TrueNAS SCALE doesn't yet support an `x-icon` key in Compose YAML, so you can attach the icon in one step via **System → Shell**:

```bash
sudo nano /mnt/.ix-apps/app_configs/nad-loudness/metadata.yaml
```

Add (or update) `icon:` under `metadata:`:

```yaml
  icon: https://raw.githubusercontent.com/lime517/nad-loudness/main/icon.svg
```

Save (`Ctrl+O`, `Enter`, `Ctrl+X`) and hard-refresh the TrueNAS Apps page (`Cmd+Shift+R` / `Ctrl+Shift+R`).

---

## Standard Docker Compose

```bash
docker compose up -d
```

Then open **`http://<host-ip>:8787`**.

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `BLUOS_MAC` | `""` | Optional MAC filter for mDNS auto-discovery (empty = first BluOS player found) |
| `BLUOS_HOST` | `""` | Optional static IP/hostname (only needed if mDNS is blocked across VLANs) |
| `BLUOS_PORT` | `11000` | BluOS HTTP API port |
| `WEB_PORT` | `8787` | Built-in Web UI port (`0` disables the web UI) |
| `CONFIG_PATH` | `/data/config.json` | File where Web UI curve overrides are persisted |
| `REF_VOLUME_DB` | `-47.0` | Neutral listening volume (dB) where Bass & Treble are `0.0 dB` |
| `MIN_VOLUME_DB` | `-58.0` | Quiet volume (dB) at/below which boost hits max |
| `QUIET_BASS_DB` | `6.0` | Max bass boost when quiet (dB) |
| `QUIET_TREBLE_DB` | `3.5` | Max treble boost when quiet (dB) |
| `QUIET_EXPONENT` | `0.75` | Quiet curve shape (`< 1.0` ramps boost in faster right below neutral) |
| `MAX_VOLUME_DB` | `-30.0` | Loud volume (dB) at/above which cut hits max |
| `LOUD_BASS_DB` | `-6.0` | Max bass cut when loud (dB) |
| `LOUD_TREBLE_DB` | `-2.5` | Max treble cut when loud (dB) |
| `LOUD_EXPONENT` | `1.0` | Loud curve shape (`1.0` = linear) |
| `DEBOUNCE_SEC` | `0.4` | Delay after last volume change before writing DSP tone controls |
| `AUTO_ENABLE_TONE` | `false` (`true` in Compose) | Automatically turn Tone Controls ON at startup |
| `DRY_RUN` | `false` | Log target adjustments without modifying player settings |

---

## Local Development & Testing

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt

# Discover BluOS player over mDNS
./.venv/bin/python discover.py

# Probe status & tone ranges (add --test-nudge to check DSP smoothness)
./.venv/bin/python probe.py --host <player-ip>

# Run locally (Web UI at http://localhost:8787; add --dry-run to preview)
./.venv/bin/python loudness.py
```
