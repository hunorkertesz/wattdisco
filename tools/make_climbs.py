"""Build the famous climbs (src/wattdisco/core/climbs/*.json) from free open data.

Run on a developer's computer only; the app never goes online for this. It needs internet access and three
extra free packages that the app itself doesn't use (tifffile, numpy, imagecodecs: BSD licences):

    uv run --with tifffile --with numpy --with imagecodecs python tools/make_climbs.py

Sources, both free:
- The road: OpenStreetMap (© OpenStreetMap contributors, Open Database License 1.0), through the public
  Overpass API. Only the road's shape is used: its length, bends and the places along it.
- The heights: Copernicus DEM GLO-30 (free to use with credit), the public copy on AWS Open Data.

The heights are cleaned (`smooth_heights`) before the gradients are worked out. Each climb file keeps only what a ride needs: 100 m segments with their gradient (as a GPX import makes them,
`core/climb_import.segments_from_points`), the bend every 10 m (degrees of turn, for the road view), hairpins
and places by their distance from the start, and the credits. No coordinates are kept. The files are a
database derived from OpenStreetMap and so are published under the ODbL (src/wattdisco/core/climbs/LICENSE.md).
"""

import argparse
import heapq
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from wattdisco.core.climb_import import segments_from_points  # noqa: E402

OUT = ROOT / "src" / "wattdisco" / "core" / "climbs"
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter")
DEM_URL = "https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif"
AGENT = "WattDisco-climb-builder (one-off developer tool)"
EARTH_M = 6_371_000.0
STEP_M = 10.0
HAIRPIN_DEG = 150.0  # this much turn within HAIRPIN_M is a hairpin (Alpe d'Huez: its 21)
HAIRPIN_M = 150.0
PLACE_M = 250.0  # places this close to the road are marked on it
MEDIAN_M = 150.0  # the heights' running median: takes out the hillside the 30 m cells mix in at hairpins
MEAN_M = 310.0  # then a running mean (segments_from_points smooths 100 m more)

OSM_CREDIT = "Road: © OpenStreetMap contributors (ODbL 1.0)"
DEM_CREDIT = ("Heights: Copernicus DEM GLO-30 · © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH "
              "2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved")

# Place names only. `ref` is the road the climb follows: the route is trimmed to start where it joins that road
# (`trim_start`) and to end where it leaves it (`trim_end`). Start and top are public places.
CLIMBS = [
    {"id": "climb-alpe-dhuez", "name": "Alpe d'Huez", "from": "Le Bourg-d'Oisans", "region": "Isère, France",
     "ref": r"^D ?211$", "bbox": (45.03, 6.00, 45.11, 6.10),
     "start": (45.0547, 6.0307), "top": (45.0924, 6.0699), "trim_start": True, "trim_end": True},
    {"id": "climb-mont-ventoux", "pass": "Mont Ventoux", "name": "Mont Ventoux", "from": "Bédoin", "region": "Vaucluse, France",
     "ref": r"^D ?974$", "bbox": (44.10, 5.15, 44.20, 5.36),
     "start": (44.1240, 5.1795), "top": (44.1738, 5.2786), "trim_start": False, "trim_end": False},
    {"id": "climb-col-du-galibier", "pass": "Col du Galibier", "name": "Col du Galibier", "from": "Valloire", "region": "Savoie, France",
     "ref": r"^D ?902$", "bbox": (45.05, 6.38, 45.18, 6.45),
     "start": (45.1650, 6.4290), "top": (45.0641, 6.4079), "trim_start": False, "trim_end": False},
    {"id": "climb-sa-calobra", "pass": "Coll dels Reis", "name": "Sa Calobra", "from": "the port", "region": "Mallorca, Spain",
     "ref": r"^Ma-?2141$", "bbox": (39.81, 2.78, 39.87, 2.86),
     "start": (39.8507, 2.7999), "top": (39.8275, 2.8180), "trim_start": False, "trim_end": False},
]


