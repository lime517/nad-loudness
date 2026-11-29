"""Lightweight aiohttp web UI and JSON API for NAD M10 DIY Loudness."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from aiohttp import web

ICON_PATH = Path(__file__).resolve().parent / "icon.svg"

if TYPE_CHECKING:
    from loudness import LoudnessController

HTML_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>NAD M10 Loudness</title>
<link rel="icon" type="image/svg+xml" href="/icon.svg">
<style>
  :root {
    --bg: #0f1115; --card: #181c23; --border: #272d38;
    --text: #e6ebf2; --muted: #8b95a7; --accent: #4da3ff;
    --ok: #34d399; --warn: #fbbf24; --danger: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: var(--bg); color: var(--text); max-width: 680px; margin-inline: auto;
  }
  header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; }
  h1 { font-size: 1.25rem; margin: 0; }
  .pill { font-size: 0.78rem; padding: 4px 10px; border-radius: 999px; background: var(--card); border: 1px solid var(--border); }
  .pill.ok { color: var(--ok); border-color: rgba(52,211,153,.35); }
  .pill.err { color: var(--danger); border-color: rgba(248,113,113,.35); }
  .card {
    background: var(--card); border: 1px solid var(--border); border-radius: 12px;
    padding: 16px; margin-bottom: 14px;
  }
  .stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; text-align: center; }
  .stat-label { font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  .stat-val { font-size: 1.45rem; font-weight: 600; margin-top: 4px; }
  .stat-sub { font-size: 0.8rem; color: var(--muted); }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; }
  button {
    cursor: pointer; border: 1px solid var(--border); background: #222834; color: var(--text);
    padding: 10px 14px; border-radius: 8px; font-size: 0.9rem; font-weight: 500; flex: 1;
  }
  button:hover { background: #2b3240; }
  button.primary { background: var(--accent); color: #08101c; border-color: transparent; font-weight: 600; }
  button.primary:hover { filter: brightness(1.08); }
  button.on { background: rgba(52,211,153,.18); color: var(--ok); border-color: rgba(52,211,153,.4); }
  button.off { background: rgba(248,113,113,.15); color: var(--danger); border-color: rgba(248,113,113,.35); }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  @media (max-width: 520px) { .grid { grid-template-columns: 1fr; } }
  label { display: block; font-size: 0.8rem; color: var(--muted); margin-bottom: 4px; }
  input[type="number"] {
    width: 100%; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--border);
    background: var(--bg); color: var(--text); font-size: 0.95rem;
  }
  h2 { font-size: 0.95rem; margin: 0 0 12px 0; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; }
  table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
  th, td { text-align: right; padding: 5px 8px; border-bottom: 1px solid var(--border); }
  th:first-child, td:first-child { text-align: left; }
  tr.neutral { color: var(--accent); font-weight: 600; }
  .toast { font-size: 0.85rem; color: var(--ok); min-height: 1.2em; margin-top: 8px; text-align: center; }
</style>
</head>
<body>
  <header>
    <h1>NAD M10 Loudness</h1>
    <span id="conn" class="pill">Connecting...</span>
  </header>

  <div class="card">
    <div class="stats">
      <div>
        <div class="stat-label">Volume</div>
        <div class="stat-val" id="volDb">--</div>
        <div class="stat-sub" id="volPct">--%</div>
      </div>
      <div>
        <div class="stat-label">Bass</div>
        <div class="stat-val" id="bass">--</div>
        <div class="stat-sub">dB</div>
      </div>
      <div>
        <div class="stat-label">Treble</div>
        <div class="stat-val" id="treble">--</div>
        <div class="stat-sub">dB</div>
      </div>
    </div>
  </div>

  <div class="card">
    <div class="actions">
      <button id="toggleBtn" onclick="toggleEnabled()">Loading...</button>
      <button onclick="setNeutralHere()">Set Current Vol as Neutral</button>
      <button onclick="resetTone()">Reset Tone to 0 dB</button>
    </div>
    <div id="toast" class="toast"></div>
  </div>

  <div class="card">
    <h2>Curve Settings</h2>
    <div class="grid">
      <div><label>Neutral Volume (dB)</label><input id="ref_volume_db" type="number" step="0.5"></div>
      <div><label>Debounce (sec)</label><input id="debounce_sec" type="number" step="0.1" min="0"></div>
      <div><label>Quiet Min Volume (dB)</label><input id="min_volume_db" type="number" step="1"></div>
      <div><label>Quiet Exponent (&lt;1 = faster)</label><input id="quiet_exponent" type="number" step="0.05" min="0.2"></div>
      <div><label>Quiet Max Bass (dB)</label><input id="quiet_bass_db" type="number" step="0.5" min="-6" max="6"></div>
      <div><label>Quiet Max Treble (dB)</label><input id="quiet_treble_db" type="number" step="0.5" min="-6" max="6"></div>
      <div><label>Loud Max Volume (dB)</label><input id="max_volume_db" type="number" step="1"></div>
      <div><label>Loud Exponent</label><input id="loud_exponent" type="number" step="0.05" min="0.2"></div>
      <div><label>Loud Max Bass (dB)</label><input id="loud_bass_db" type="number" step="0.5" min="-6" max="6"></div>
      <div><label>Loud Max Treble (dB)</label><input id="loud_treble_db" type="number" step="0.5" min="-6" max="6"></div>
    </div>
    <div class="actions" style="margin-top: 14px;">
      <button class="primary" onclick="saveConfig()">Apply &amp; Save</button>
      <button onclick="resetConfig()">Reset Defaults</button>
    </div>
  </div>

  <div class="card">
    <h2>Active Curve Preview</h2>
    <table>
      <thead><tr><th>Volume</th><th>Bass</th><th>Treble</th></tr></thead>
      <tbody id="curveBody"></tbody>
    </table>
  </div>

<script>
const FIELDS = [
  "ref_volume_db", "debounce_sec",
  "min_volume_db", "quiet_exponent", "quiet_bass_db", "quiet_treble_db",
  "max_volume_db", "loud_exponent", "loud_bass_db", "loud_treble_db"
];
let loadedForm = false;
let lastState = null;

function fmtDb(v) {
  if (v === null || v === undefined) return "--";
  return (v > 0 ? "+" : "") + Number(v).toFixed(1);
}
function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  setTimeout(() => { if (el.textContent === msg) el.textContent = ""; }, 3000);
}

async function refresh(forceForm = false) {
  try {
    const res = await fetch("/api/state");
    const s = await res.json();
    lastState = s;

    const conn = document.getElementById("conn");
    conn.textContent = s.connected ? `${s.player_name} (${s.host})` : "Disconnected";
    conn.className = "pill " + (s.connected ? "ok" : "err");

    document.getElementById("volDb").textContent = s.volume_db !== null ? `${s.volume_db.toFixed(1)} dB` : "--";
    document.getElementById("volPct").textContent = s.mute ? "MUTED" : (s.volume_pct !== null ? `${s.volume_pct}%` : "--%");
    document.getElementById("bass").textContent = fmtDb(s.applied_bass);
    document.getElementById("treble").textContent = fmtDb(s.applied_treble);

    const btn = document.getElementById("toggleBtn");
    btn.textContent = s.enabled ? "Loudness: ON" : "Loudness: OFF";
    btn.className = s.enabled ? "on" : "off";

    if (!loadedForm || forceForm) {
      for (const f of FIELDS) {
        document.getElementById(f).value = s.config[f];
      }
      loadedForm = true;
    }

    const tbody = document.getElementById("curveBody");
    tbody.innerHTML = s.curve_preview.map(p =>
      `<tr class="${p.is_neutral ? 'neutral' : ''}">
        <td>${p.volume_db.toFixed(1)} dB${p.is_neutral ? ' (neutral)' : ''}</td>
        <td>${fmtDb(p.bass)} dB</td>
        <td>${fmtDb(p.treble)} dB</td>
      </tr>`
    ).join("");
  } catch (e) {
    const conn = document.getElementById("conn");
    conn.textContent = "UI Offline";
    conn.className = "pill err";
  }
}

async function toggleEnabled() {
  const next = !(lastState && lastState.enabled);
  await fetch("/api/toggle", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({enabled: next})
  });
  showToast(next ? "Loudness enabled" : "Loudness paused");
  await refresh();
}

async function resetTone() {
  await fetch("/api/reset-tone", {method: "POST"});
  showToast("Tone reset to 0.0 dB (loudness paused)");
  await refresh();
}

async function setNeutralHere() {
  if (!lastState || lastState.volume_db === null) return;
  document.getElementById("ref_volume_db").value = lastState.volume_db;
  await saveConfig();
}

async function saveConfig() {
  const payload = {};
  for (const f of FIELDS) {
    payload[f] = parseFloat(document.getElementById(f).value);
  }
  const res = await fetch("/api/config", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload)
  });
  if (res.ok) {
    showToast("Saved & applied!");
    await refresh(true);
  } else {
    showToast("Error saving config");
  }
}

async function resetConfig() {
  await fetch("/api/config/reset", {method: "POST"});
  showToast("Reset to defaults");
  await refresh(true);
}

refresh();
setInterval(() => refresh(false), 2000);
</script>
</body>
</html>
"""


