#!/usr/bin/env python3
# %Module
# % description: Downloads NASA EMIT L2A Surface Reflectance or L2B methane/carbon dioxide granules via NASA CMR/LP DAAC and optionally imports them, into the current GRASS project or a new one.
# % keyword: imagery
# % keyword: hyperspectral
# % keyword: EMIT
# % keyword: methane
# % keyword: carbon dioxide
# % keyword: greenhouse gas
# % keyword: download
# % keyword: NASA
# % keyword: CMR
# % keyword: LP DAAC
# % keyword: metadata
# %end

# %option
# % key: short_name
# % type: string
# % required: no
# % multiple: no
# % answer: EMITL2ARFL
# % description: NASA CMR collection short_name to search (EMIT L2A Estimated Surface Reflectance)
# % guisection: Config
# %end

# %option
# % key: assets
# % type: string
# % required: no
# % multiple: yes
# % options: rfl,mask,uncert
# % answer: rfl
# % description: Which files of each L2A granule to download (rfl = reflectance; mask = cloud, cirrus and water flags with AOD550 and water vapour; uncert = reflectance uncertainty)
# % guisection: Config
# %end

# %option
# % key: granules
# % type: string
# % required: no
# % multiple: yes
# % description: Download only granules whose name contains one of these strings (e.g. an acquisition timestamp 20231018T101620); default: every granule matching the region and dates
# % guisection: Filter
# %end

# %option
# % key: start
# % type: string
# % required: yes
# % multiple: no
# % description: Start date (YYYY-MM-DD)
# % guisection: Filter
# %end

# %option
# % key: end
# % type: string
# % required: yes
# % multiple: no
# % description: End date (YYYY-MM-DD)
# % guisection: Filter
# %end

# %option
# % key: clouds
# % type: integer
# % required: no
# % multiple: no
# % description: Maximum granule cloud-cover percentage [0, 100]
# % guisection: Filter
# %end

# %option
# % key: version
# % type: string
# % required: no
# % multiple: no
# % answer: latest
# % options: latest,all,001,002
# % description: Collection version of each acquisition to fetch: latest (the newest version CMR offers, default), all (every version), or an explicit version number
# % guisection: Filter
# %end

# %option
# % key: output
# % type: string
# % required: no
# % multiple: no
# % answer: emit
# % description: Prefix for downloaded file naming and imported raster_3d map names
# % guisection: Output
# %end

# %option
# % key: output_dir
# % type: string
# % required: no
# % multiple: no
# % description: Local directory to save downloaded EMIT granules (default: $HOME/RSDATA/EMIT_<output>)
# % guisection: Output
# %end

# %option
# % key: token
# % type: string
# % required: no
# % multiple: no
# % description: NASA Earthdata Bearer token (default: EARTHDATA_TOKEN env var, or a TOKEN file in output_dir)
# % guisection: Config
# %end

# %flag
# % key: l
# % description: List matching granules and exit without downloading
# %end

# %flag
# % key: p
# % description: Print the resolved search bounding box and exit
# %end

# %flag
# % key: i
# % description: Import downloaded granules (reflectance with i.hyper.import as raster_3d cubes; gas products as 2D rasters and vector plume outlines)
# %end

# %flag
# % key: r
# % description: Download EMIT L1B at-sensor radiance (RAD) and observation geometry (OBS) instead of surface reflectance
# % guisection: Radiance
# %end

# %flag
# % key: m
# % description: Download EMIT L2B methane (CH4) products instead of surface reflectance
# % guisection: Gas
# %end

# %flag
# % key: c
# % description: Download EMIT L2B carbon dioxide (CO2) products instead of surface reflectance
# % guisection: Gas
# %end

# %option
# % key: gas_products
# % type: string
# % required: no
# % multiple: yes
# % options: enhancement,plumes
# % answer: enhancement,plumes
# % description: Gas products to download with -m/-c
# % descriptions: enhancement;Scene-wide enhancement map with sensitivity and uncertainty layers (ENH);plumes;Detected plume complexes, raster plus GeoJSON outline and attributes (PLM)
# % guisection: Gas
# %end

# %option
# % key: composites
# % type: string
# % required: no
# % multiple: yes
# % options: rgb,cir,swir_agriculture,swir_geology
# % description: Composites to generate during import (forwarded to i.hyper.import; only used with -i)
# % guisection: Import
# %end

# %option
# % key: composites_custom
# % type: string
# % required: no
# % description: Wavelengths for a custom composite, e.g. 850,1650,660 (forwarded to i.hyper.import; only used with -i)
# % guisection: Import
# %end

# %option
# % key: strength
# % type: integer
# % required: no
# % answer: 96
# % description: Cropping intensity for composites - upper brightness level (forwarded to i.hyper.import; only used with -i)
# % guisection: Import
# %end

# %flag
# % key: n
# % description: Record full source-band validity in bands.validity instead of nulling bad bands (forwarded to i.hyper.import; only used with -i)
# % guisection: Import
# %end

# %option
# % key: strds
# % type: string
# % required: no
# % multiple: no
# % description: Name for a space-time dataset of imported maps (requires -i): a str3ds of reflectance cubes, or with -m/-c one strds per gas product, suffixed e.g. _ch4enh
# % guisection: Import
# %end

# %option
# % key: project
# % type: string
# % required: no
# % multiple: no
# % description: Name of a new GRASS project/location to create for the downloaded/imported data (default: use the project/mapset this module was launched from)
# % guisection: Project
# %end

# %option
# % key: dbase
# % type: string
# % required: no
# % multiple: no
# % description: GRASS database directory in which to create a new project (default: the current GISDBASE); only used with project=
# % guisection: Project
# %end

# %option
# % key: epsg
# % type: integer
# % required: no
# % answer: 4326
# % description: EPSG code for a new project's CRS (EMIT L2A reflectance is delivered orthorectified on a WGS84 geographic grid); only used with project=
# % guisection: Project
# %end

from __future__ import annotations

import email.utils
import errno
import http.client
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import grass.script as gs

CMR_URL = "https://cmr.earthdata.nasa.gov/search/granules.json"
LPDAAC_HOST = "lpdaac.earthdatacloud.nasa.gov"

# EMIT L1B at-sensor radiance collection: each granule is one scene holding a
# radiance NetCDF (RAD) and an observation geometry NetCDF (OBS).
L1B_RADIANCE = "EMITL1BRAD"

# EMIT granule file names, in both shapes the archive mixes: V002 omits the
# orbit and scene suffix that V001 carries, so the acquisition timestamp is
# the only field that identifies a scene across versions.
#   EMIT_L1B_RAD_002_20250601T064340.nc
#   EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc
EMIT_NAME_RE = re.compile(
    r"^EMIT_(?P<level>L\d[A-Z])_(?P<product>[A-Z0-9]+)_(?P<version>\d{3})_"
    r"(?P<acq>\d{8}T\d{6})(?:_\d+_\d+)?(?P<ext>\.[A-Za-z0-9.]+)$"
)

# EMIT L2B greenhouse gas collections, per gas and per product. Each
# enhancement (ENH) granule is one scene holding single-band GeoTIFFs for the
# enhancement, its sensitivity (SENS) and its uncertainty (UNCERT); each plume
# (PLM) granule is one plume complex: a single-band GeoTIFF plus a GeoJSON
# outline carrying the plume attributes (PLMMETA).
GAS_COLLECTIONS = {
    "ch4": {"enhancement": "EMITL2BCH4ENH", "plumes": "EMITL2BCH4PLM"},
    "co2": {"enhancement": "EMITL2BCO2ENH", "plumes": "EMITL2BCO2PLM"},
}

# ---------------------------------------------------------------------------
# Region / search bounding box (always read from the *calling* session's own
# current region, regardless of whether output goes to that same project or
# a brand new one -- mirrors r.in.sentinel's convention of always trusting
# the caller's g.region as the area of interest).
# ---------------------------------------------------------------------------