# ---------- downloads (cached) ----------

def fetch(url: str, cache: Path, data: bytes | None = None) -> bytes:
    if cache.exists() and cache.stat().st_size:
        return cache.read_bytes()
    req = urllib.request.Request(url, data=data, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(body)
    return body


def overpass(query: str, cache: Path) -> dict:
    if cache.exists() and cache.stat().st_size:
        return json.loads(cache.read_text())
    wait = 10
    for attempt in range(8):
        for url in OVERPASS:
            try:
                body = urllib.request.urlopen(urllib.request.Request(
                    url, data=urllib.parse.urlencode({"data": query}).encode(),
                    headers={"User-Agent": AGENT}), timeout=180).read()
                data = json.loads(body)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
                print(f"  {url}: {e}", file=sys.stderr)
                continue
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(data))
            return data
        print(f"  Overpass busy, trying again in {wait} s", file=sys.stderr)
        time.sleep(wait)
        wait = min(wait * 2, 300)
    raise SystemExit("Overpass did not answer; try again later")


class Dem:
    """Copernicus GLO-30 heights, bilinear between the 1 arc-second cells."""

    def __init__(self, cache: Path):
        self.cache = cache
        self.tiles = {}

    def _tile(self, lat0: int, lon0: int):
        key = (lat0, lon0)
        if key not in self.tiles:
            import tifffile  # only needed here

            ns = f"{'N' if lat0 >= 0 else 'S'}{abs(lat0):02d}_00_{'E' if lon0 >= 0 else 'W'}{abs(lon0):03d}_00"
            name = f"Copernicus_DSM_COG_10_{ns}_DEM"
            path = self.cache / f"{name}.tif"
            fetch(DEM_URL.format(n=name), path)
            with tifffile.TiffFile(path) as tif:
                page = tif.pages[0]
                tie = page.tags["ModelTiepointTag"].value
                scale = page.tags["ModelPixelScaleTag"].value
                self.tiles[key] = (page.asarray(), tie[3], tie[4], scale[0], scale[1])
        return self.tiles[key]

    def height(self, lat: float, lon: float) -> float:
        a, west, north, sx, sy = self._tile(math.floor(lat), math.floor(lon))
        x = (lon - west) / sx - 0.5
        y = (north - lat) / sy - 0.5
        i, j = int(math.floor(y)), int(math.floor(x))
        fy, fx = y - i, x - j
        i = max(0, min(a.shape[0] - 2, i))
        j = max(0, min(a.shape[1] - 2, j))
        top = a[i, j] * (1 - fx) + a[i, j + 1] * fx
        bottom = a[i + 1, j] * (1 - fx) + a[i + 1, j + 1] * fx
        return float(top * (1 - fy) + bottom * fy)


# ---------- the road ----------

def metres(a, b) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(min(1.0, math.sqrt(h)))


def bearing(a, b) -> float:
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return math.degrees(math.atan2(x, y))


