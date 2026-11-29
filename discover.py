"""mDNS auto-discovery for BluOS players (matches by MAC address)."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

log = logging.getLogger("nad-loudness")

BLUOS_SERVICE_TYPE = "_musc._tcp.local."


@dataclass(frozen=True)
class DiscoveredPlayer:
    name: str
    host: str
    port: int
    mac: str
    model: str | None = None


def normalize_mac(mac: str) -> str:
    return mac.replace(":", "").replace("-", "").strip().lower()


async def discover_bluos_player(
    target_mac: str | None = None,
    timeout: float = 6.0,
) -> DiscoveredPlayer | None:
    """Discover a BluOS player on the local network via mDNS (_musc._tcp.local.).

    If target_mac is provided, returns the matching player as soon as it is found.
    Otherwise returns the first BluOS player discovered.
    """
    wanted = normalize_mac(target_mac) if target_mac else None
    found_event = asyncio.Event()
    result: list[DiscoveredPlayer] = []
    tasks: set[asyncio.Task[None]] = set()

    try:
        aiozc = AsyncZeroconf(ip_version=IPVersion.V4Only)
    except OSError as exc:
        # TrueNAS SCALE's avahi-daemon holds UDP 5353 exclusively; unicast mode
        # sends mDNS queries from an ephemeral port without binding 5353.
        log.info("mDNS port 5353 busy (%s); falling back to unicast mDNS discovery.", exc)
        aiozc = AsyncZeroconf(ip_version=IPVersion.V4Only, unicast=True)

    async def _inspect_service(zc: Zeroconf, service_type: str, name: str) -> None:
        info = AsyncServiceInfo(service_type, name)
        if not await info.async_request(zc, 3000):
            return
        props = {
            (k.decode("utf-8", "ignore") if isinstance(k, bytes) else str(k)).lower(): (
                v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v)
            )
            for k, v in (info.properties or {}).items()
            if v is not None
        }
        mac = normalize_mac(props.get("mac", ""))
        addrs = info.parsed_addresses(IPVersion.V4Only)
        if not addrs:
            return
        host = addrs[0]
        port = info.port or 11000
        model = props.get("model")
        short_name = name.removesuffix(f".{service_type}")

        log.debug("mDNS saw BluOS device %s at %s:%d (mac=%s, model=%s)", short_name, host, port, mac, model)
        if wanted is None or mac == wanted:
            if not result:
                result.append(DiscoveredPlayer(name=short_name, host=host, port=port, mac=mac, model=model))
                found_event.set()

    def _on_change(
        zeroconf: Zeroconf,
        service_type: str,
        name: str,
        state_change: ServiceStateChange,
    ) -> None:
        if state_change in (ServiceStateChange.Added, ServiceStateChange.Updated):
            task = asyncio.create_task(_inspect_service(zeroconf, service_type, name))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    browser = AsyncServiceBrowser(aiozc.zeroconf, [BLUOS_SERVICE_TYPE], handlers=[_on_change])
    try:
        try:
            await asyncio.wait_for(found_event.wait(), timeout=timeout)
        except TimeoutError:
            pass
    finally:
        await browser.async_cancel()
        for t in list(tasks):
            t.cancel()
        await aiozc.async_close()

    return result[0] if result else None


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)-5s %(message)s")
    mac_arg = sys.argv[1] if len(sys.argv) > 1 else None
    player = asyncio.run(discover_bluos_player(target_mac=mac_arg))
    print("Discovered:", player)