def get_region_bbox_latlon() -> tuple[float, float, float, float]:
    """Return (west, south, east, north) of the current region in WGS84.

    g.region -b always reports ll_n/ll_s/ll_w/ll_e (reprojected WGS84
    corners) regardless of whether the current project is itself
    geographic or projected, so no separate branching is needed the way
    r.in.sentinel's centre-based helper requires.
    """
    region = gs.parse_command("g.region", flags="pb", format="shell")
    return (
        float(region["ll_w"]),
        float(region["ll_s"]),
        float(region["ll_e"]),
        float(region["ll_n"]),
    )


def lon_boxes(bbox):
    """Split a box that crosses the antimeridian into two.

    g.region -b reports a region that crosses the antimeridian with west
    greater than east (e.g. west=179.8, east=-178.3 over Fiji).
    """
    west, south, east, north = bbox
    if west <= east:
        return [bbox]
    return [(west, south, 180.0, north), (-180.0, south, east, north)]


def ring_x(lons, ref):
    """Continuous ring longitudes, shifted as a whole next to ref.

    Each vertex is unwrapped against the previous one, so a footprint that
    crosses the antimeridian stays in one piece instead of becoming a band
    around the globe; the ring is then moved by a whole turn so that its
    centre lies within 180 degrees of ref.
    """
    xs = [lons[0]]
    for x in lons[1:]:
        xs.append(x - 360.0 * round((x - xs[-1]) / 360.0))
    centre = sum(xs) / len(xs)
    shift = 360.0 * round((ref - centre) / 360.0)
    return [x + shift for x in xs]


# ---------------------------------------------------------------------------
# NASA CMR search
# ---------------------------------------------------------------------------


def granule_names(options) -> tuple:
    """Return the granules= option as a tuple of substrings, empty if unset.

    The parser hands a multiple option back as a comma-separated string.
    """
    return tuple(
        n.strip() for n in (options.get("granules") or "").split(",") if n.strip()
    )


def fetch_granules(
    short_name,
    bbox,
    start,
    end,
    clouds=None,
    page_size=100,
    newest_only=True,
    names=None,
    version="latest",
):
    """Query NASA CMR for granules of short_name intersecting bbox/date range.

    Parameters
    ----------
    short_name : str
    bbox : tuple of (west, south, east, north)
    start, end : str (YYYY-MM-DD)
    clouds : int or None
        Maximum cloud-cover percentage filter (applied client-side: CMR's
        granule.json response includes a top-level 'cloud_cover' field but
        the search API itself has no cloud-cover query parameter for this
        collection).
    newest_only : bool
        Whether the version filter applies at all. Must be False for plume
        complexes, several of which share one acquisition time, so that
        keeping one granule per acquisition would discard real plumes.
    version : str
        Which collection version of each acquisition to keep: "latest" (the
        default), "all", or an explicit token such as "002". Applied before
        the cloud filter, since versions of one acquisition report different
        cloud cover and the newest is the reference.

    Returns
    -------
    list of dict
        Raw CMR granule entries.
    """
    granules, seen = [], set()
    # A region across the antimeridian is searched as two boxes.
    for west, south, east, north in lon_boxes(bbox):
        bbox_str = f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}"
        base_params = (
            f"short_name={short_name}"
            f"&bounding_box={bbox_str}"
            f"&temporal={start}T00:00:00Z,{end}T23:59:59Z"
            f"&page_size={page_size}"
            f"&sort_key=start_date"
        )
        for page in range(1, 50):
            url = f"{CMR_URL}?{base_params}&page_num={page}"
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    data = json.load(r)
            except Exception as e:
                gs.fatal(f"NASA CMR search failed: {e}")
            entries = data.get("feed", {}).get("entry", [])
            if not entries:
                break
            for g in entries:
                key = g.get("id") or g.get("title")
                if key not in seen:
                    seen.add(key)
                    granules.append(g)
            gs.verbose(f"CMR page {page}: {len(entries)} granule(s)")
            if len(entries) < page_size:
                break
            time.sleep(0.2)
    granules.sort(key=lambda g: g.get("time_start", ""))

    if granules:
        gs.message(f"  CMR offers: {describe_versions(granules)}")

    want = version if newest_only else "all"
    if granules:
        before, offered = len(granules), version_counts(granules)
        granules = select_versions(granules, want)
        if want not in ("latest", "all") and not granules:
            # An explicit version that matched nothing is a mistake worth
            # reporting with the versions that do exist, rather than an empty
            # result the operator has to diagnose.
            gs.warning(
                "No %s granule carries collection version <%s>. CMR offers: %s."
                % (short_name, want, ", ".join(f"V{v}" for v in sorted(offered)))
            )
        elif len(granules) < before:
            gs.verbose(
                f"Version filter ({want}): {before} -> {len(granules)} "
                f"granule(s); keeping {describe_versions(granules)}"
            )

    if clouds is not None:
        before = len(granules)
        granules = [g for g in granules if int(g.get("cloud_cover", 0) or 0) <= clouds]
        gs.verbose(
            f"Cloud filter (<= {clouds}%): {before} -> {len(granules)} granule(s)"
        )

    #  A named-granule filter, applied after the version and cloud filters so
    #  that it selects from what those left. It is a substring test, because an
    #  acquisition timestamp identifies a scene across collection versions
    #  while the full granule title does not: V001 titles carry _<orbit>_<scene>
    #  suffixes and V002 titles do not.
    if names:
        before = len(granules)
        granules = [g for g in granules if any(n in g.get("title", "") for n in names)]
        gs.verbose(
            "Name filter (%s): %d -> %d granule(s)"
            % (",".join(names), before, len(granules))
        )
        unmatched = [
            n for n in names if not any(n in g.get("title", "") for g in granules)
        ]
        if unmatched:
            gs.warning(
                "No %s granule matches: %s. Nothing will be downloaded for"
                " those names. Check them against a -l listing."
                % (short_name, ", ".join(unmatched))
            )

    granules = _filter_by_true_footprint(granules, bbox)

    return granules


def _filter_by_true_footprint(granules, bbox):
    """Drop granules whose actual flight-swath footprint polygon (CMR's own
    'polygons' field) does not intersect the search bbox.

    CMR's bounding_box= search matches a granule whenever its *rectangular*
    spatial extent overlaps the query box -- but EMIT is acquired along
    diagonal ISS flight lines, so the true footprint is a rotated strip
    within that rectangle. A granule can therefore satisfy the rectangle
    test while its real swath misses the query area entirely (observed in
    practice: a granule whose bounding rectangle covered a study area, but
    whose swath's actual GLT coverage there was 100% fill/no-data). Since
    CMR already returns each granule's true footprint polygon at no extra
    request cost, cross-check it here rather than silently trusting the
    coarser rectangle match.
    """
    try:
        from shapely.geometry import Polygon, box
    except ImportError:
        gs.warning(
            "Python package 'shapely' not found: skipping true-footprint "
            "cross-check (a granule may pass the coarser CMR bounding-box "
            "match while its actual diagonal-swath coverage misses the "
            "search area -- verify results with -p/-l or a GIS before "
            "committing to a multi-GB download). Install with: pip install shapely"
        )
        return granules

    west, south, east, north = bbox
    if east < west:
        # Across the antimeridian: carry the east edge beyond 180 degrees.
        east += 360.0
    aoi_box = box(west, south, east, north)
    centre = (west + east) / 2.0
    kept = []
    for g in granules:
        polys = g.get("polygons")
        if not polys:
            kept.append(g)  # no footprint info: fall back to trusting CMR
            continue
        try:
            ring = polys[0][0].split()
            lats = [float(ring[i]) for i in range(0, len(ring), 2)]
            lons = ring_x([float(ring[i + 1]) for i in range(0, len(ring), 2)], centre)
            footprint = Polygon(list(zip(lons, lats)))
            if footprint.intersects(aoi_box):
                kept.append(g)
            else:
                gs.verbose(
                    f"  [drop] {g.get('title', '?')}: bounding-box match but "
                    f"true footprint does not intersect the search area"
                )
        except Exception as exc:
            gs.verbose(f"  Could not parse footprint for {g.get('title', '?')}: {exc}")
            kept.append(g)  # unparseable: fall back to trusting CMR

    dropped = len(granules) - len(kept)
    if dropped:
        gs.message(
            f"True-footprint check: dropped {dropped} granule(s) that matched "
            f"the search bounding box but whose actual diagonal-swath coverage "
            f"misses the area (rectangle-vs-polygon false positive)."
        )
    return kept