def route(climb: dict, cache: Path) -> tuple[list[tuple[float, float]], list[dict]]:
    """The road from start to top (OSM node positions), and the named places near it."""
    s, w, n, e = climb["bbox"]
    data = overpass(
        f'[out:json][timeout:120];(way["highway"~"^(primary|secondary|tertiary|unclassified|residential|'
        f'trunk|primary_link|secondary_link|tertiary_link|road)$"]({s},{w},{n},{e}););(._;>;);out;'
        f'node["place"~"^(village|hamlet|town|locality|isolated_dwelling)$"]({s},{w},{n},{e});out;'
        f'node["mountain_pass"="yes"]({s},{w},{n},{e});out;node["natural"~"^(peak|saddle)$"]["name"]({s},{w},{n},{e});out;',
        cache / f"osm-{climb['id']}.json")
    import re

    want = re.compile(climb["ref"])
    nodes, graph, on_ref, places = {}, {}, set(), []
    for el in data["elements"]:
        if el["type"] == "node":
            nodes[el["id"]] = (el["lat"], el["lon"])
            tags = el.get("tags") or {}
            if not tags.get("name"):
                continue
            if tags.get("place") in ("village", "town", "hamlet"):  # not every locality and farm: villages on the way
                places.append({"name": tags["name"], "at": (el["lat"], el["lon"]), "kind": "place"})
            elif tags.get("mountain_pass") == "yes" or tags.get("natural") in ("saddle", "peak"):
                places.append({"name": tags["name"], "at": (el["lat"], el["lon"]), "kind": "pass"})
    for el in data["elements"]:
        if el["type"] != "way" or "nodes" not in el:
            continue
        tags = el.get("tags") or {}
        main = bool(want.search(tags.get("ref", "")))
        oneway_back = tags.get("oneway") == "-1"
        for a, b in zip(el["nodes"], el["nodes"][1:]):
            if a not in nodes or b not in nodes:
                continue
            if main:
                on_ref.update((a, b))
            cost = metres(nodes[a], nodes[b]) * (1.0 if main else 4.0)  # keep to the climb's own road
            if not oneway_back:
                graph.setdefault(a, []).append((b, cost))
            graph.setdefault(b, []).append((a, cost))  # climbing roads are two-way; a oneway=yes stays usable upward

    def nearest(p):
        return min(graph, key=lambda k: metres(nodes[k], p))

    start, top = nearest(climb["start"]), nearest(climb["top"])
    dist, prev, heap = {start: 0.0}, {}, [(0.0, start)]
    while heap:
        d, k = heapq.heappop(heap)
        if k == top:
            break
        if d > dist.get(k, math.inf):
            continue
        for nb, c in graph.get(k, ()):
            nd = d + c
            if nd < dist.get(nb, math.inf):
                dist[nb], prev[nb] = nd, k
                heapq.heappush(heap, (nd, nb))
    if top not in dist:
        raise SystemExit(f"{climb['id']}: no road from start to top")
    path = [top]
    while path[-1] != start:
        path.append(prev[path[-1]])
    path.reverse()
    if climb.get("trim_start"):
        first = next(i for i, k in enumerate(path) if k in on_ref)
        path = path[first:]
    if climb.get("trim_end"):
        last = max(i for i, k in enumerate(path) if k in on_ref)
        path = path[:last + 1]
    return [nodes[k] for k in path], places


def resample(points: list[tuple[float, float]], step: float = STEP_M) -> list[tuple[float, float, float]]:
    """(lat, lon, distance) every `step` metres along the polyline."""
    out, along = [(points[0][0], points[0][1], 0.0)], 0.0
    target = step
    for a, b in zip(points, points[1:]):
        seg = metres(a, b)
        while seg > 0 and along + seg >= target:
            f = (target - along) / seg
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, target))
            target += step
        along += seg
    if along - out[-1][2] > 1:
        out.append((points[-1][0], points[-1][1], along))
    return out


def bends(samples: list[tuple[float, float, float]]) -> list[float]:
    """Turn in degrees over each 10 m step (+ right, − left), from headings over ±20 m, lightly smoothed."""
    n = len(samples)
    head = []
    for i in range(n):
        a, b = samples[max(0, i - 2)], samples[min(n - 1, i + 2)]
        head.append(bearing(a, b))
    turn = [0.0]
    for i in range(1, n):
        d = (head[i] - head[i - 1] + 180) % 360 - 180
        turn.append(d)
    smooth = [sum(turn[max(0, i - 1):i + 2]) / len(turn[max(0, i - 1):i + 2]) for i in range(n)]
    return [round(t, 1) for t in smooth]


