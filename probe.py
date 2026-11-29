#!/usr/bin/env python3
"""Quick probe script to inspect NAD M10 BluOS status and tone control capabilities."""

import argparse
import asyncio
import os
import sys

from pyblu import Player


async def probe(host: str, port: int, test_nudge: bool) -> None:
    print(f"Connecting to BluOS player at {host}:{port} ...")
    async with Player(host, port=port, default_timeout=5.0) as player:
        sync = await player.sync_status()
        status = await player.status()

        print("\n=== Player ===")
        print(f"Name:       {sync.name}")
        print(f"MAC:        {sync.mac}")
        print(f"State:      {status.state}")
        print(f"Input:      {status.input_id} (service={status.service})")
        print(f"Volume:     {status.volume}% ({status.volume_db} dB)")
        print(f"Muted:      {status.mute}")
        print(f"ETag:       {status.etag}")

        print("\n=== Tone Controls ===")
        tone_on = await player.settings.tone_controls.get()
        bass = await player.settings.bass.get()
        bass_range = await player.settings.bass.range()
        treble = await player.settings.treble.get()
        treble_range = await player.settings.treble.range()

        print(f"Enabled:    {tone_on}")
        print(f"Bass:       {bass} dB  (range={bass_range})")
        print(f"Treble:     {treble} dB  (range={treble_range})")

        if test_nudge:
            if bass is None:
                print("\nSkipping nudge test: bass setting not available on this player.")
                return
            step = (bass_range.step if bass_range and bass_range.step else 0.5)
            max_v = (bass_range.maximum if bass_range else 6.0)
            target = bass + step if (bass + step) <= max_v else bass - step
            print(f"\n=== Smoothness Nudge Test ===")
            print(f"Setting bass {bass} -> {target} dB for 2 seconds...")
            await player.settings.bass.set(target)
            await asyncio.sleep(2.0)
            print(f"Restoring bass -> {bass} dB...")
            await player.settings.bass.set(bass)
            print("Done! Did you hear any click or audio dropout?")


def main() -> None:
    parser = argparse.ArgumentParser(description="Probe NAD M10 BluOS API & tone controls.")
    parser.add_argument(
        "--host",
        default=os.getenv("BLUOS_HOST", "M10.local"),
        help="BluOS player IP or hostname (default: M10.local)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("BLUOS_PORT", "11000")),
        help="BluOS API port (default: 11000)",
    )
    parser.add_argument(
        "--test-nudge",
        action="store_true",
        help="Temporarily nudge bass by 1 step for 2s to test DSP smoothness.",
    )
    args = parser.parse_args()

    try:
        asyncio.run(probe(args.host, args.port, args.test_nudge))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