def granule_datetime(entry) -> datetime:
    """Parse a CMR granule entry's acquisition start time."""
    ts = entry["time_start"].replace("Z", "+00:00")
    return datetime.fromisoformat(ts)


#  The L2A granule ships three NetCDF files under one CMR entry. The marker
#  in the file name is what distinguishes them; RFL is identified by NOT being
#  one of the companions, because its own name carries no extra marker.
L2A_ASSET_MARKERS = {"mask": "_MASK_", "uncert": "_RFLUNCERT_"}


def l2a_asset_kind(fname) -> str:
    """Which L2A asset a file name belongs to.

    :param fname: an L2A NetCDF file name.
    :return: "mask", "uncert", or "rfl" for anything carrying neither
        companion marker, the reflectance having no marker of its own.
    """
    return next((k for k, mark in L2A_ASSET_MARKERS.items() if mark in fname), "rfl")


def granule_l2a_urls(entry, assets=("rfl",)) -> list[str]:
    """Direct-access HTTPS URLs of the requested files of an L2A granule.

    One CMR entry carries the reflectance (RFL), the cloud/cirrus/water mask
    with its AOD550 and water-vapour layers (MASK), and the reflectance
    uncertainty (RFLUNCERT). Only RFL is wanted for a spectral cube, and it is
    the only one i.hyper.import reads, so it is the default.

    The MASK is worth asking for on its own: at about 47 MB against the
    reflectance's 1.7 GB it is the cheap way to screen an archive before
    committing to the cubes, and it carries the only per-pixel aerosol and
    water-vapour fields EMIT publishes.
    """
    wanted = tuple(assets) or ("rfl",)
    urls = []
    for link in entry.get("links", []):
        href = link.get("href", "")
        if "data#" not in link.get("rel", ""):
            continue
        if LPDAAC_HOST not in href or not href.endswith(".nc"):
            continue
        fname = href.split("/")[-1]
        if l2a_asset_kind(fname) in wanted:
            urls.append(href)
    return urls


def granule_rfl_url(entry) -> str | None:
    """The granule's reflectance URL, or None. Kept for callers wanting one."""
    urls = granule_l2a_urls(entry, ("rfl",))
    return urls[0] if urls else None


def granule_gas_urls(entry) -> list[str]:
    """Return the direct-access HTTPS URLs of every data file (GeoTIFF and
    GeoJSON) of an EMIT L2B gas granule.

    The browse PNG and the .cmr.json granule record are not "data#" links,
    so they are left out.
    """
    urls = []
    for link in entry.get("links", []):
        href = link.get("href", "")
        if "data#" not in link.get("rel", "") or LPDAAC_HOST not in href:
            continue
        if href.endswith((".tif", ".json")) and not href.endswith(".cmr.json"):
            urls.append(href)
    return urls


def granule_radiance_urls(entry) -> list[str]:
    """Return the direct-access HTTPS URLs of an EMIT L1B granule's NetCDF
    files: the at-sensor radiance (RAD) and the observation geometry (OBS,
    solar and view angles and path length)."""
    return [
        link["href"]
        for link in entry.get("links", [])
        if "data#" in link.get("rel", "")
        and LPDAAC_HOST in link.get("href", "")
        and link["href"].endswith(".nc")
    ]


def granule_version(entry) -> str:
    """Return the collection version token of a CMR granule entry, e.g. "002".

    :param entry: raw CMR granule entry
    :return: the three-digit version field of the granule title
    """
    return entry["title"].split("_")[3]


def version_counts(granules) -> dict:
    """Return how many of the granules carry each collection version.

    :param granules: CMR granule entries
    :return: dict mapping version token to granule count
    """
    counts = {}
    for g in granules:
        token = granule_version(g)
        counts[token] = counts.get(token, 0) + 1
    return counts


def describe_versions(granules) -> str:
    """Return a human-readable summary of the collection versions present,
    e.g. "V001 x 63, V002 x 90"."""
    return ", ".join(f"V{v} x {n}" for v, n in sorted(version_counts(granules).items()))


def select_versions(granules, version):
    """Keep the granules matching the requested collection version.

    :param granules: CMR granule entries
    :param version: "latest" for the newest version of each acquisition,
        "all" for every version, or an explicit token such as "002"
    :return: the granules kept, sorted by acquisition time
    """
    if version == "all":
        return granules
    if version == "latest":
        return latest_versions(granules)
    kept = [g for g in granules if granule_version(g) == version]
    return sorted(kept, key=lambda g: g["time_start"])


def granule_identity(name):
    """Return (product, version, acquisition) of an EMIT granule file name.

    The product combines the processing level and the product token, so that
    a RAD file is never confused with the OBS file of the same overpass.

    :param name: granule file name, in either the V001 or the V002 shape
    :return: tuple of (product, version, acquisition timestamp), or None if
        the name is not an EMIT granule name
    """
    m = EMIT_NAME_RE.match(name)
    if m is None:
        return None
    return (f"{m['level']}_{m['product']}", m["version"], m["acq"])


def existing_other_version(dest: Path):
    """Return a granule already on disk holding the same product and
    acquisition as dest under a different collection version, or None.

    LP DAAC reprocesses EMIT from V001 to V002 one acquisition at a time, and
    the two versions have different file names, so a cache keyed on the file
    name alone does not recognise a scene it already holds: a re-run after a
    reprocessing fetches those multi-GB granules a second time. Matching on
    the acquisition timestamp instead makes the cache see them.

    :param dest: path the download would be written to
    :return: the newest matching path already present, or None
    """
    identity = granule_identity(dest.name)
    if identity is None:
        return None
    product, _version, acq = identity
    best, best_version = None, None
    for other in dest.parent.glob(f"EMIT_{product}_*_{acq}*{dest.suffix}"):
        if other.name == dest.name or not other.is_file():
            continue
        try:
            if other.stat().st_size == 0:
                continue
        except OSError:
            continue
        found = granule_identity(other.name)
        if found is None or found[0] != product or found[2] != acq:
            continue
        if best_version is None or found[1] > best_version:
            best, best_version = other, found[1]
    return best


def latest_versions(granules):
    """Keep only the newest collection version of each acquisition.

    CMR returns every version of a collection, and EMIT L1B radiance and L2A
    reflectance are being reprocessed from V001 to V002 (whose granule titles
    also drop the orbit and scene suffix), so one overpass can match twice;
    downloading both would fetch the same multi-GB scene twice, and both
    would get the same timestamp-based map name on import.
    """
    newest = {}
    for g in granules:
        version = g["title"].split("_")[3]
        kept = newest.get(g["time_start"])
        if kept is None or version > kept["title"].split("_")[3]:
            newest[g["time_start"]] = g
    return sorted(newest.values(), key=lambda g: g["time_start"])


def gas_layer(fname) -> str:
    """Return the lower-case layer token of an EMIT L2B gas file name, e.g.
    ch4enh, ch4sens, ch4uncert, ch4plm or ch4plmmeta for
    EMIT_L2B_CH4SENS_002_<time>_<orbit>_<scene>.tif."""
    return fname.split("_")[2].lower()


