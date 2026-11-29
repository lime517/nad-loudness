# NAD M10 DIY Loudness (`nad-loudness`)

A lightweight Python + Docker daemon that adds Yamaha YPAO-style bidirectional dynamic loudness compensation to a NAD M10 (or any BluOS player with tone controls) over its local HTTP API—complete with a built-in web UI on port `8787`.

## Quick Local Test (macOS)

1. **Run locally** (web UI opens at `http://localhost:8787`):
   ```bash
   ./.venv/bin/python loudness.py
   ```
   *(Add `--dry-run` to preview changes without touching the M10.)*

2. **Probe the M10** (inspect current volume, tone controls, and ranges):
   ```bash
   ./.venv/bin/python probe.py --host <player-ip>
   ```

## Web UI Controls (`http://<host>:8787`)

* **Loudness: ON / OFF** — Pause or resume dynamic loudness compensation.
* **Set Current Vol as Neutral** — One-click sets your current listening volume as the `0 dB` neutral point.
* **Reset Tone to 0 dB** — Immediately flattens M10 Bass & Treble to `0.0 dB` and pauses loudness.
* **Curve Settings** — Tweak any quiet/loud parameter live; saved to `/data/config.json` so changes persist across restarts.

## Deploying to TrueNAS SCALE

> **Auto-Discovery:** The container uses `network_mode: host` and mDNS (`_musc._tcp.local.`) to automatically locate your BluOS player by MAC address (or pick the first BluOS player on the LAN if `BLUOS_MAC` is empty)—even if its DHCP IP changes after a router reboot.

### TrueNAS SCALE Web UI (Apps → Install via YAML)
1. In TrueNAS SCALE UI, go to **Apps → Discover Apps → (⋮) Install via YAML**.
2. Name it `nad-loudness` and paste `docker-compose.yml` (set `BLUOS_MAC` to your player's MAC if you have multiple BluOS devices, and point `/data` to a host dataset or named volume).
3. Click **Install** and open `http://<truenas-ip>:8787`!
