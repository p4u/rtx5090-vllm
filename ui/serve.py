"""vllm-ui entrypoint.

Without TLS: plain uvicorn on UI_HOST:UI_PORT — nothing else.

With TLS (UI_TLS_ACTIVE set by run-ui.sh): TLS is served ONLY on the
canonical port 443 — UI_PORT is ignored, and https://DOMAIN/ needs no port
suffix. The public port must serve BOTH protocols so plain http hitting it
redirects instead of showing a browser TLS error. A TLS ClientHello always
starts with record-type byte 0x16, while a plain HTTP request starts with an
ASCII method — a small TCP front on UI_HOST:443 peeks the first byte and
either
  * splices the connection byte-for-byte to uvicorn (https), which listens
    with the certificate on loopback :8443 (never exposed), or
  * reads the request line and answers `301 Location: https://DOMAIN/…`.
The splice is a dumb bidirectional pump, so streaming (SSE chat, log follow)
passes through untouched. Binding 443 as a non-root user works because the
image grants the python binary cap_net_bind_service.
"""

import asyncio
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# app.py imports `serve` for PEERS; run as a script this module is __main__,
# and without the alias that import would load a second, empty copy.
sys.modules.setdefault("serve", sys.modules[__name__])

import uvicorn

import domains

UI_HOST = os.environ.get("UI_HOST", "0.0.0.0").strip() or "0.0.0.0"
DOMAINS = domains.parse(os.environ.get("UI_DOMAIN", ""))
PRIMARY = DOMAINS[0] if DOMAINS else ""
TLS_ACTIVE = bool(os.environ.get("UI_TLS_ACTIVE", "").strip())
# TLS is 443-only by design; UI_PORT applies to plain-http deployments.
UI_PORT = 443 if TLS_ACTIVE else int(os.environ.get("UI_PORT", "8090").strip() or "8090")
INTERNAL_PORT = 8443          # loopback-only TLS listener behind the demux
CERT_BASE = os.path.join("ui", "data", "certs", "live", PRIMARY)
# Real client address per spliced connection, keyed by the local port of the
# demux's socket to uvicorn (what uvicorn reports as the client port).
PEERS: dict[int, str] = {}


async def _pump(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError, OSError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        first = await asyncio.wait_for(reader.read(1), timeout=10)
        if not first:
            writer.close()
            return
        if first == b"\x16":          # TLS handshake → splice to uvicorn
            up_r, up_w = await asyncio.open_connection("127.0.0.1", INTERNAL_PORT)
            port = up_w.get_extra_info("sockname")[1]
            PEERS[port] = (writer.get_extra_info("peername") or ("",))[0]
            try:
                up_w.write(first)
                await asyncio.gather(_pump(reader, up_w), _pump(up_r, writer))
            finally:
                PEERS.pop(port, None)
            return
        # plain HTTP → one 301 and close
        line = first + await asyncio.wait_for(reader.readline(), timeout=10)
        try:
            path = line.split()[1].decode("latin-1")
        except (IndexError, UnicodeDecodeError):
            path = "/"
        if not path.startswith("/"):
            path = "/"
        host = ""
        for _ in range(64):               # headers up to the blank line
            h = (await asyncio.wait_for(reader.readline(), timeout=10)).decode("latin-1")
            if h in ("\r\n", "\n", ""):
                break
            if h.lower().startswith("host:"):
                host = h[5:]
        writer.write((
            "HTTP/1.1 301 Moved Permanently\r\n"
            f"Location: https://{domains.pick(host, DOMAINS)}{path}\r\n"
            "Content-Length: 0\r\nConnection: close\r\n\r\n").encode("latin-1"))
        await writer.drain()
        writer.close()
    except (asyncio.TimeoutError, ConnectionError, OSError):
        try:
            writer.close()
        except Exception:
            pass


class _NoWorkConnLog(logging.Filter):
    """One websocket per proxied request: keep them out of the log, as access_log=False does."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return "/api/node/stream/" not in msg and msg != "connection open"


def _quiet_work_conns() -> None:
    """Call after uvicorn.Config: its dictConfig clears the logger's filters."""
    logging.getLogger("uvicorn.error").addFilter(_NoWorkConnLog())


async def main():
    if not TLS_ACTIVE:
        cfg = uvicorn.Config("app:app", host=UI_HOST, port=UI_PORT,
                             access_log=False, ws_max_size=1048576)
        _quiet_work_conns()
        await uvicorn.Server(cfg).serve()
        return
    demux = await asyncio.start_server(_handle, UI_HOST, UI_PORT)
    cfg = uvicorn.Config("app:app", host="127.0.0.1", port=INTERNAL_PORT,
                         access_log=False, ws_max_size=1048576,
                         ssl_certfile=os.path.join(CERT_BASE, "fullchain.pem"),
                         ssl_keyfile=os.path.join(CERT_BASE, "privkey.pem"))
    _quiet_work_conns()
    print(f"[serve] https on {UI_HOST}:{UI_PORT} "
          f"(http on the same port redirects)", flush=True)
    async with demux:
        await asyncio.gather(demux.serve_forever(), uvicorn.Server(cfg).serve())


if __name__ == "__main__":
    asyncio.run(main())