def gas_map_name(prefix, fname, acq_time, plume_id=None) -> str:
    """Build the GRASS map name of one gas file.

    Plume complexes get their plume ID appended, since one overpass can
    detect several of them; a plume's GeoJSON outline shares the name of its
    raster (the vector and raster maps are separate element types).
    """
    layer = gas_layer(fname).removesuffix("meta")
    name = f"{prefix}_{layer}_{acq_time.strftime('%Y%m%dT%H%M%S')}"
    if plume_id:
        name += f"_{plume_id}"
    return name


# ---------------------------------------------------------------------------
# Earthdata authentication + download
# ---------------------------------------------------------------------------


def load_token(token_opt, output_dir) -> str:
    token = (token_opt or "").strip()
    if not token:
        token = os.environ.get("EARTHDATA_TOKEN", "").strip()
    if not token:
        token_file = Path(output_dir) / "TOKEN"
        if token_file.exists():
            token = token_file.read_text().strip()
    if not token:
        gs.fatal(
            "No NASA Earthdata token found. Provide token=, set the "
            "EARTHDATA_TOKEN environment variable, or write it to "
            f"{Path(output_dir) / 'TOKEN'}. Generate one at "
            "https://urs.earthdata.nasa.gov (User Profile -> Generate Token)."
        )
    return token


def setup_auth(token):
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(),
        urllib.request.HTTPRedirectHandler(),
    )
    opener.addheaders = [
        ("User-Agent", "r.in.emit/1.0"),
        ("Authorization", f"Bearer {token}"),
    ]
    urllib.request.install_opener(opener)


# Transient failures worth another attempt: 408 request timeout, 425 too
# early, 429 too many requests, and the 5xx family, which are the server or
# the path to it failing rather than the request being wrong. A 401, 403 or
# 404 is answered the same way however often it is asked, so retrying one
# would only delay the report that the token is wrong or the granule is gone.
RETRY_HTTP = frozenset((408, 425, 429, 500, 502, 503, 504, 509))
RETRY_ATTEMPTS = 5
RETRY_BASE_S = 5.0
RETRY_CAP_S = 300.0

#  Within-file byte progress is written at this step, in percent. G_percent()
#  writes whether or not anything is watching, so one detached archive sweep
#  put 12,802 lines and 266 kB of ticks into its log. The step is coarsened
#  rather than silenced off a terminal, because an unattended run is exactly
#  when the MetaMonitor bar is the only view of progress there is
#  (https://github.com/YannChemin/MetaMonitor); it still advances ten times
#  per granule instead of fifty.
BYTE_PERCENT_STEP = 2 if sys.stderr.isatty() else 10

#  A partial download is resumed with a Range request. The granule's
#  validator -- its ETag, or its Last-Modified date if it has no ETag -- is
#  kept beside the partial file so that a resume can be attempted in a LATER
#  run of this module and not only in a later attempt of the same one. Without
#  the validator a resume is refused outright and the partial is discarded,
#  because appending the tail of one file to the head of another produces a
#  granule that is the right length, passes every check here, and is corrupt.
#  If-Range makes the server enforce that: it sends the range only if the
#  object still matches, and the whole file otherwise.
#  416 means the partial is already as long as, or longer than, the object:
#  a truncated object on the server, or a partial from a different granule.
#  Discard and fetch from the first byte rather than treat it as transient.
HTTP_RANGE_NOT_SATISFIABLE = 416


def retry_after_seconds(exc) -> float | None:
    """Reads the Retry-After header of a failed response.

    Both forms the header may legally take are accepted, a number of
    seconds and an HTTP date, because servers use both.

    :param exc: the urllib HTTPError whose headers are read
    :return: the delay the server asked for in seconds, or None if it asked
        for none or the header could not be parsed
    """
    headers = getattr(exc, "headers", None)
    raw = (headers.get("Retry-After") or "").strip() if headers else ""
    if not raw:
        return None
    if raw.isdigit():
        return float(raw)
    try:
        when = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max((when - datetime.now(timezone.utc)).total_seconds(), 0.0)


def backoff_delay(attempt: int, retry_after: float | None = None) -> float:
    """Computes how long to wait before the next download attempt.

    The delay grows exponentially, to spread the retries over the minutes a
    transient server fault usually lasts. It is jittered because one outage
    fails several granules at once: without jitter every retry of that
    outage would land on the server in the same instant. A Retry-After
    header overrides the computed value, since the server knows better than
    this function when it will be ready.

    :param attempt: number of the attempt that just failed, counting from 1
    :param retry_after: delay the server requested, if it requested one
    :return: delay in seconds, never longer than RETRY_CAP_S
    """
    if retry_after is not None:
        return min(max(retry_after, 1.0), RETRY_CAP_S)
    nominal = min(RETRY_BASE_S * 2 ** (attempt - 1), RETRY_CAP_S)
    return min(nominal * (0.5 + random.random()), RETRY_CAP_S)


def part_meta_path(tmp: Path) -> Path:
    """Where the validator of a partial download is remembered."""
    return tmp.with_name(tmp.name + ".meta")


def read_part_meta(tmp: Path) -> dict:
    """The remembered validator of a partial download, or {} if there is none.

    An unreadable or malformed sidecar is treated as absent rather than
    raising: the cost is re-fetching one granule from the first byte, and the
    alternative is a module that cannot run because a stray file is corrupt.
    """
    meta = part_meta_path(tmp)
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_part_meta(tmp: Path, validator: str, total: int) -> None:
    """Remembers what the partial file is a part of."""
    try:
        part_meta_path(tmp).write_text(
            json.dumps({"validator": validator, "total": total}),
            encoding="utf-8",
        )
    except OSError:
        #  Losing the sidecar costs a restart, not correctness: without it the
        #  next attempt refuses to resume.
        pass


def discard_partial(tmp: Path) -> None:
    """Removes a partial download and its sidecar, if either is there."""
    for path in (tmp, part_meta_path(tmp)):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            gs.warning(f"could not remove {path.name}: {e}")


def resume_point(tmp: Path) -> tuple:
    """How far a partial download got, and what it is a part of.

    :param tmp: the partial file
    :return: (bytes already held, validator to send as If-Range), or (0, "")
        when there is nothing safe to resume from
    """
    if not tmp.exists():
        return 0, ""
    have = tmp.stat().st_size
    if have <= 0:
        return 0, ""
    validator = str(read_part_meta(tmp).get("validator") or "")
    if not validator:
        #  Nothing to prove the bytes belong to this object. Resuming anyway
        #  is how a corrupt granule of exactly the right length gets made.
        gs.verbose(
            f"  [part] {tmp.name}: {have} byte(s) held but no validator; "
            "fetching from the first byte"
        )
        discard_partial(tmp)
        return 0, ""
    return have, validator


def content_range_total(headers) -> int:
    """The object's full length, from a Content-Range header.

    :param headers: the response headers
    :return: the total length, or 0 if the header is absent or unparsable
    """
    raw = (headers.get("Content-Range") or "").strip()
    m = re.match(r"bytes\s+\d+-\d+/(\d+)$", raw)
    return int(m.group(1)) if m else 0