def create_web_app(controller: LoudnessController) -> web.Application:
    app = web.Application()

    async def handle_index(_request: web.Request) -> web.Response:
        return web.Response(text=HTML_PAGE, content_type="text/html")

    async def handle_icon(_request: web.Request) -> web.Response:
        if ICON_PATH.exists():
            return web.Response(text=ICON_PATH.read_text(encoding="utf-8"), content_type="image/svg+xml")
        raise web.HTTPNotFound()

    async def handle_state(_request: web.Request) -> web.Response:
        return web.json_response(controller.get_state_dict())

    async def handle_toggle(request: web.Request) -> web.Response:
        data = await request.json()
        enabled = bool(data.get("enabled", True))
        await controller.set_enabled(enabled)
        return web.json_response({"enabled": controller.enabled})

    async def handle_reset_tone(_request: web.Request) -> web.Response:
        await controller.reset_tone_to_flat()
        return web.json_response({"ok": True})

    async def handle_update_config(request: web.Request) -> web.Response:
        data = await request.json()
        await controller.update_curve_config(data)
        return web.json_response(controller.get_state_dict())

    async def handle_reset_config(_request: web.Request) -> web.Response:
        await controller.reset_curve_config()
        return web.json_response(controller.get_state_dict())

    app.router.add_get("/", handle_index)
    app.router.add_get("/icon.svg", handle_icon)
    app.router.add_get("/api/state", handle_state)
    app.router.add_post("/api/toggle", handle_toggle)
    app.router.add_post("/api/reset-tone", handle_reset_tone)
    app.router.add_post("/api/config", handle_update_config)
    app.router.add_post("/api/config/reset", handle_reset_config)
    return app
