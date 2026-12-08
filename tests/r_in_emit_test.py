"""Offline tests of r.in.emit's CMR granule filtering.

CMR is replaced by a fake response, so no network or Earthdata token is
needed. Run inside a GRASS session (gs.verbose needs one), e.g.:

    grass --tmp-project XY --exec python3 -m pytest tests
"""

import email.utils
import errno
import importlib.util
import io
import json
import urllib.error
from datetime import timedelta
from pathlib import Path

import pytest

MODULE = Path(__file__).resolve().parent.parent / "r.in.emit.py"


@pytest.fixture(scope="module")
def emit():
    spec = importlib.util.spec_from_file_location("r_in_emit", MODULE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def granule(title, time_start, cloud):
    # No 'polygons' key: the true-footprint check then keeps the granule.
    return {"title": title, "time_start": time_start, "cloud_cover": str(cloud)}


# Real pairs from CMR over Ninove, Belgium (EMITL2ARFL, 2023): the V001 and
# V002 granules of one acquisition share time_start but not cloud cover.
V1_0403 = granule(
    "EMIT_L2A_RFL_001_20230403T143443_2309310_003", "2023-04-03T14:34:43.000Z", 15
)
V2_0403 = granule("EMIT_L2A_RFL_002_20230403T143443", "2023-04-03T14:34:43.000Z", 0)
V1_0617 = granule(
    "EMIT_L2A_RFL_001_20230617T110003_2316807_005", "2023-06-17T11:00:03.000Z", 64
)
V2_0617 = granule("EMIT_L2A_RFL_002_20230617T110003", "2023-06-17T11:00:03.000Z", 100)
V1_ONLY = granule(
    "EMIT_L2A_RFL_001_20231007T123003_2328008_003", "2023-10-07T12:30:03.000Z", 16
)


@pytest.fixture
def fake_cmr(emit, monkeypatch):
    """Serve the given entries as a single CMR page."""

    def install(entries):
        def urlopen(url, timeout=None):
            return io.BytesIO(json.dumps({"feed": {"entry": entries}}).encode())

        monkeypatch.setattr(emit.urllib.request, "urlopen", urlopen)

    return install


def fetch(emit, **kwargs):
    return emit.fetch_granules(
        "EMITL2ARFL", (4.0, 50.8, 4.1, 50.9), "2023-01-01", "2023-12-31", **kwargs
    )


def test_latest_versions_keeps_newest_per_acquisition(emit):
    kept = emit.latest_versions([V1_ONLY, V1_0403, V2_0403])
    assert [g["title"] for g in kept] == [V2_0403["title"], V1_ONLY["title"]]


def test_reflectance_versions_deduplicated(emit, fake_cmr):
    fake_cmr([V1_0403, V2_0403, V1_ONLY])
    titles = [g["title"] for g in fetch(emit)]
    assert titles == [V2_0403["title"], V1_ONLY["title"]]


def test_version_filter_runs_before_cloud_filter(emit, fake_cmr):
    # V001 of 2023-06-17 passes clouds=70 but is superseded by a cloudy V002:
    # the acquisition must drop out, not fall back to the old version.
    fake_cmr([V1_0617, V2_0617, V1_ONLY])
    titles = [g["title"] for g in fetch(emit, clouds=70)]
    assert titles == [V1_ONLY["title"]]


def test_newest_version_used_for_cloud_cover(emit, fake_cmr):
    # V001 reports 15 %, V002 0 %: clouds=10 keeps the acquisition (as V002).
    fake_cmr([V1_0403, V2_0403])
    titles = [g["title"] for g in fetch(emit, clouds=10)]
    assert titles == [V2_0403["title"]]


def test_plumes_not_deduplicated(emit, fake_cmr):
    # Two plume complexes of one overpass share time_start.
    t = "2024-08-25T06:44:23.000Z"
    plumes = [
        granule("EMIT_L2B_CH4PLM_001_20240825T064423_003501", t, 5),
        granule("EMIT_L2B_CH4PLM_001_20240825T064423_003502", t, 5),
    ]
    fake_cmr(plumes)
    assert len(fetch(emit, newest_only=False)) == 2


def test_map_names_unique_after_filter(emit, fake_cmr):
    # Map names are built from the acquisition time: they must not collide.
    fake_cmr([V1_0403, V2_0403, V1_0617, V2_0617, V1_ONLY])
    stamps = [emit.granule_datetime(g).strftime("%Y%m%dT%H%M%S") for g in fetch(emit)]
    assert len(stamps) == len(set(stamps))


# A region across the antimeridian, as g.region -b reports it over Fiji
# (UTM 60S): west is greater than east.
FIJI = (179.8, -17.2, -178.3, -16.7)


def footprint(title, lonlat):
    """A granule with a CMR footprint polygon ("lat lon lat lon ...")."""
    ring = " ".join(f"{lat} {lon}" for lon, lat in lonlat)
    return granule(title, "2024-06-01T00:00:00.000Z", 0) | {"polygons": [[ring]]}


# A swath crossing the antimeridian over Fiji, and one far to the west.
ACROSS = footprint(
    "EMIT_L2A_RFL_001_20240601T000000_1",
    [(179.5, -17.5), (-178.0, -17.5), (-178.0, -16.5), (179.5, -16.5), (179.5, -17.5)],
)
WEST = footprint(
    "EMIT_L2A_RFL_001_20240601T000100_2",
    [(170.0, -17.5), (171.0, -17.5), (171.0, -16.5), (170.0, -16.5), (170.0, -17.5)],
)


def test_lon_boxes_split_across_antimeridian(emit):
    assert emit.lon_boxes((4.0, 50.8, 4.1, 50.9)) == [(4.0, 50.8, 4.1, 50.9)]
    assert emit.lon_boxes(FIJI) == [
        (179.8, -17.2, 180.0, -16.7),
        (-180.0, -17.2, -178.3, -16.7),
    ]


def test_footprint_across_antimeridian(emit):
    pytest.importorskip("shapely")
    kept = emit._filter_by_true_footprint([ACROSS, WEST], FIJI)
    assert [g["title"] for g in kept] == [ACROSS["title"]]
    # A region away from 180 degrees must not match a swath that crosses it.
    kept = emit._filter_by_true_footprint([ACROSS], (10.0, -17.2, 11.0, -16.7))
    assert kept == []


def test_cmr_searched_twice_across_antimeridian(emit, monkeypatch):
    boxes = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def urlopen(url, timeout=None):
        boxes.append(url.split("bounding_box=")[1].split("&")[0])
        return Response(json.dumps({"feed": {"entry": []}}).encode())

    monkeypatch.setattr(emit.urllib.request, "urlopen", urlopen)
    emit.fetch_granules("EMITL2ARFL", FIJI, "a", "b")
    assert boxes == [
        "179.800000,-17.200000,180.000000,-16.700000",
        "-180.000000,-17.200000,-178.300000,-16.700000",
    ]


MUTSAMUDU = (44.29, -12.29, 44.56, -12.02)


def new_project_region(emit, tmp_path, epsg, bbox):
    import grass.script as gs

    gs.create_project(path=tmp_path, name=f"p{epsg}", epsg=epsg)
    gisrc, env = gs.create_environment(tmp_path, f"p{epsg}", "PERMANENT")
    try:
        emit.narrow_new_project_region(env, bbox)
        return gs.parse_command("g.region", flags="g", env=env)
    finally:
        import os

        os.remove(gisrc)


def test_new_geographic_project_region(emit, tmp_path):
    reg = new_project_region(emit, tmp_path, 4326, MUTSAMUDU)
    assert float(reg["w"]) == pytest.approx(44.29, abs=1e-3)
    assert float(reg["n"]) == pytest.approx(-12.02, abs=1e-3)


def test_new_projected_project_region(emit, tmp_path):
    # UTM 38S: the region must be in metres around Mutsamudu, not degrees.
    reg = new_project_region(emit, tmp_path, 32738, MUTSAMUDU)
    assert 410000 < float(reg["w"]) < float(reg["e"]) < 470000
    assert 8630000 < float(reg["s"]) < float(reg["n"]) < 8680000
    assert float(reg["nsres"]) == 60.0


# ---------------------------------------------------------------------------
# Retry with backoff in the download path
# ---------------------------------------------------------------------------


class FakeResponse:
    """Minimal stand-in for the object urlopen returns.

    With content_range= it answers as a server honouring a Range request
    does: status 206, Content-Length of the RANGE, and Content-Range giving
    the whole object's length.
    """

    def __init__(
        self,
        body: bytes,
        declared=None,
        content_range=None,
        etag=None,
        last_modified=None,
        status=None,
    ):
        self._body = body
        self._pos = 0
        length = len(body) if declared is None else declared
        self.headers = {"Content-Length": str(length)}
        if content_range is not None:
            self.headers["Content-Range"] = content_range
            self.status = 206
        if status is not None:
            self.status = status
        if etag is not None:
            self.headers["ETag"] = etag
        if last_modified is not None:
            self.headers["Last-Modified"] = last_modified

    def read(self, n):
        chunk = self._body[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def fake_urlopen(outcomes):
    """Returns a urlopen replacement that walks through outcomes.

    Each outcome is either an exception to raise or a FakeResponse to
    return, so a test can describe "fail twice, then succeed".
    """
    calls = []

    def opener(url, timeout=None):
        calls.append(url)
        outcome = outcomes[len(calls) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def headers_of(i):
        """The headers of the i-th call, whatever urlopen was handed."""
        req = calls[i]
        return {k.lower(): v for k, v in getattr(req, "headers", {}).items()}

    opener.headers_of = headers_of

    opener.calls = calls
    return opener


def http_error(code):
    return urllib.error.HTTPError("http://x/g.nc", code, "boom", {}, None)


@pytest.fixture
def no_sleep(monkeypatch, emit):
    """Removes the real waiting, and records what was asked for."""
    waits = []
    monkeypatch.setattr(emit.time, "sleep", waits.append)
    return waits


def test_backoff_grows_and_stays_under_the_cap(emit):
    for attempt in range(1, 12):
        delay = emit.backoff_delay(attempt)
        assert 0 < delay <= emit.RETRY_CAP_S
    # Jitter is +-50%, so compare the ranges rather than single draws.
    early = [emit.backoff_delay(1) for _ in range(50)]
    later = [emit.backoff_delay(4) for _ in range(50)]
    assert max(early) < min(later)


def test_retry_after_in_seconds_overrides_the_backoff(emit):
    err = http_error(503)
    err.headers = {"Retry-After": "42"}
    assert emit.retry_after_seconds(err) == 42.0
    assert emit.backoff_delay(1, 42.0) == 42.0


def test_retry_after_as_http_date_is_understood(emit):
    err = http_error(503)
    later = emit.datetime.now(emit.timezone.utc) + timedelta(seconds=30)
    err.headers = {"Retry-After": email.utils.format_datetime(later)}
    seconds = emit.retry_after_seconds(err)
    assert 20 <= seconds <= 31


def test_retry_after_absent_or_unparsable_gives_none(emit):
    err = http_error(503)
    err.headers = {}
    assert emit.retry_after_seconds(err) is None
    err.headers = {"Retry-After": "not a date"}
    assert emit.retry_after_seconds(err) is None


def test_transient_http_is_retried_until_it_succeeds(
    emit, tmp_path, no_sleep, monkeypatch
):
    opener = fake_urlopen([http_error(502), http_error(503), FakeResponse(b"payload")])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"payload"
    assert len(opener.calls) == 3
    assert len(no_sleep) == 2
    assert not list(tmp_path.glob("*.part"))


def test_connection_reset_is_retried(emit, tmp_path, no_sleep, monkeypatch):
    opener = fake_urlopen(
        [ConnectionResetError(104, "Connection reset by peer"), FakeResponse(b"ok")]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert len(opener.calls) == 2


def test_permanent_http_is_not_retried(emit, tmp_path, no_sleep, monkeypatch):
    opener = fake_urlopen([http_error(404)])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    assert emit.download_file("http://x/g.nc", tmp_path / "g.nc") is False
    assert len(opener.calls) == 1
    assert no_sleep == []


def test_full_disk_is_not_retried(emit, tmp_path, no_sleep, monkeypatch):
    opener = fake_urlopen([OSError(errno.ENOSPC, "No space left on device")])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    assert emit.download_file("http://x/g.nc", tmp_path / "g.nc") is False
    assert len(opener.calls) == 1


def test_short_read_is_treated_as_a_failure(emit, tmp_path, no_sleep, monkeypatch):
    # Declares 100 bytes and delivers 7: the old code renamed that into
    # place as a valid granule.
    opener = fake_urlopen(
        [FakeResponse(b"partial", declared=100), FakeResponse(b"complete")]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"complete"
    assert len(opener.calls) == 2


def test_gives_up_after_the_attempt_limit(emit, tmp_path, no_sleep, monkeypatch):
    opener = fake_urlopen([http_error(502)] * emit.RETRY_ATTEMPTS)
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is False
    assert len(opener.calls) == emit.RETRY_ATTEMPTS
    assert len(no_sleep) == emit.RETRY_ATTEMPTS - 1
    assert not dest.exists()
    assert not list(tmp_path.glob("*.part"))


def test_an_existing_file_is_never_fetched(emit, tmp_path, monkeypatch):
    opener = fake_urlopen([http_error(500)])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    dest.write_bytes(b"already here")
    assert emit.download_file("http://x/g.nc", dest) is True
    assert opener.calls == []


# --- Collection version selection and the acquisition-keyed cache ----------


def test_granule_version_reads_the_title_field(emit):
    assert emit.granule_version(V1_0403) == "001"
    assert emit.granule_version(V2_0403) == "002"


def test_version_counts_and_description(emit):
    granules = [V1_0403, V2_0403, V1_0617]
    assert emit.version_counts(granules) == {"001": 2, "002": 1}
    assert emit.describe_versions(granules) == "V001 x 2, V002 x 1"


def test_select_latest_keeps_one_granule_per_acquisition(emit):
    kept = emit.select_versions([V1_0403, V2_0403, V1_0617, V2_0617], "latest")
    assert [g["title"] for g in kept] == [
        "EMIT_L2A_RFL_002_20230403T143443",
        "EMIT_L2A_RFL_002_20230617T110003",
    ]


def test_select_all_keeps_every_version(emit):
    kept = emit.select_versions([V1_0403, V2_0403, V1_0617, V2_0617], "all")
    assert len(kept) == 4


def test_select_an_explicit_version_keeps_only_that_one(emit):
    kept = emit.select_versions([V1_0403, V2_0403, V1_0617, V2_0617], "001")
    assert [emit.granule_version(g) for g in kept] == ["001", "001"]


def test_select_an_absent_version_returns_nothing(emit):
    assert emit.select_versions([V2_0403, V2_0617], "001") == []


@pytest.mark.parametrize(
    "name,expected",
    [
        # The two file-name shapes the archive mixes.
        ("EMIT_L1B_RAD_002_20250601T064340.nc", ("L1B_RAD", "002", "20250601T064340")),
        (
            "EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc",
            ("L1B_RAD", "001", "20250601T064340"),
        ),
        # OBS must not be confused with the RAD file of the same overpass.
        ("EMIT_L1B_OBS_002_20250601T064340.nc", ("L1B_OBS", "002", "20250601T064340")),
        (
            "EMIT_L2B_CH4ENH_002_20240101T101010_2400101_001.tif",
            ("L2B_CH4ENH", "002", "20240101T101010"),
        ),
    ],
)
def test_granule_identity_parses_both_name_shapes(emit, name, expected):
    assert emit.granule_identity(name) == expected


@pytest.mark.parametrize(
    "name",
    [
        "not_an_emit_file.nc",
        "EMIT_L1B_RAD_002.nc",  # no acquisition timestamp
        "EMIT_L1B_RAD_2_20250601T064340.nc",  # version not three digits
    ],
)
def test_granule_identity_rejects_other_names(emit, name):
    assert emit.granule_identity(name) is None


def test_other_version_of_the_same_acquisition_is_found(emit, tmp_path):
    held = tmp_path / "EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc"
    held.write_bytes(b"x")
    wanted = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    assert emit.existing_other_version(wanted) == held


def test_a_different_product_of_the_same_overpass_is_not_a_match(emit, tmp_path):
    # The OBS file shares the acquisition but is not the RAD granule.
    (tmp_path / "EMIT_L1B_OBS_001_20250601T064340_2515205_009.nc").write_bytes(b"x")
    wanted = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    assert emit.existing_other_version(wanted) is None


def test_a_different_acquisition_is_not_a_match(emit, tmp_path):
    (tmp_path / "EMIT_L1B_RAD_001_20250605T050701_2515604_006.nc").write_bytes(b"x")
    wanted = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    assert emit.existing_other_version(wanted) is None


def test_an_empty_file_does_not_count_as_held(emit, tmp_path):
    (tmp_path / "EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc").write_bytes(b"")
    wanted = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    assert emit.existing_other_version(wanted) is None


def test_the_newest_held_version_is_the_one_reported(emit, tmp_path):
    (tmp_path / "EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc").write_bytes(b"x")
    newer = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    newer.write_bytes(b"x")
    wanted = tmp_path / "EMIT_L1B_RAD_003_20250601T064340.nc"
    assert emit.existing_other_version(wanted) == newer


def test_an_acquisition_held_as_another_version_is_never_fetched(
    emit, tmp_path, monkeypatch, no_sleep
):
    # This is the 22 GB regression: the V001 file is on disk, CMR offers the
    # V002 name, and the old filename-keyed cache refetched the whole granule.
    (tmp_path / "EMIT_L1B_RAD_001_20250601T064340_2515205_009.nc").write_bytes(b"x" * 9)
    opener = fake_urlopen([FakeResponse(b"should never be read")])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)

    dest = tmp_path / "EMIT_L1B_RAD_002_20250601T064340.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert opener.calls == []
    assert not dest.exists()


# ---------------------------------------------------------------------------
# Range resume. A granule is hundreds of megabytes to a few gigabytes, so an
# attempt that starts again from the first byte can cost more than the line
# delivers in a night.
# ---------------------------------------------------------------------------


def test_a_failed_attempt_is_resumed_rather_than_restarted(
    emit, tmp_path, no_sleep, monkeypatch
):
    # 12 bytes declared, 5 delivered, then the rest offered as a range.
    opener = fake_urlopen(
        [
            FakeResponse(b"hello", declared=12, etag='"v1"'),
            FakeResponse(b" world!", content_range="bytes 5-11/12", etag='"v1"'),
        ]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"hello world!"
    # The second attempt asked for the tail only, and proved what it was a
    # part of.
    second = opener.headers_of(1)
    assert second["range"] == "bytes=5-"
    assert second["if-range"] == '"v1"'
    assert not list(tmp_path.glob("*.part*"))


def test_the_first_attempt_asks_for_no_range(emit, tmp_path, monkeypatch):
    opener = fake_urlopen([FakeResponse(b"payload")])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    assert emit.download_file("http://x/g.nc", tmp_path / "g.nc") is True
    assert "range" not in opener.headers_of(0)


def test_a_partial_without_a_validator_is_never_resumed(
    emit, tmp_path, no_sleep, monkeypatch
):
    # THE failure this guards against: appending the tail of one object to
    # the head of another gives a file of exactly the right length that
    # passes every other check in this module and is corrupt. With no
    # validator remembered, the partial is discarded instead.
    opener = fake_urlopen(
        [FakeResponse(b"head", declared=99), FakeResponse(b"whole object")]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"whole object"
    assert "range" not in opener.headers_of(1)


def test_a_server_ignoring_the_range_restarts_rather_than_appends(
    emit, tmp_path, no_sleep, monkeypatch
):
    # The server answers 200 with the whole object although a range was
    # asked for. Appending would duplicate the head.
    opener = fake_urlopen(
        [
            FakeResponse(b"abc", declared=9, etag='"v1"'),
            FakeResponse(b"abcdefghi"),
        ]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"abcdefghi"


def test_last_modified_serves_as_the_validator_when_there_is_no_etag(
    emit, tmp_path, no_sleep, monkeypatch
):
    stamp = "Wed, 03 Dec 2026 10:00:00 GMT"
    opener = fake_urlopen(
        [
            FakeResponse(b"ab", declared=5, last_modified=stamp),
            FakeResponse(b"cde", content_range="bytes 2-4/5"),
        ]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"abcde"
    assert opener.headers_of(1)["if-range"] == stamp


def test_a_range_that_does_not_fit_discards_the_partial_and_refetches(
    emit, tmp_path, no_sleep, monkeypatch
):
    opener = fake_urlopen(
        [
            FakeResponse(b"toolong", declared=99, etag='"v1"'),
            http_error(416),
            FakeResponse(b"short"),
        ]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"short"
    assert "range" not in opener.headers_of(2)


def test_giving_up_keeps_the_partial_for_the_next_run(
    emit, tmp_path, no_sleep, monkeypatch
):
    # Keeping it is the point: the next run of the module continues from
    # here instead of fetching the whole granule again.
    outcomes = [FakeResponse(b"head", declared=99, etag='"v1"')]
    outcomes += [http_error(502)] * (emit.RETRY_ATTEMPTS - 1)
    opener = fake_urlopen(outcomes)
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is False
    assert not dest.exists()
    part = dest.with_suffix(dest.suffix + ".part")
    assert part.read_bytes() == b"head"
    assert emit.read_part_meta(part)["validator"] == '"v1"'


def test_a_permanent_failure_discards_the_partial(
    emit, tmp_path, no_sleep, monkeypatch
):
    opener = fake_urlopen(
        [FakeResponse(b"head", declared=99, etag='"v1"'), http_error(404)]
    )
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    dest = tmp_path / "g.nc"
    assert emit.download_file("http://x/g.nc", dest) is False
    assert not list(tmp_path.glob("*.part*"))


def test_a_partial_is_resumed_in_a_later_run_of_the_module(emit, tmp_path, monkeypatch):
    # No failure in this run at all: the partial and its sidecar are simply
    # found on disk, as they would be the morning after a sweep was stopped.
    dest = tmp_path / "g.nc"
    part = dest.with_suffix(dest.suffix + ".part")
    part.write_bytes(b"hello")
    emit.write_part_meta(part, '"v1"', 12)
    opener = fake_urlopen([FakeResponse(b" world!", content_range="bytes 5-11/12")])
    monkeypatch.setattr(emit.urllib.request, "urlopen", opener)
    assert emit.download_file("http://x/g.nc", dest) is True
    assert dest.read_bytes() == b"hello world!"
    assert opener.headers_of(0)["range"] == "bytes=5-"


def test_content_range_gives_the_whole_objects_length(emit):
    assert emit.content_range_total({"Content-Range": "bytes 5-11/12"}) == 12
    assert emit.content_range_total({"Content-Range": "bytes */12"}) == 0
    assert emit.content_range_total({}) == 0


# --- Which L2A assets a granule actually publishes ---------------------
# EMIT bundled the mask with the reflectance in V001 only. From V002 the mask
# is its own collection, so asking EMITL2ARFL for assets=rfl,mask yields
# reflectance alone -- which is how a 26 GB series was fetched with no
# per-pixel screening on 7 December 2026, reporting success throughout.


def l2a_entry(*fnames):
    """A CMR entry publishing exactly these L2A file names."""
    host = "https://lpdaac.earthdatacloud.nasa.gov/lp-prod-protected/EMITL2ARFL"
    return {
        "title": "entry",
        "time_start": "2023-06-17T11:00:03.000Z",
        "cloud_cover": "0",
        "links": [
            {"rel": "http://esipfed.org/ns/fedsearch/1.1/data#", "href": f"{host}/{n}"}
            for n in fnames
        ],
    }


RFL_V2 = "EMIT_L2A_RFL_002_20230617T110003.nc"
MASK_V1 = "EMIT_L2A_MASK_001_20230617T110003_2316807_005.nc"
UNCERT_V2 = "EMIT_L2A_RFLUNCERT_002_20230617T110003.nc"


@pytest.mark.parametrize(
    "fname,kind",
    [
        (RFL_V2, "rfl"),
        (MASK_V1, "mask"),
        (UNCERT_V2, "uncert"),
    ],
)
def test_asset_kind_reads_the_marker_in_the_file_name(emit, fname, kind):
    assert emit.l2a_asset_kind(fname) == kind


def test_a_v002_reflectance_granule_publishes_no_mask(emit):
    entry = l2a_entry(RFL_V2, UNCERT_V2)
    urls = emit.granule_l2a_urls(entry, ("rfl", "mask"))
    assert [u.split("/")[-1] for u in urls] == [RFL_V2]


def test_a_v001_granule_publishes_the_mask_alongside(emit):
    entry = l2a_entry(RFL_V2, MASK_V1, UNCERT_V2)
    urls = emit.granule_l2a_urls(entry, ("rfl", "mask"))
    assert [u.split("/")[-1] for u in urls] == [RFL_V2, MASK_V1]


def test_asking_for_the_mask_alone_yields_only_the_mask(emit):
    entry = l2a_entry(RFL_V2, MASK_V1, UNCERT_V2)
    urls = emit.granule_l2a_urls(entry, ("mask",))
    assert [u.split("/")[-1] for u in urls] == [MASK_V1]


def test_a_granule_publishing_nothing_requested_yields_nothing(emit):
    entry = l2a_entry(RFL_V2, UNCERT_V2)
    assert emit.granule_l2a_urls(entry, ("mask",)) == []