def fetch_once(url, tmp: Path) -> None:
    """Makes one download attempt, continuing a partial file if there is one.

    Any failure is raised rather than reported, so that the caller decides
    whether it is worth another attempt. A response that stops short of its
    declared length raises too: a short read that went unnoticed would be
    renamed into place and read later as a valid but incomplete granule.
    Progress is reported through gs.percent(), which the MetaMonitor GRASS
    shim forwards to the user's progress monitor
    (https://github.com/YannChemin/MetaMonitor).

    Bytes already held are asked for with a Range request, so a granule that
    failed at nine tenths costs the last tenth and not the whole file again.
    An EMIT granule is hundreds of megabytes to a few gigabytes, and on a slow
    line restarting one is the difference between a sweep that finishes
    overnight and one that never does.

    The resume is only attempted when the partial file's validator is known
    (see :func:`resume_point`), and it is sent as If-Range, so the SERVER
    decides whether the bytes still belong together. A server that has no
    range support, or whose copy has changed, answers 200 with the whole
    object; that is handled by truncating and starting again rather than by
    appending, which would splice two different files into one of exactly the
    right length.

    :param url: granule URL to read
    :param tmp: partial file to write the bytes to
    """
    have, validator = resume_point(tmp)
    headers = {}
    if have:
        headers["Range"] = f"bytes={have}-"
        headers["If-Range"] = validator
    request = urllib.request.Request(url, headers=headers)

    with urllib.request.urlopen(request, timeout=120) as r:
        #  A 206 carries Content-Range; some stand-ins and proxies omit the
        #  status but still send the header, so either is taken as proof the
        #  range was honoured, and neither is assumed.
        status = getattr(r, "status", None) or getattr(r, "code", None)
        ranged = status == 206 or bool(content_range_total(r.headers))
        if have and not ranged:
            gs.verbose(
                f"  [part] {tmp.name}: the server sent the whole object "
                "rather than the requested range; starting again"
            )
            have = 0
        declared = (r.headers.get("Content-Length") or "").strip()
        if ranged:
            #  Content-Length is the length of the RANGE, so the object's own
            #  length comes from Content-Range.
            total = content_range_total(r.headers) or (
                have + int(declared) if declared.isdigit() else 0
            )
        else:
            total = int(declared) if declared.isdigit() else 0

        now = r.headers.get("ETag") or r.headers.get("Last-Modified") or ""
        if total and now:
            #  Written before a single byte, so that a failure one chunk in
            #  still leaves a resumable partial behind.
            write_part_meta(tmp, now, total)

        got = have
        with open(tmp, "ab" if have else "wb") as out:
            while True:
                chunk = r.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                got += len(chunk)
                if total:
                    gs.percent(got, total, BYTE_PERCENT_STEP)
        if total and got != total:
            raise OSError(f"truncated: {got} of {total} bytes received")
    if total:
        gs.percent(1, 1, 1)


def download_file(url, dest: Path) -> bool:
    """Download url to dest unless dest already exists and is non-empty
    (skip, not re-download) -- EMIT granules are large (hundreds of MB to a
    few GB), so a persistent, resumable-by-skip local cache is the sane
    default; use --overwrite to force a re-download.

    A transient failure is retried with exponential backoff. Over a run of
    a hundred granules on a slow line, one HTTP 502 or reset connection
    would otherwise leave a permanent hole in the archive, and the module
    would move on to the next granule without the operator noticing until
    the counts were compared. A permanent failure is still reported at
    once, because no number of attempts will change the answer.

    Each attempt CONTINUES the partial file rather than starting the granule
    again, and the partial survives a run that gives up, so re-running the
    module tomorrow resumes rather than refetches. Only a permanent failure
    or a server that restarts the transfer discards it. The partial is never
    renamed into place, so a half-granule cannot be read as a whole one.

    The cache matches on the acquisition timestamp, not on the file name, so
    an acquisition already held under another collection version counts as
    present. Without that, a re-run after an LP DAAC reprocessing fetches
    those granules again under their new names, which on one Sharjah archive
    cost 22 GB over a night on an ADSL line.

    :param url: granule URL to read
    :param dest: final path to rename the completed download to
    :return: True if dest now holds the granule, False if it does not
    """
    if dest.exists() and dest.stat().st_size > 0 and not gs.overwrite():
        gs.verbose(f"  [skip] {dest.name} (already downloaded)")
        return True

    held = existing_other_version(dest)
    if held is not None and not gs.overwrite():
        # Reported rather than passed over in silence: the archive is left on
        # an older processing of this scene, which is a choice the operator
        # may not want. --overwrite fetches the offered version instead.
        on_disk = granule_identity(held.name)[1]
        offered = granule_identity(dest.name)[1]
        gs.warning(
            f"  [skip] {dest.name}: this acquisition is already held as "
            f"{held.name} (V{on_disk} on disk, V{offered} offered). Use "
            f"--overwrite to replace it with V{offered}."
        )
        return True

    tmp = dest.with_suffix(dest.suffix + ".part")
    for attempt in range(1, RETRY_ATTEMPTS + 1):
        if attempt == 1:
            gs.message(f"  [fetch] {dest.name} ...")
        else:
            gs.message(
                f"  [fetch] {dest.name} (attempt {attempt}/{RETRY_ATTEMPTS}) ..."
            )
        wait = 0.0
        try:
            fetch_once(url, tmp)
        except urllib.error.HTTPError as e:
            reason = f"HTTP {e.code}"
            if e.code == HTTP_RANGE_NOT_SATISFIABLE:
                #  The bytes held are as long as the object, or longer. Either
                #  way they are not a prefix of it, so there is nothing to
                #  resume from; fetching from the first byte is worth one
                #  attempt and is not a server fault.
                gs.verbose(
                    f"  [part] {dest.name}: held bytes do not fit the object; "
                    "fetching from the first byte"
                )
                discard_partial(tmp)
                reason = "HTTP 416 (partial discarded)"
                transient = True
                wait = 0.0
            else:
                transient = e.code in RETRY_HTTP
                if transient:
                    wait = backoff_delay(attempt, retry_after_seconds(e))
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            reason = str(e) or type(e).__name__
            # A full disk is an OSError like any other here, but no amount
            # of waiting frees space, so it is reported straight away.
            transient = not (isinstance(e, OSError) and e.errno == errno.ENOSPC)
            if transient:
                wait = backoff_delay(attempt)
        except Exception as e:  # noqa: BLE001
            # Anything unforeseen is reported, not retried, and does not
            # abort the whole run: one unreadable granule out of a hundred
            # should not lose the other ninety-nine.
            reason = f"{type(e).__name__}: {e}"
            transient = False
        else:
            part_meta_path(tmp).unlink(missing_ok=True)
            tmp.rename(dest)
            gs.verbose(f"  [fetch] {dest.name}: {dest.stat().st_size / 1e6:.1f} MB")
            return True

        if not transient:
            discard_partial(tmp)
            gs.warning(f"  [fail] {dest.name}: {reason} (not retried)")
            return False
        if attempt == RETRY_ATTEMPTS:
            held = tmp.stat().st_size if tmp.exists() else 0
            if held:
                #  Kept deliberately. Re-running the module continues from
                #  here, which is the whole point of the Range support: on an
                #  ADSL line a 2 GB granule that dies at nine tenths used to
                #  cost 2 GB again on the next run, five times over.
                gs.warning(
                    f"  [fail] {dest.name}: {reason}; gave up after "
                    f"{RETRY_ATTEMPTS} attempts, keeping {held / 1e6:.1f} MB "
                    "to resume from on the next run"
                )
            else:
                gs.warning(
                    f"  [fail] {dest.name}: {reason}; gave up after "
                    f"{RETRY_ATTEMPTS} attempts"
                )
            return False
        gs.warning(f"  [retry] {dest.name}: {reason}; next attempt in {wait:.0f} s")
        time.sleep(wait)
    return False


# ---------------------------------------------------------------------------
# Target project/mapset (default: the project this module was launched
# from; optionally a brand new one)
# ---------------------------------------------------------------------------


def resolve_target_environment(project, dbase, epsg):
    """Returns (env, gisrc_to_clean_up).

    env=None means "use the calling process's own GRASS session, as-is"
    (the default operation the task calls for). When project= is given, a
    new location is created (grass.script.create_project) and a separate
    environment pointing at its PERMANENT mapset is returned instead, so
    every subsequent gs.run_command(..., env=env) call in this script
    targets the new project without disturbing the caller's own session.
    """
    if not project:
        return None, None

    genv = gs.gisenv()
    dbase = dbase or genv["GISDBASE"]
    project_path = Path(dbase) / project

    if project_path.exists():
        gs.message(f"Project '{project}' already exists at {project_path} — using it.")
    else:
        gs.message(f"Creating new project '{project}' (EPSG:{epsg}) at {dbase}…")
        gs.create_project(path=dbase, name=project, epsg=epsg)

    gisrc, env = gs.create_environment(dbase, project, "PERMANENT")
    return env, gisrc


