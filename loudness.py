#!/usr/bin/env python3
"""DIY Yamaha YPAO-style dynamic loudness compensator for NAD M10 (BluOS).

Listens for volume changes via BluOS /Status long-polling, debounces rapid
changes, and smoothly adjusts Bass and Treble tone controls based on a
bidirectional Fletcher-Munson-inspired curve around a neutral listening volume.
Includes a lightweight built-in web UI for toggling, resetting, and live tuning.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from aiohttp import web
from pyblu import Player
from pyblu.errors import PlayerUnreachableError

from discover import discover_bluos_player
from webui import create_web_app

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)-5s %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("nad-loudness")

TUNABLE_FIELDS = {
    "ref_volume_db",
    "min_volume_db",
    "quiet_bass_db",
    "quiet_treble_db",
    "quiet_exponent",
    "max_volume_db",
    "loud_bass_db",
    "loud_treble_db",
    "loud_exponent",
    "base_bass_db",
    "base_treble_db",
    "debounce_sec",
}


@dataclass
class Config:
    # Optional static IP/hostname. Leave empty to auto-discover via mDNS.
    host: str = os.getenv("BLUOS_HOST", "")
    port: int = int(os.getenv("BLUOS_PORT", "11000"))
    # Optional MAC filter (e.g. 90:56:82:00:C9:CD). Leave empty to pick first BluOS player found.
    mac: str = os.getenv("BLUOS_MAC", "")

    # Neutral listening volume in dB (0 dB bass, 0 dB treble).
    ref_volume_db: float = float(os.getenv("REF_VOLUME_DB", "-47.0"))

    # Quiet side: volume_db < ref_volume_db -> boost bass & treble up to these values.
    min_volume_db: float = float(os.getenv("MIN_VOLUME_DB", "-58.0"))
    quiet_bass_db: float = float(os.getenv("QUIET_BASS_DB", "6.0"))
    quiet_treble_db: float = float(os.getenv("QUIET_TREBLE_DB", "3.5"))
    # < 1.0 ramps boost in faster right below neutral; 1.0 = linear
    quiet_exponent: float = float(os.getenv("QUIET_EXPONENT", "0.75"))

    # Loud side: volume_db > ref_volume_db -> cut bass & treble down to these values.
    max_volume_db: float = float(os.getenv("MAX_VOLUME_DB", "-30.0"))
    loud_bass_db: float = float(os.getenv("LOUD_BASS_DB", "-6.0"))
    loud_treble_db: float = float(os.getenv("LOUD_TREBLE_DB", "-2.5"))
    loud_exponent: float = float(os.getenv("LOUD_EXPONENT", "1.0"))

    # Optional static offsets (if you prefer a slightly warmer/brighter baseline)
    base_bass_db: float = float(os.getenv("BASE_BASS_DB", "0.0"))
    base_treble_db: float = float(os.getenv("BASE_TREBLE_DB", "0.0"))

    # Wait this long after the last volume change before writing DSP tone values.
    debounce_sec: float = float(os.getenv("DEBOUNCE_SEC", "0.4"))

    # BluOS long-poll timeout (seconds). Must be < request_timeout.
    poll_timeout: int = int(os.getenv("POLL_TIMEOUT", "30"))

    # If true, automatically turn Tone Controls ON at startup (never turns them off,
    # avoiding BluOS's 6 dB headroom jump). If false, only adjusts when already ON.
    auto_enable_tone: bool = os.getenv("AUTO_ENABLE_TONE", "false").lower() in ("1", "true", "yes")

    # If true, log calculated targets without modifying M10 tone settings.
    dry_run: bool = os.getenv("DRY_RUN", "false").lower() in ("1", "true", "yes")

    # Built-in web UI bind host & port (set WEB_PORT=0 to disable).
    web_host: str = os.getenv("WEB_HOST", "0.0.0.0")
    web_port: int = int(os.getenv("WEB_PORT", "8787"))

    # Path for persisting web UI curve overrides.
    config_path: str = os.getenv("CONFIG_PATH", "/data/config.json")


def quantize(value: float, minimum: float, maximum: float, step: float) -> float:
    clamped = max(minimum, min(maximum, value))
    if step <= 0:
        return round(clamped, 2)
    return round(round(clamped / step) * step, 4)


def compute_targets(
    volume_db: float,
    cfg: Config,
    bass_bounds: tuple[float, float, float],
    treble_bounds: tuple[float, float, float],
) -> tuple[float, float]:
    """Map current volume_db -> (target_bass_db, target_treble_db).

    Bidirectional around cfg.ref_volume_db:
      - Quieter than ref -> boost toward (quiet_bass_db, quiet_treble_db)
      - Louder than ref  -> cut toward (loud_bass_db, loud_treble_db)
    """
    if volume_db < cfg.ref_volume_db:
        span = cfg.ref_volume_db - cfg.min_volume_db
        raw = (cfg.ref_volume_db - volume_db) / span if span > 0 else 0.0
        factor = max(0.0, min(1.0, raw)) ** cfg.quiet_exponent
        bass_delta = factor * cfg.quiet_bass_db
        treble_delta = factor * cfg.quiet_treble_db
    elif volume_db > cfg.ref_volume_db:
        span = cfg.max_volume_db - cfg.ref_volume_db
        raw = (volume_db - cfg.ref_volume_db) / span if span > 0 else 0.0
        factor = max(0.0, min(1.0, raw)) ** cfg.loud_exponent
        bass_delta = factor * cfg.loud_bass_db
        treble_delta = factor * cfg.loud_treble_db
    else:
        bass_delta = 0.0
        treble_delta = 0.0

    target_bass = quantize(cfg.base_bass_db + bass_delta, *bass_bounds)
    target_treble = quantize(cfg.base_treble_db + treble_delta, *treble_bounds)
    return target_bass, target_treble


class LoudnessController:
    def __init__(self, cfg: Config) -> None:
        self._defaults = Config(**asdict(cfg))
        self.cfg = cfg
        self.enabled: bool = True
        self.connected: bool = False
        self.player_name: str = "M10"
        self.active_host: str = cfg.host
        self.active_port: int = cfg.port
        self.volume_db: float | None = None
        self.volume_pct: int | None = None
        self.mute: bool = False

        self._stop = asyncio.Event()
        self._pending_task: asyncio.Task[None] | None = None
        self._player: Player | None = None
        self._write_lock = asyncio.Lock()
        self._last_applied: tuple[float, float] | None = None
        self._bass_bounds: tuple[float, float, float] = (-6.0, 6.0, 0.5)
        self._treble_bounds: tuple[float, float, float] = (-6.0, 6.0, 0.5)

        self._load_persisted_config()

    def _resolve_config_file(self) -> Path:
        path = Path(self.cfg.config_path)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            # Fallback to local directory when running outside Docker without /data
            return Path(__file__).resolve().parent / "config.json"

    def _load_persisted_config(self) -> None:
        path = self._resolve_config_file()
        if not path.exists():
            return
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for key, val in saved.items():
                if key in TUNABLE_FIELDS and isinstance(val, (int, float)):
                    setattr(self.cfg, key, float(val))
            if "enabled" in saved and isinstance(saved["enabled"], bool):
                self.enabled = saved["enabled"]
            log.info("Loaded saved settings from %s", path)
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not load %s: %s", path, exc)

    def _save_persisted_config(self) -> None:
        path = self._resolve_config_file()
        payload: dict[str, Any] = {k: getattr(self.cfg, k) for k in TUNABLE_FIELDS}
        payload["enabled"] = self.enabled
        try:
            path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            log.warning("Could not save settings to %s: %s", path, exc)

    def stop(self) -> None:
        self._stop.set()
        if self._pending_task and not self._pending_task.done():
            self._pending_task.cancel()

    def get_state_dict(self) -> dict[str, Any]:
        # Build 7 preview points across the active curve
        q_mid = round((self.cfg.min_volume_db + self.cfg.ref_volume_db) / 2.0, 1)
        q_near = round(self.cfg.ref_volume_db - (self.cfg.ref_volume_db - self.cfg.min_volume_db) * 0.25, 1)
        l_mid = round((self.cfg.ref_volume_db + self.cfg.max_volume_db) / 2.0, 1)
        sample_vols = sorted(
            {self.cfg.min_volume_db, q_mid, q_near, self.cfg.ref_volume_db, l_mid, self.cfg.max_volume_db}
        )
        preview = []
        for v in sample_vols:
            b, t = compute_targets(v, self.cfg, self._bass_bounds, self._treble_bounds)
            preview.append(
                {
                    "volume_db": v,
                    "bass": b,
                    "treble": t,
                    "is_neutral": abs(v - self.cfg.ref_volume_db) < 0.01,
                }
            )

        return {
            "connected": self.connected,
            "player_name": self.player_name,
            "host": self.active_host or self.cfg.mac or "discovering...",
            "enabled": self.enabled,
            "dry_run": self.cfg.dry_run,
            "volume_db": self.volume_db,
            "volume_pct": self.volume_pct,
            "mute": self.mute,
            "applied_bass": self._last_applied[0] if self._last_applied else None,
            "applied_treble": self._last_applied[1] if self._last_applied else None,
            "config": {k: getattr(self.cfg, k) for k in TUNABLE_FIELDS},
            "curve_preview": preview,
        }

    async def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._save_persisted_config()
        log.info("Loudness compensation %s via UI", "ENABLED" if enabled else "PAUSED")
        if enabled and self._player and self.volume_db is not None and not self.mute:
            await self._apply_tone_for_volume(self._player, self.volume_db, self.volume_pct or 0, force=True)

    async def reset_tone_to_flat(self) -> None:
        self.enabled = False
        self._save_persisted_config()
        if not self._player or self.cfg.dry_run:
            self._last_applied = (0.0, 0.0)
            log.info("Reset tone to 0.0 / 0.0 dB (dry_run or disconnected)")
            return
        async with self._write_lock:
            await self._player.settings.bass.set(0.0)
            await self._player.settings.treble.set(0.0)
            self._last_applied = (0.0, 0.0)
        log.info("Reset M10 tone controls to bass=0.0 dB, treble=0.0 dB (loudness paused)")

    async def update_curve_config(self, updates: dict[str, Any]) -> None:
        for key, val in updates.items():
            if key in TUNABLE_FIELDS and isinstance(val, (int, float)):
                setattr(self.cfg, key, float(val))
        self._save_persisted_config()
        log.info("Updated curve config via UI: neutral=%.1f dB", self.cfg.ref_volume_db)
        if self.enabled and self._player and self.volume_db is not None and not self.mute:
            await self._apply_tone_for_volume(self._player, self.volume_db, self.volume_pct or 0, force=True)

    async def reset_curve_config(self) -> None:
        for key in TUNABLE_FIELDS:
            setattr(self.cfg, key, getattr(self._defaults, key))
        self._save_persisted_config()
        log.info("Reset curve config to defaults via UI")
        if self.enabled and self._player and self.volume_db is not None and not self.mute:
            await self._apply_tone_for_volume(self._player, self.volume_db, self.volume_pct or 0, force=True)

    async def _init_player(self, player: Player) -> None:
        sync = await player.sync_status()
        self.player_name = sync.name
        self.connected = True
        log.info("Connected to %s (%s:%d)", sync.name, self.active_host, self.active_port)

        bass_range = await player.settings.bass.range()
        treble_range = await player.settings.treble.range()
        if bass_range:
            self._bass_bounds = (
                bass_range.minimum,
                bass_range.maximum,
                bass_range.step or 0.5,
            )
        if treble_range:
            self._treble_bounds = (
                treble_range.minimum,
                treble_range.maximum,
                treble_range.step or 0.5,
            )

        tone_on = await player.settings.tone_controls.get()
        cur_bass = await player.settings.bass.get()
        cur_treble = await player.settings.treble.get()
        log.info(
            "Tone controls=%s | current bass=%s dB %s | treble=%s dB %s",
            tone_on,
            cur_bass,
            self._bass_bounds,
            cur_treble,
            self._treble_bounds,
        )

        if cur_bass is not None and cur_treble is not None:
            self._last_applied = (cur_bass, cur_treble)

        if tone_on is False:
            if self.cfg.auto_enable_tone and not self.cfg.dry_run:
                log.info("AUTO_ENABLE_TONE=true: enabling Tone Controls on %s", sync.name)
                await player.settings.tone_controls.set(True)
            else:
                log.warning(
                    "Tone Controls are currently OFF on %s. Enable them in the BluOS app "
                    "(or set AUTO_ENABLE_TONE=true) for loudness adjustments to be audible.",
                    sync.name,
                )

    async def _apply_tone_for_volume(
        self, player: Player, volume_db: float, volume_pct: int, force: bool = False
    ) -> None:
        if not self.enabled:
            return

        target_bass, target_treble = compute_targets(
            volume_db, self.cfg, self._bass_bounds, self._treble_bounds
        )
        if not force and self._last_applied == (target_bass, target_treble):
            log.debug(
                "Vol %d%% (%.1f dB) -> unchanged (bass=%.1f, treble=%.1f)",
                volume_pct,
                volume_db,
                target_bass,
                target_treble,
            )
            return

        if self.cfg.dry_run:
            log.info(
                "[DRY RUN] Vol %d%% (%.1f dB) -> would set bass=%+.1f dB, treble=%+.1f dB",
                volume_pct,
                volume_db,
                target_bass,
                target_treble,
            )
            self._last_applied = (target_bass, target_treble)
            return

        async with self._write_lock:
            tone_on = await player.settings.tone_controls.get()
            if tone_on is False:
                log.debug("Tone controls are OFF; skipping update.")
                return

            prev_bass, prev_treble = self._last_applied or (None, None)
            if force or prev_bass != target_bass:
                await player.settings.bass.set(target_bass)
            if force or prev_treble != target_treble:
                await player.settings.treble.set(target_treble)

            self._last_applied = (target_bass, target_treble)
            log.info(
                "Vol %d%% (%.1f dB) -> bass=%+.1f dB, treble=%+.1f dB",
                volume_pct,
                volume_db,
                target_bass,
                target_treble,
            )

    async def _apply_after_debounce(self, player: Player, volume_db: float, volume_pct: int) -> None:
        try:
            await asyncio.sleep(self.cfg.debounce_sec)
        except asyncio.CancelledError:
            return
        await self._apply_tone_for_volume(player, volume_db, volume_pct)

    def _schedule_update(self, player: Player, volume_db: float, volume_pct: int) -> None:
        if self._pending_task and not self._pending_task.done():
            self._pending_task.cancel()
        self._pending_task = asyncio.create_task(
            self._apply_after_debounce(player, volume_db, volume_pct)
        )

    async def _resolve_target(self) -> tuple[str, int] | None:
        if self.active_host:
            return self.active_host, self.active_port
        log.info("Discovering BluOS player via mDNS (mac=%s)...", self.cfg.mac or "any")
        try:
            found = await discover_bluos_player(target_mac=self.cfg.mac or None, timeout=6.0)
        except Exception as exc:  # noqa: BLE001
            log.warning("mDNS discovery failed (%s).", exc)
            return None
        if found:
            self.active_host = found.host
            self.active_port = found.port
            self.player_name = found.name
            log.info("Discovered %s at %s:%d (mac=%s)", found.name, found.host, found.port, found.mac)
            return found.host, found.port
        log.warning("mDNS discovery did not find BluOS player (mac=%s).", self.cfg.mac or "any")
        return None

    async def run(self) -> None:
        log.info(
            "Starting DIY Loudness | host=%s mac=%s | neutral=%.1f dB | "
            "quiet(<=%.1f dB, exp=%.2f): bass=%+.1f, treble=%+.1f | "
            "loud(>=%.1f dB, exp=%.2f): bass=%+.1f, treble=%+.1f | debounce=%.2fs | dry_run=%s",
            self.cfg.host or "auto",
            self.cfg.mac or "any",
            self.cfg.ref_volume_db,
            self.cfg.min_volume_db,
            self.cfg.quiet_exponent,
            self.cfg.quiet_bass_db,
            self.cfg.quiet_treble_db,
            self.cfg.max_volume_db,
            self.cfg.loud_exponent,
            self.cfg.loud_bass_db,
            self.cfg.loud_treble_db,
            self.cfg.debounce_sec,
            self.cfg.dry_run,
        )

        backoff = 2.0
        while not self._stop.is_set():
            target = await self._resolve_target()
            if target is None:
                try:
                    await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                except TimeoutError:
                    pass
                backoff = min(backoff * 2.0, 30.0)
                continue

            host, port = target
            try:
                async with Player(host, port=port, default_timeout=10.0) as player:
                    self._player = player
                    await self._init_player(player)
                    backoff = 2.0

                    etag: str | None = None
                    last_vol_db: float | None = None

                    while not self._stop.is_set():
                        if etag is None:
                            status = await player.status(timeout=10.0)
                        else:
                            status = await player.status(
                                etag=etag,
                                poll_timeout=self.cfg.poll_timeout,
                                timeout=self.cfg.poll_timeout + 15.0,
                            )
                        etag = status.etag
                        self.volume_db = status.volume_db
                        self.volume_pct = status.volume
                        self.mute = status.mute

                        if status.mute:
                            log.debug("Player is muted; holding tone controls.")
                            continue

                        if last_vol_db != status.volume_db:
                            last_vol_db = status.volume_db
                            if self.enabled:
                                self._schedule_update(player, status.volume_db, status.volume)

            except PlayerUnreachableError as exc:
                self.connected = False
                self._player = None
                log.warning("Player unreachable at %s:%d (%s). Retrying in %.0fs...", host, port, exc, backoff)
                # Clear cached IP if we have a MAC so next retry re-discovers via mDNS
                if self.cfg.mac and not self.cfg.host:
                    self.active_host = ""
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                self.connected = False
                self._player = None
                log.exception("Unexpected error (%s). Retrying in %.0fs...", exc, backoff)

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
            except TimeoutError:
                pass
            backoff = min(backoff * 2.0, 30.0)

        self.connected = False
        self._player = None
        log.info("Shutting down cleanly.")


def parse_args() -> Config:
    parser = argparse.ArgumentParser(description="DIY Loudness Compensator for NAD M10 (BluOS).")
    parser.add_argument("--host", default=os.getenv("BLUOS_HOST", ""))
    parser.add_argument("--mac", default=os.getenv("BLUOS_MAC", ""))
    parser.add_argument("--port", type=int, default=int(os.getenv("BLUOS_PORT", "11000")))
    parser.add_argument("--web-port", type=int, default=int(os.getenv("WEB_PORT", "8787")))
    parser.add_argument("--dry-run", action="store_true", default=Config.dry_run)
    parser.add_argument("--auto-enable-tone", action="store_true", default=Config.auto_enable_tone)
    args = parser.parse_args()
    return Config(
        host=args.host,
        mac=args.mac,
        port=args.port,
        web_port=args.web_port,
        dry_run=args.dry_run,
        auto_enable_tone=args.auto_enable_tone,
    )


async def _main() -> None:
    cfg = parse_args()
    controller = LoudnessController(cfg)

    runner: web.AppRunner | None = None
    if cfg.web_port > 0:
        app = create_web_app(controller)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        site = web.TCPSite(runner, cfg.web_host, cfg.web_port)
        await site.start()
        log.info("Web UI listening on http://%s:%d", cfg.web_host, cfg.web_port)

    run_task = asyncio.create_task(controller.run())

    def _handle_signal() -> None:
        controller.stop()
        run_task.cancel()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, _handle_signal)

    try:
        await run_task
    except asyncio.CancelledError:
        pass
    finally:
        if runner is not None:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(_main())
