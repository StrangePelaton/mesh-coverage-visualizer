# Mesh Coverage Visualizer

A privacy-first public coverage map for [Meshtastic](https://meshtastic.org/) networks, built on top of [MeshMonitor](https://github.com/Yeraze/meshmonitor). It turns MeshMonitor's coverage receptions into a simple grid of colored squares showing where your mesh can hear people, and how well (median SNR), without exposing who was where or when.

## Privacy-first design

- **500 m grid squares, binned server-side.** A small stateless, read-only aggregator container pulls receptions from MeshMonitor and groups them into squares (size set by `CELL_METERS`, 500 m by default). Raw positions never reach the browser.
- **Precise locations only.** Any fix with reduced or missing precision is ignored. Only `precisionBits == 32` is used, so blurred or approximate positions never land on the map.
- **No identifying metadata.** The public API returns only square bounds and median SNR. There are no node pins, no node IDs, no ping or fix counts per square, and no last-heard dates or timestamps.
- **Rolling 30-day window.** Squares older than `DISPLAY_DAYS` (30 by default) are hidden from the map. Nothing is deleted from MeshMonitor; the window only controls what is displayed.
- **Street, Topographic, and Satellite layers** (OpenStreetMap, OpenTopoMap, Esri World Imagery), with the grid auto-refreshing every 15 seconds.

The only public endpoint is `GET /api/coverage/grid`, which returns:

```json
{
  "displayDays": 30,
  "cellMeters": 500,
  "updatedAt": 1767225600000,
  "cells": [
    { "south": 40.0, "north": 40.0045, "west": -100.006, "east": -100.0, "medianSnr": 4.5 }
  ]
}
```

`updatedAt` is when the grid was rebuilt, not when anyone was in a square.

## Repository contents

| File | Purpose |
| --- | --- |
| `aggregator.py` | Stateless Python service (standard library only) that polls MeshMonitor, filters, bins, and serves the grid |
| `coverage.html` | Full-screen Leaflet map |
| `99-coverage-config.sh` | Writes `/config.js` (title, map center, zoom) from `.env` at nginx startup |
| `nginx.conf` | Allowlisted reverse proxy with rate limiting and cache headers |
| `docker-compose.yml` | nginx, aggregator, Cloudflare Tunnel, and an optional Quick Tunnel |
| `.env.example` | Configuration template |
| `vendor/leaflet/` | Leaflet 1.9.4 (`leaflet.js`, `leaflet.css`) served locally; the layer switcher icon is an inline SVG in `coverage.html` |

## Prerequisites

- Docker with the Compose plugin (`docker compose version`)
- A running [MeshMonitor](https://github.com/Yeraze/meshmonitor) instance in Docker, connected to your Meshtastic node, with coverage data being collected
- Optional: a free Cloudflare account and a domain if you want a permanent public URL

## Connecting to your own MeshMonitor instance

The aggregator talks to MeshMonitor directly over MeshMonitor's own Docker network. nginx and the tunnel are never attached to that network, so the public side cannot reach MeshMonitor.

1. **Find MeshMonitor's Docker network:**

   ```sh
   docker network ls
   docker inspect <meshmonitor-container> --format '{{json .NetworkSettings.Networks}}'
   ```

   A Compose project in a folder named `meshmonitor` usually creates `meshmonitor_default`. Put that name in `.env` as `MESHMONITOR_NETWORK`.

2. **Find MeshMonitor's service or container name and internal port:**

   ```sh
   docker ps --format 'table {{.Names}}\t{{.Ports}}'
   ```

   The internal port is normally `3001`. Set `MESHMONITOR_URL=http://<service-or-container-name>:3001` in `.env` (default `http://meshmonitor:3001`).

3. **Keep MeshMonitor itself private.** Bind MeshMonitor's own port to localhost only, and tell it that it sits behind a proxy. In MeshMonitor's `docker-compose.yml`:

   ```yaml
   ports:
     - "127.0.0.1:8080:3001"
   environment:
     - TRUST_PROXY=1
   ```

   Never expose MeshMonitor through the tunnel. Only nginx from this project should be public.

4. **Keep enough coverage history.** In MeshMonitor's settings, set `coverage_retention_days` to at least `30` (up to `90`), so the 30-day display window always has data. If you change `DISPLAY_DAYS`, keep retention at least that long.

5. **Allow read access to the coverage endpoint.** The aggregator calls MeshMonitor's `/api/analysis/coverage/receptions` endpoint without a login. In MeshMonitor's user and permission settings, grant source-scoped read access for coverage data: `nodes` read, plus view-on-map permission for the channel(s) you want mapped (for example, only your mapping channel). Because MeshMonitor stays bound to `127.0.0.1` and is reachable only from its own Docker network, this read access is not exposed to the internet. The aggregator only ever turns that data into anonymous squares.

6. **Check the connection** after starting the stack:

   ```sh
   docker compose logs -f aggregator
   ```

   You should see `grid refreshed` lines. A `refresh failed` line with `401` or `403` means step 5 still needs attention; a name or connection error means steps 1 or 2 need attention.

## Setting up a private precise-location channel for mapping

Coverage squares come from people moving around with their radios sharing **precise** positions. You do not want people broadcasting precise GPS on the public default channel (LongFast), where anyone can see it. A dedicated private channel keeps those positions limited to your mapping group and lets contributors turn mapping on and off cleanly.

### Create the channel (network organizer)

1. In the Meshtastic app, open **Settings > Channels** and add a new **secondary** channel (do not change your primary channel).
2. Give it a short name such as `Mapping` and let the app generate a random PSK (encryption key).
3. Enable **Position** sharing on that channel and set precision to **Precise**.
4. Make sure your MeshMonitor node has the same channel, so it hears the positions.
5. Share the channel using the **Add** option, not **Replace**. **Replace** overwrites everyone's existing channels, including LongFast and any personal private channels. With **Add** selected, share any of:
   - the generated link (`https://meshtastic.org/e/?add=true#...`),
   - the QR code, or
   - the channel name and PSK, for people to enter manually.

### Contribute coverage (each participant)

1. Add the mapping channel using the shared Add link, QR code, or name + PSK.
2. On the mapping channel, turn **Location ON** with **Precise** precision.
3. Turn **Location OFF** on every channel listed **above** the mapping channel. Meshtastic uses the first channel in your list that has location enabled, so the mapping channel must be the **first channel in the list with Location enabled**.
4. Drive, walk, or hike around. Each precise position your node sends that is heard by the MeshMonitor node fills in a square, colored by signal quality.

### When you are done mapping

1. Turn **Location OFF** on the mapping channel.
2. If you normally share location on your own personal private channel, turn Location back on there.

Only precise fixes are mapped, so anyone sharing reduced-precision positions (or none) simply does not appear.

## Quick start (Docker Compose + Cloudflare Tunnel)

1. **Configure:**

   ```sh
   git clone https://github.com/<your-account>/mesh-coverage-visualizer.git
   cd mesh-coverage-visualizer
   cp .env.example .env
   ```

   Edit `.env`: set `MAP_CENTER_LAT`, `MAP_CENTER_LON`, and `MAP_ZOOM` for your area, and set `MESHMONITOR_NETWORK` and `MESHMONITOR_URL` from the steps above.

2. **Start and test locally:**

   ```sh
   docker compose up -d nginx aggregator
   ```

   Open `http://127.0.0.1:8088` (or your `LOCAL_PORT`). The grid appears after the first successful poll. The port is bound to loopback only.

3. **Publish it.** Pick one:

   - **Quick Tunnel (free, no account, temporary URL):**

     ```sh
     docker compose --profile quick up -d
     docker compose logs quick-tunnel
     ```

     Look for the `https://<random>.trycloudflare.com` URL. It changes each time the tunnel restarts, so use it for testing.

   - **Permanent Cloudflare Tunnel (your own domain):** In Cloudflare Zero Trust, go to **Networks > Tunnels**, create a tunnel, and copy its token into `.env` as `CLOUDFLARE_TUNNEL_TOKEN`. Add a public hostname that points **only** to `http://nginx:80`. Then:

     ```sh
     docker compose up -d nginx aggregator cloudflared
     ```

   Recommended on the Cloudflare side: turn on **Always Use HTTPS** and **Bot Fight Mode**.

4. **Update later:** `git pull && docker compose up -d`.

## Security and privacy architecture

- **No open router ports.** Cloudflare Tunnel makes an outbound connection, so your home IP is not published and nothing is port-forwarded.
- **Isolated Docker networks.** nginx and cloudflared live only on the private `coverage` network. Only the aggregator is also attached to MeshMonitor's network, so the public-facing containers cannot reach MeshMonitor or the rest of your LAN services.
- **Read-only, non-root, stateless aggregator.** Runs as `nobody` (`65534:65534`) with a read-only filesystem, all Linux capabilities dropped, and `no-new-privileges`. It writes nothing to disk and keeps only the latest grid in memory.
- **nginx allowlist.** Only `/`, `/coverage.html`, `/config.js`, `/vendor/`, and `GET`/`HEAD` on `/api/coverage/grid` are served. Other methods on the API get `403`; every other path gets `404`. Cookies and auth headers are stripped from proxied requests.
- **Rate limiting.** nginx reads the real visitor IP from Cloudflare's `CF-Connecting-IP` header (trusted only from private Docker addresses) and returns `429` to clients that hammer the API.
- **Edge caching.** The grid is cacheable for 15 seconds, HTML and `config.js` for 60 seconds, and Leaflet assets for 24 hours, so Cloudflare absorbs traffic spikes before they reach your connection.
- **Security headers.** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy: strict-origin-when-cross-origin`.

## Configuration reference

| Variable | Default | Description |
| --- | --- | --- |
| `MESHMONITOR_URL` | `http://meshmonitor:3001` | MeshMonitor URL from inside the aggregator container |
| `MESHMONITOR_NETWORK` | `meshmonitor_default` | Existing Docker network MeshMonitor is on |
| `DISPLAY_DAYS` | `30` | Rolling display window in days |
| `CELL_METERS` | `500` | Grid square size in meters |
| `POLL_INTERVAL_SECONDS` | `15` | How often the aggregator polls MeshMonitor |
| `MAP_CENTER_LAT` / `MAP_CENTER_LON` | `39.8283` / `-98.5795` | Initial map center |
| `MAP_ZOOM` | `4` | Initial zoom level |
| `SITE_TITLE` | `Mesh Coverage Visualizer` | Page and panel title |
| `LOCAL_PORT` | `8088` | Local test port (bound to `127.0.0.1`) |
| `CLOUDFLARE_TUNNEL_TOKEN` | empty | Token for a permanent Cloudflare Tunnel |

## License

Copyright (C) 2026 Ryan Close

This program is free software: you can redistribute it and/or modify it under the terms of the GNU General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version (`GPL-3.0-or-later`). See [`LICENSE`](LICENSE) for the full text.

Third-party components and services:

- [Leaflet](https://leafletjs.com/) 1.9.4, BSD-2-Clause, (c) 2010-2023 Vladimir Agafonkin, (c) 2010-2011 CloudMade. Bundled in `vendor/leaflet/` under its own license.
- Map tiles: [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors (ODbL), [OpenTopoMap](https://opentopomap.org/) (CC-BY-SA), and [Esri World Imagery](https://www.esri.com/). Follow each provider's usage policy; heavy public use may require your own tile provider.
- [MeshMonitor](https://github.com/Yeraze/meshmonitor) is a separate project under its own license and is not included here.