# ---------------------------------------------------------------------------
# Import via i.hyper.import + timestamp + STR3DS
# ---------------------------------------------------------------------------


def import_granule(nc_path, map_name, options, flags, env, extra_flags=""):
    """Import one downloaded EMIT RFL or RAD granule as a raster_3d cube via
    i.hyper.import, in the target environment (current project or the new
    one resolved by resolve_target_environment). extra_flags are added to
    the i.hyper.import flags."""
    existing = gs.list_grouped("raster_3d", env=env).get(
        gs.gisenv(env=env)["MAPSET"], []
    )
    if map_name in existing and not gs.overwrite():
        gs.message(f"  [skip] {map_name} already imported (use --overwrite to redo).")
        return False

    kwargs = dict(
        input=str(nc_path),
        product="emit",
        output=map_name,
        strength=options.get("strength", "96") or "96",
        quiet=True,
    )
    if options.get("composites"):
        kwargs["composites"] = options["composites"]
    if options.get("composites_custom"):
        kwargs["composites_custom"] = options["composites_custom"]
    import_flags = ("n" if flags.get("n") else "") + extra_flags

    gs.message(f"  Importing {map_name} via i.hyper.import…")
    try:
        gs.run_command("i.hyper.import", flags=import_flags, env=env, **kwargs)
        return True
    except Exception as e:
        gs.warning(f"  i.hyper.import failed for {map_name}: {e}")
        return False