def hairpins(turns: list[float]) -> list[float]:
    """Where the road turns back on itself: distances of the middle of each hairpin."""
    window = int(HAIRPIN_M / STEP_M)
    found, i = [], 0
    while i < len(turns):
        total = sum(turns[i:i + window])
        if abs(total) >= HAIRPIN_DEG:
            # the middle of the sharpest part
            part = turns[i:i + window]
            mid = i + max(range(len(part)), key=lambda k: abs(part[k]) if (part[k] > 0) == (total > 0) else 0)
            found.append(mid * STEP_M)
            i += window
        else:
            i += 1
    return found


def smooth_heights(heights: list[float]) -> list[float]:
    """The DEM's heights along the road, cleaned: a running median, then a running mean.

    A 30 m cell at a hairpin or a road cut into the slope mixes in the hillside above or below, which reads
    as a 20 % ramp next to a dip. The median takes those out; the mean keeps each kilometre's average."""
    from statistics import median

    r = int(MEDIAN_M / STEP_M) // 2
    med = [median(heights[max(0, i - r):i + r + 1]) for i in range(len(heights))]
    r = int(MEAN_M / STEP_M) // 2
    return [sum(med[max(0, i - r):i + r + 1]) / len(med[max(0, i - r):i + r + 1]) for i in range(len(med))]


def build(climb: dict, cache: Path, dem: Dem) -> dict:
    road, places = route(climb, cache)
    samples = resample(road)
    heights = smooth_heights([dem.height(lat, lon) for lat, lon, _ in samples])
    points = [(lat, lon, h) for (lat, lon, _), h in zip(samples, heights)]
    segments, _notes = segments_from_points(points)
    length = sum(m for m, _ in segments)
    turns = bends(samples)
    pins = hairpins(turns)
    marks = [{"at": round(d), "kind": "hairpin", "label": str(len(pins) - k)} for k, d in enumerate(pins)]
    for p in places:
        near = min(range(len(samples)), key=lambda i: metres(samples[i][:2], p["at"]))
        gap = metres(samples[near][:2], p["at"])
        at = samples[near][2]
        if at < 300:  # the start: the climb's name already says where it starts
            continue
        if p["kind"] == "pass":  # a pass or a summit only where the climb ends there
            if at > length - 300 and gap <= 600:
                marks.append({"at": int(length), "kind": "pass", "label": p["name"]})
        elif gap <= PLACE_M:
            marks.append({"at": int(min(at, length)), "kind": "place", "label": p["name"]})
    if pass_name := climb.get("pass"):  # the top's own name first, when several passes or peaks are close
        marks = [m for m in marks if m["kind"] != "pass" or m["label"] == pass_name]
    seen = set()
    marks = [m for m in sorted(marks, key=lambda m: m["at"])
             if not (m["kind"] != "hairpin" and (m["label"] in seen or seen.add(m["label"])))]
    rise = points[-1][2] - points[0][2]
    return {
        "id": climb["id"], "name": climb["name"], "from": climb["from"], "region": climb["region"],
        "segments": segments,
        "road": {"step": STEP_M, "bends": turns[: int(length // STEP_M) + 1], "marks": marks},
        "credits": [OSM_CREDIT, DEM_CREDIT],
        "_check": {"length_m": round(length), "rise_m": round(rise), "avg_pct": round(100 * rise / length, 2),
                   "hairpins": len(pins), "start_m": round(points[0][2]), "top_m": round(points[-1][2])},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cache", type=Path, default=ROOT / "build" / "climb-data",
                    help="downloads are kept here (default build/climb-data, not in git)")
    ap.add_argument("only", nargs="*", help="climb ids to build (default: all)")
    args = ap.parse_args()
    dem = Dem(args.cache)
    OUT.mkdir(parents=True, exist_ok=True)
    for climb in CLIMBS:
        if args.only and climb["id"] not in args.only:
            continue
        print(climb["id"], "…")
        result = build(climb, args.cache, dem)
        check = result.pop("_check")
        print("  ", check)
        print("  ", [f"{m['at']} {m['kind']} {m['label']}" for m in result["road"]["marks"] if m["kind"] != "hairpin"])
        (OUT / f"{climb['id']}.json").write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
