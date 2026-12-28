#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Ryan Close
"""Mesh Coverage Visualizer: stateless server-side coverage grid aggregator.

Polls MeshMonitor's coverage receptions on an internal Docker network, keeps
only the last DISPLAY_DAYS days and only precise fixes (precisionBits == 32),
groups receptions of the same transmitted position into one fix, bins fixes
into CELL_METERS squares, and serves ONLY cell bounds plus median SNR at
GET /api/coverage/grid.

Privacy: no node IDs, no fix or ping counts, no per-square timestamps, and no
raw coordinates ever leave this service. It writes nothing to disk.
"""
import json
import math
import os
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MESHMONITOR_URL = os.environ.get("MESHMONITOR_URL", "http://meshmonitor:3001").rstrip("/")
DISPLAY_DAYS = float(os.environ.get("DISPLAY_DAYS", "30"))
CELL_METERS = float(os.environ.get("CELL_METERS", "500"))
POLL_INTERVAL_SECONDS = float(os.environ.get("POLL_INTERVAL_SECONDS", "15"))
PRECISE_BITS = 32
METERS_PER_DEG = 111320.0
PAGE_SIZE = 2000
MAX_PAGES = 200
PORT = int(os.environ.get("PORT", "8000"))

_lock = threading.Lock()
_cache = {"body": None, "stats": {}}


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def fetch_receptions(since_ms, until_ms):
    items = []
    cursor = None
    for _ in range(MAX_PAGES):
        q = {"since": str(since_ms), "until": str(until_ms), "pageSize": str(PAGE_SIZE)}
        if cursor:
            q["cursor"] = cursor
        url = MESHMONITOR_URL + "/api/analysis/coverage/receptions?" + urllib.parse.urlencode(q)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.load(resp)
        data = body.get("data", body) if isinstance(body, dict) else {}
        items.extend(data.get("items") or [])
        if not data.get("hasMore") or not data.get("nextCursor"):
            break
        cursor = data["nextCursor"]
    return items


def median(values):
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def build(items, since_ms, until_ms):
    stats = {"fetched": len(items), "inWindow": 0, "precise": 0, "reduced": 0, "missingPrecision": 0}
    precise_rows = []
    for row in items:
        try:
            t = float(row.get("receivedAt"))
        except (TypeError, ValueError):
            continue
        if t < since_ms or t > until_ms + 60000:
            continue
        stats["inWindow"] += 1
        p = row.get("precisionBits")
        if p is None:
            stats["missingPrecision"] += 1
            continue
        try:
            p = int(p)
        except (TypeError, ValueError):
            stats["missingPrecision"] += 1
            continue
        if p != PRECISE_BITS:
            stats["reduced"] += 1
            continue
        if row.get("latitude") is None or row.get("longitude") is None:
            continue
        stats["precise"] += 1
        precise_rows.append(row)

    # Group receptions of the same transmitted position into one fix.
    groups = {}
    for row in precise_rows:
        key = (row.get("senderId") or "", row.get("packetKey") or row.get("packetId") or row.get("id") or "")
        g = groups.get(key)
        if g is None:
            g = {"latitude": float(row["latitude"]), "longitude": float(row["longitude"]),
                 "receivedAt": row.get("receivedAt") or 0, "bestSnr": None}
            groups[key] = g
        if (row.get("receivedAt") or 0) > g["receivedAt"]:
            g["receivedAt"] = row.get("receivedAt") or 0
            g["latitude"] = float(row["latitude"])
            g["longitude"] = float(row["longitude"])
        snr = row.get("bestSnr") if row.get("bestSnr") is not None else row.get("snr")
        if snr is not None and (g["bestSnr"] is None or snr > g["bestSnr"]):
            g["bestSnr"] = snr
    fixes = list(groups.values())
    stats["fixes"] = len(fixes)

    cells = []
    if fixes:
        mean_lat = sum(f["latitude"] for f in fixes) / len(fixes)
        lat_step = CELL_METERS / METERS_PER_DEG
        lon_m = METERS_PER_DEG * math.cos(math.radians(mean_lat))
        lon_step = CELL_METERS / (lon_m if lon_m != 0 else 2.2250738585072014e-308)
        bins = {}
        for f in fixes:
            li = math.floor(f["latitude"] / lat_step)
            oi = math.floor(f["longitude"] / lon_step)
            b = bins.get((li, oi))
            if b is None:
                b = {"values": []}
                bins[(li, oi)] = b
            if f["bestSnr"] is not None:
                b["values"].append(f["bestSnr"])
        for (li, oi), b in bins.items():
            m = median(b["values"])
            cells.append({
                "south": round(li * lat_step, 7),
                "north": round((li + 1) * lat_step, 7),
                "west": round(oi * lon_step, 7),
                "east": round((oi + 1) * lon_step, 7),
                "medianSnr": None if m is None else round(m, 1),
            })
    stats["cells"] = len(cells)
    return cells, stats


def refresh_once():
    until_ms = int(time.time() * 1000)
    since_ms = int(until_ms - DISPLAY_DAYS * 86400000)
    items = fetch_receptions(since_ms, until_ms)
    cells, stats = build(items, since_ms, until_ms)
    payload = {
        "displayDays": int(DISPLAY_DAYS) if DISPLAY_DAYS == int(DISPLAY_DAYS) else DISPLAY_DAYS,
        "cellMeters": int(CELL_METERS) if CELL_METERS == int(CELL_METERS) else CELL_METERS,
        "updatedAt": until_ms,
        "cells": cells,
    }
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    with _lock:
        _cache["body"] = body
        _cache["stats"] = stats
    log("grid refreshed: " + json.dumps(stats))


def refresher():
    while True:
        try:
            refresh_once()
        except Exception as exc:  # keep last good grid on failure
            log("refresh failed: %s: %s" % (type(exc).__name__, exc))
        time.sleep(POLL_INTERVAL_SECONDS)



GRID_CACHE_CONTROL = "public, max-age=15, s-maxage=15"


class Handler(BaseHTTPRequestHandler):
    server_version = "coverage"
    sys_version = ""

    def _send(self, code, body, ctype="application/json", cache="no-store"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/api/coverage/grid":
            with _lock:
                body = _cache["body"]
            if body is None:
                self._send(503, b'{"error":"grid not ready"}')
            else:
                self._send(200, body, cache=GRID_CACHE_CONTROL)
            return
        if path == "/healthz":
            with _lock:
                ready = _cache["body"] is not None
            self._send(200 if ready else 503, b'{"ok":%s}' % (b"true" if ready else b"false"))
            return
        self._send(404, b'{"error":"not found"}')

    def do_HEAD(self):
        self.do_GET()

    def _deny(self):
        self._send(405, b'{"error":"method not allowed"}')

    do_POST = _deny
    do_PUT = _deny
    do_DELETE = _deny
    do_PATCH = _deny

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=refresher, daemon=True).start()
    log("aggregator listening on :%d" % PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