def hyper_import_can_crop() -> bool:
    """Return True if the installed i.hyper.import has the -r flag (limit an
    EMIT import to the current region), which comes with the EMIT reader
    version that reads L1B radiance."""
    try:
        proc = subprocess.run(
            ["i.hyper.import", "--interface-description"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return '<flag name="r">' in proc.stdout


def set_timestamp(map_name, acq_time: datetime, env, module="r3.timestamp"):
    timestamp_str = acq_time.strftime("%d %b %Y %H:%M:%S.%f")[:-3]
    gs.run_command(module, map=map_name, date=timestamp_str, quiet=True, env=env)


def import_gas_file(path: Path, map_name, crop_to_region, env):
    """Import one EMIT L2B gas file into the target environment.

    Every gas GeoTIFF holds a single band (enhancement, sensitivity,
    uncertainty or plume), so it becomes a plain 2D raster map; a plume
    GeoJSON outline becomes a vector map with the plume attributes.

    Returns the element type imported ("raster" or "vector"), or None if the
    map was skipped or its import failed.
    """
    element = "vector" if path.suffix == ".json" else "raster"
    mapset = gs.gisenv(env=env)["MAPSET"]
    existing = gs.list_grouped(element, env=env).get(mapset, [])
    if map_name in existing and not gs.overwrite():
        gs.message(
            "  [skip] <{}> already imported (use --overwrite to redo).".format(map_name)
        )
        return None

    gs.message("  Importing <{}>...".format(map_name))
    try:
        if element == "raster":
            # Scene-wide enhancement layers span the whole ~75 km swath, so
            # they are cropped to the search region; plume rasters are small
            # and kept whole so that no plume is cut at the region edge.
            gs.run_command(
                "r.import",
                input=str(path),
                output=map_name,
                extent="region" if crop_to_region else "input",
                quiet=True,
                env=env,
            )
            gs.raster_history(map_name, overwrite=True, env=env)
        else:
            gs.run_command(
                "v.import", input=str(path), output=map_name, quiet=True, env=env
            )
            gs.vector_history(map_name, replace=True, env=env)
        return element
    except Exception as e:
        gs.warning("  Import failed for <{}>: {}".format(map_name, e))
        return None


def create_strds(strds_name, map_list, title, start, end, env):
    """Create a Space-Time Raster Dataset (strds) of 2D gas rasters, as
    create_str3ds() does for reflectance cubes."""
    gs.message("Creating Space-Time Raster Dataset <{}>...".format(strds_name))
    gs.run_command(
        "t.create",
        type="strds",
        temporaltype="absolute",
        output=strds_name,
        title=title,
        description=f"Imported by r.in.emit from NASA CMR, {start} to {end}",
        overwrite=True,
        quiet=True,
        env=env,
    )
    gs.run_command(
        "t.register",
        type="raster",
        input=strds_name,
        maps=",".join(map_list),
        overwrite=True,
        quiet=True,
        env=env,
    )
    gs.message("STRDS <{}>: {} map(s) registered.".format(strds_name, len(map_list)))


def create_str3ds(strds_name, map_list, short_name, start, end, env):
    """t.create/t.register are invoked as separate module subprocesses
    (via env=, targeting the current or a newly-created project), each of
    which initialises its own temporal DB connection -- unlike
    grass.script.run_command, grass.temporal.init() has no env= parameter
    and is bound to this calling process's own ambient GRASS session, so
    it cannot be used here to target a different one and is not needed:
    t.create/t.register do not depend on this process having called it."""
    gs.message(f"Creating Space-Time 3D Raster Dataset '{strds_name}'…")

    gs.run_command(
        "t.create",
        type="str3ds",
        temporaltype="absolute",
        output=strds_name,
        title=f"EMIT {short_name}",
        description=(
            f"Imported by r.in.emit from NASA CMR ({short_name}), {start} to {end}"
        ),
        overwrite=True,
        quiet=True,
        env=env,
    )
    gs.run_command(
        "t.register",
        type="raster_3d",
        input=strds_name,
        maps=",".join(map_list),
        overwrite=True,
        quiet=True,
        env=env,
    )
    gs.message(f"STR3DS '{strds_name}': {len(map_list)} cube(s) registered.")


def narrow_new_project_region(env, bbox):
    """Set a brand-new project's region to the search AOI before importing.

    A new project's default region has no useful extent (essentially a
    1x1-cell placeholder). Narrowing it first lets region-aware importers
    (i.hyper.import's cropping, r.import extent=region) build only AOI-sized
    arrays instead of full-granule-sized ones.

    The AOI is a WGS84 box. In a projected project (epsg= other than a
    geographic CRS) points along its edges are projected with m.proj, and the
    region is their bounding box at the 60 m EMIT pixel size.
    """
    west, south, east, north = bbox
    if east < west:
        # Across the antimeridian: a geographic region may extend past 180.
        east += 360.0
    latlon = gs.parse_command("g.proj", flags="g", env=env).get("proj") in (
        "ll",
        "longlat",
    )
    if latlon:
        gs.run_command(
            "g.region",
            n=north,
            s=south,
            e=east,
            w=west,
            res="0:00:03.6",
            quiet=True,
            env=env,
        )
        return
    steps = 8
    edge = []
    for i in range(steps + 1):
        lon = west + (east - west) * i / steps
        lat = south + (north - south) * i / steps
        edge += [(lon, south), (lon, north), (west, lat), (east, lat)]
    points = "".join(f"{(lon + 180.0) % 360.0 - 180.0} {lat}\n" for lon, lat in edge)
    proc = gs.start_command(
        "m.proj",
        flags="id",
        input="-",
        separator="space",
        stdin=gs.PIPE,
        stdout=gs.PIPE,
        env=env,
    )
    # GRASS opens the pipes in text mode on recent versions, bytes on older.
    text = getattr(proc, "text_mode", False)
    out = proc.communicate(points if text else points.encode())[0]
    out = out if text else out.decode()
    xy = [
        tuple(map(float, line.split()[:2]))
        for line in out.splitlines()
        if line.strip() and "*" not in line
    ]
    if proc.returncode or not xy:
        gs.fatal("Could not project the search area into the new project")
    xs, ys = [p[0] for p in xy], [p[1] for p in xy]
    gs.run_command(
        "g.region",
        n=max(ys),
        s=min(ys),
        e=max(xs),
        w=min(xs),
        res=60,
        flags="a",
        quiet=True,
        env=env,
    )


def run_products(searches, bbox, output_dir, options, flags):
    """Search, download and optionally import EMIT L1B radiance and/or L2B
    gas products.

    searches is a list of (CMR short_name, kind) pairs, kind being
    "radiance", "enhancement" or "plumes". The cloud filter applies to
    radiance and enhancement scenes only: a plume complex exists only where
    the retrieval already found enough clear pixels to detect it, and its
    CMR cloud cover describes the whole scene, not the plume.

    With -i, each radiance (RAD) file is imported as a raster_3d cube by
    i.hyper.import -r, cropped to the region; the observation geometry (OBS)
    file is downloaded only, since no importer reads it.
    """
    start, end = options["start"], options["end"]
    clouds = int(options["clouds"]) if options["clouds"] else None
    names = granule_names(options)
    version = options.get("version") or "latest"
    prefix = options["output"]
    strds_name = options.get("strds") or None

    targets = []  # (short_name, granule entry, acquisition time, plume ID, URLs)
    for short_name, kind in searches:
        gs.message(
            "Querying NASA CMR for {} granules ({} to {})...".format(
                short_name, start, end
            )
        )
        plumes = kind == "plumes"
        granules = fetch_granules(
            short_name,
            bbox,
            start,
            end,
            None if plumes else clouds,
            newest_only=not plumes,
            names=names,
            version=version,
        )
        gs.message("Found {} {} granule(s).".format(len(granules), short_name))
        if granules:
            gs.message(f"  Selected: {describe_versions(granules)}")
        for g in granules:
            urls = (
                granule_radiance_urls(g) if kind == "radiance" else granule_gas_urls(g)
            )
            if not urls:
                gs.verbose(f"  Skipping {g.get('title', '?')}: no data link found.")
                continue
            plume_id = g["title"].split("_")[-1] if kind == "plumes" else None
            targets.append((short_name, g, granule_datetime(g), plume_id, urls))

    if not targets:
        return 0

    if flags["l"]:
        gs.message("Available granules:")
        for short_name, g, acq_time, plume_id, urls in targets:
            cc = g.get("cloud_cover", "n/a")
            print(
                f"{acq_time.isoformat()}  {short_name}  cloud_cover={cc}%  "
                f"{g['title']}  ({len(urls)} files)"
            )
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    setup_auth(load_token(options.get("token"), output_dir))

    gs.message("Downloading to {}...".format(output_dir))
    downloaded = []  # (path, map name, acquisition time, crop to region)
    for short_name, g, acq_time, plume_id, urls in targets:
        radiance = short_name == L1B_RADIANCE
        year_dir = output_dir / str(acq_time.year)
        year_dir.mkdir(exist_ok=True)
        for url in urls:
            fname = url.split("/")[-1]
            dest = year_dir / fname
            if download_file(url, dest):
                map_name = gas_map_name(prefix, fname, acq_time, plume_id)
                if radiance and gas_layer(fname) == "obs":
                    map_name = None  # Downloaded only: no importer reads OBS.
                downloaded.append((dest, map_name, acq_time, plume_id is None))

    gs.message(
        "Downloaded/available: {} file(s) from {} granule(s).".format(
            len(downloaded), len(targets)
        )
    )
    if not flags["i"]:
        gs.message("Done (download only). Use -i to also import.")
        return 0

    env, gisrc = resolve_target_environment(
        options.get("project") or None,
        options.get("dbase") or None,
        int(options.get("epsg") or "4326"),
    )
    try:
        if env is not None:
            narrow_new_project_region(env, bbox)
        rasters = {}  # layer (e.g. ch4enh) -> list of imported raster maps
        cubes = []  # imported L1B radiance raster_3d maps
        n_vectors = 0
        for path, map_name, acq_time, crop in downloaded:
            if map_name is None:
                gs.verbose(f"  Not imported (no importer): {path.name}")
                continue
            if path.suffix == ".nc":
                # L1B radiance: -r reads only the swath window of the region.
                if import_granule(path, map_name, options, flags, env, "r"):
                    set_timestamp(map_name, acq_time, env)
                    cubes.append(map_name)
                continue
            element = import_gas_file(path, map_name, crop, env)
            if element == "raster":
                set_timestamp(map_name, acq_time, env, module="r.timestamp")
                rasters.setdefault(gas_layer(path.name), []).append(map_name)
            elif element == "vector":
                set_timestamp(map_name, acq_time, env, module="v.timestamp")
                n_vectors += 1

        n_rasters = sum(len(v) for v in rasters.values())
        gs.message(
            "Imported {} radiance cube(s), {} raster map(s) and {} plume "
            "outline vector map(s).".format(len(cubes), n_rasters, n_vectors)
        )

        if env is not None and cubes:
            gs.run_command(
                "g.region", raster_3d=cubes[0], flags="ps", quiet=True, env=env
            )
        elif env is not None and rasters:
            first = next(iter(rasters.values()))[0]
            gs.run_command("g.region", raster=first, flags="ps", quiet=True, env=env)

        if strds_name and cubes:
            create_str3ds(f"{strds_name}_rad", cubes, L1B_RADIANCE, start, end, env)

        if strds_name and rasters:
            for layer, maps in rasters.items():
                create_strds(
                    f"{strds_name}_{layer}",
                    maps,
                    f"EMIT L2B {layer.upper()}",
                    start,
                    end,
                    env,
                )
        elif strds_name and not cubes:
            gs.warning("No maps imported; space-time dataset not created.")
        return 0
    finally:
        if gisrc and os.path.exists(gisrc):
            os.remove(gisrc)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    short_name = options["short_name"]
    start = options["start"]
    end = options["end"]
    clouds_raw = options["clouds"]
    clouds = int(clouds_raw) if clouds_raw else None
    #  The parser hands a multiple option back as a comma-separated string.
    assets = tuple(a for a in (options.get("assets") or "rfl").split(",") if a)
    output_prefix = options["output"]
    output_dir_opt = options.get("output_dir")
    token_opt = options.get("token")

    list_only = flags["l"]
    print_bbox = flags["p"]
    do_import = flags["i"]
    strds_name = options.get("strds") or None
    if strds_name and not do_import:
        gs.fatal(
            "strds= requires -i (imported raster_3d cubes are what get registered)."
        )
    if flags["r"] and do_import and not hyper_import_can_crop():
        # Checked before any download, rather than after fetching several GB.
        gs.fatal(
            "-r with -i needs an i.hyper.import whose EMIT reader imports L1B "
            "radiance and has the -r flag (limit import to the current "
            "region); the installed one does not. Update i.hyper.import, or "
            "run without -i to download only."
        )

    project = options.get("project") or None
    dbase = options.get("dbase") or None
    epsg = int(options.get("epsg") or "4326")

    output_dir = (
        Path(output_dir_opt)
        if output_dir_opt
        else (Path.home() / "RSDATA" / f"EMIT_{output_prefix}")
    )

    # --- Search bounding box, always from the calling session's own region
    gs.message("Determining search bounding box from the current region…")
    bbox = get_region_bbox_latlon()
    west, south, east, north = bbox
    gs.message(
        f"Bounding box (WGS84): w={west:.4f} s={south:.4f} e={east:.4f} n={north:.4f}"
    )

    if print_bbox:
        gs.message(
            f"west={west} south={south} east={east} north={north} "
            f"short_name={short_name} start={start} end={end}"
        )
        return 0

    # --- L1B radiance (-r) and gas products (-m/-c) replace reflectance ----
    searches = [(L1B_RADIANCE, "radiance")] if flags["r"] else []
    for gas, flag in (("ch4", "m"), ("co2", "c")):
        if flags[flag]:
            searches += [
                (GAS_COLLECTIONS[gas][product], product)
                for product in options["gas_products"].split(",")
            ]
    if searches:
        if short_name != "EMITL2ARFL":
            gs.warning(
                "short_name=<{}> is ignored with -r/-m/-c: their own "
                "collections are searched instead.".format(short_name)
            )
        return run_products(searches, bbox, output_dir, options, flags)

    # --- Search CMR --------------------------------------------------------
    gs.message(f"Querying NASA CMR for {short_name} granules ({start} to {end})…")
    granules = fetch_granules(
        short_name,
        bbox,
        start,
        end,
        clouds,
        names=granule_names(options),
        version=options.get("version") or "latest",
    )
    gs.message(f"Found {len(granules)} granule(s).")
    if granules:
        gs.message(f"  Selected: {describe_versions(granules)}")
    if not granules:
        return 0

    #  One entry per FILE, not per granule: assets= may ask for several files
    #  of the same acquisition. Only the reflectance is importable, so the
    #  companions are carried with import=False and skipped at the import step
    #  rather than being silently handed to i.hyper.import.
    targets = []  # (map_name, url, acq_time, granule, importable)
    no_asset = 0
    #  Per requested asset, how many granules actually publish it. A total of
    #  zero is what silently turned "assets=rfl,mask" into "assets=rfl" and
    #  cost a 26 GB reflectance series its per-pixel screening, so it is
    #  counted rather than inferred from the file total.
    per_asset = {a: 0 for a in assets}
    for g in granules:
        urls = granule_l2a_urls(g, assets)
        if not urls:
            no_asset += 1
            gs.verbose(
                f"  Skipping {g.get('title', '?')}: no {'/'.join(assets)}"
                " .nc data link found."
            )
            continue
        acq_time = granule_datetime(g)
        map_name = f"{output_prefix}_{acq_time.strftime('%Y%m%dT%H%M%S')}"
        for url in urls:
            fname = url.split("/")[-1]
            kind = l2a_asset_kind(fname)
            if kind in per_asset:
                per_asset[kind] += 1
            importable = kind == "rfl"
            targets.append((map_name, url, acq_time, g, importable))

    #  A granule that publishes none of the requested files used to be skipped
    #  silently, so a run could report "38 of 38" after finding 138 granules and
    #  look like a success. Say it plainly instead, and name the cause that
    #  actually produces it: EMIT bundled the mask with the reflectance in V001
    #  only, and moved it to its own EMITL2AMASK collection from V002 on.
    if no_asset:
        detail = [
            "%d of %d granule(s) publish no '%s' file and were skipped."
            % (no_asset, len(granules), ",".join(assets)),
            "Only %d file(s) will be fetched." % len(targets),
        ]
        if "mask" in assets and short_name.upper().startswith("EMITL2ARFL"):
            detail.append(
                "EMIT bundles the mask with the reflectance in V001 only."
                " From V002 the masks are a separate collection: query them"
                " with short_name=EMITL2AMASK assets=mask."
            )
        gs.warning("\n".join(detail))

    #  An asset no granule publishes is the dangerous case, because every
    #  granule still publishes the reflectance and so nothing above fires:
    #  the run reports "77 of 77" and the asset is simply absent. Name it.
    missing = [a for a in assets if per_asset.get(a, 0) == 0]
    if missing and targets:
        detail = [
            "No granule publishes: %s." % ", ".join(missing),
            "%d file(s) will be fetched, none of them %s."
            % (len(targets), "/".join(missing)),
        ]
        if "mask" in missing and short_name.upper().startswith("EMITL2ARFL"):
            detail.append(
                "EMIT bundles the mask with the reflectance in V001 only."
                " From V002 the masks are a separate collection: query them"
                " with short_name=EMITL2AMASK assets=mask."
            )
        gs.warning("\n".join(detail))

    #  An asset only some granules publish is worth a line too: a mixed-version
    #  date range gives a partial mask series, which is not what was asked for.
    partial = [
        (a, per_asset[a])
        for a in assets
        if 0 < per_asset.get(a, 0) < len(granules) - no_asset
    ]
    for asset, got in partial:
        gs.warning(
            "Only %d of %d granule(s) publish '%s'."
            % (got, len(granules) - no_asset, asset)
        )

    if list_only:
        gs.message("Available granules:")
        for map_name, url, acq_time, g, _imp in targets:
            cc = g.get("cloud_cover", "n/a")
            print(f"{acq_time.isoformat()}  cloud_cover={cc}%  {url.split('/')[-1]}")
        return 0

    # --- Download ------------------------------------------------------
    output_dir.mkdir(parents=True, exist_ok=True)
    token = load_token(token_opt, output_dir)
    setup_auth(token)

    gs.message(f"Downloading to {output_dir} …")
    downloaded = []  # (map_name, nc_path, acq_time)
    companions = 0
    for index, (map_name, url, acq_time, g, importable) in enumerate(targets, 1):
        year_dir = output_dir / str(acq_time.year)
        year_dir.mkdir(exist_ok=True)
        dest = year_dir / url.split("/")[-1]
        #  Long archive runs need a real percentage, not elapsed time:
        #      https://github.com/YannChemin/MetaMonitor
        gs.percent(index - 1, len(targets), 1)
        if download_file(url, dest):
            if importable:
                downloaded.append((map_name, dest, acq_time))
            else:
                companions += 1
    gs.percent(1, 1, 1)

    gs.message(
        f"Downloaded/available: {len(downloaded) + companions} of"
        f" {len(targets)} file(s)."
    )
    if companions:
        gs.message(
            f"{companions} companion file(s) downloaded and not imported:"
            " they carry no spectral cube."
        )

    if not do_import:
        gs.message("Done (download only). Use -i to also import via i.hyper.import.")
        return 0

    if not downloaded:
        #  Say so rather than resolving a project and importing nothing: with
        #  assets=mask alone there is no spectral cube to import, and silently
        #  creating an empty project would look like a failed import.
        gs.warning(
            "Nothing to import: assets={} selected no reflectance file."
            " The companions carry no spectral cube.".format(",".join(assets))
        )
        return 0

    # --- Target project/mapset for import -----------------------------
    # Only resolved (and a new project only created) once we know there is
    # actually something to import into it -- a download-only run has
    # nothing to write to a project regardless of project=, so creating
    # one then would just leave a pointless empty location behind.
    env, gisrc = resolve_target_environment(project, dbase, epsg)
    try:
        if env is not None:
            # EMIT's orthorectified output grid can run several GB per band
            # subset for a single full scene, hence the AOI-sized region.
            narrow_new_project_region(env, bbox)
        gs.message("Importing granules via i.hyper.import…")
        imported = []  # (map_name, acq_time)
        for map_name, nc_path, acq_time in downloaded:
            ok = import_granule(nc_path, map_name, options, flags, env)
            if ok:
                set_timestamp(map_name, acq_time, env)
                imported.append((map_name, acq_time))

        gs.message(f"Imported {len(imported)} of {len(downloaded)} cube(s).")

        if imported:
            # Set a sensible default region from the first imported cube --
            # matters most when project= created a brand new, empty location.
            gs.run_command(
                "g.region", raster_3d=imported[0][0], flags="ps", quiet=True, env=env
            )

        if strds_name and imported:
            create_str3ds(
                strds_name, [m for m, _ in imported], short_name, start, end, env
            )
        elif strds_name:
            gs.warning("No cubes imported; STR3DS not created.")

        return 0
    finally:
        if gisrc and os.path.exists(gisrc):
            os.remove(gisrc)


if __name__ == "__main__":
    options, flags = gs.parser()
    sys.exit(main())
