import httpx
import pytest

from app.ingest import googlemaps as gm


def _transport(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        assert request.url.params["key"] == "TESTKEY"
        if request.url.path.endswith("/metadata"):
            lat = float(request.url.params["location"].split(",")[0])
            # dois panoramas distintos conforme a metade da bbox
            pano = "PANO_A" if lat < -5.05 else "PANO_B"
            return httpx.Response(200, json={
                "status": "OK", "pano_id": pano, "date": "2023-07",
                "copyright": "© Google", "location": {"lat": lat, "lng": -42.8},
            })
        return httpx.Response(200, content=b"\xff\xd8fakejpeg", headers={"content-type": "image/jpeg"})
    return httpx.MockTransport(handler)


def test_fetch_dedups_panos_and_hides_key(monkeypatch, tmp_path):
    calls = []
    orig = httpx.Client
    monkeypatch.setattr(gm.httpx, "Client", lambda **kw: orig(transport=_transport(calls), **kw))

    items = gm.fetch_street_view_images(
        -5.1, -42.81, -5.0, -42.80, spacing_m=500, headings=(0, 180),
        max_results=10, api_key="TESTKEY", signing_secret="", cache_dir=tmp_path, workers=2,
    )
    assert {i.sequence_id for i in items} == {"PANO_A", "PANO_B"}
    assert len(items) == 4
    assert all("TESTKEY" not in i.image_url for i in items)
    assert all(i.local_file_path and i.captured_at.year == 2023 for i in items)

    # segunda execução usa cache: nenhuma chamada à Static API
    calls.clear()
    gm.fetch_street_view_images(
        -5.1, -42.81, -5.0, -42.80, spacing_m=500, headings=(0, 180),
        max_results=10, api_key="TESTKEY", signing_secret="", cache_dir=tmp_path, workers=2,
    )
    assert all(c.path.endswith("/metadata") for c in calls)


def test_missing_key_raises(monkeypatch):
    monkeypatch.setattr(gm.settings, "google_maps_api_key", "")
    with pytest.raises(gm.GoogleStreetViewError):
        gm.fetch_street_view_images(0, 0, 0.001, 0.001)


def test_parse_metadata_and_date():
    assert gm.parse_metadata({"status": "ZERO_RESULTS"}) is None
    m = gm.parse_metadata({"status": "OK", "pano_id": "x", "location": {"lat": 1, "lng": 2}, "date": "2019"})
    assert m.captured_at.year == 2019 and m.is_official


def test_sign_url_appends_signature():
    import base64
    url = gm.sign_url("https://maps.googleapis.com/maps/api/streetview?a=1&key=k", base64.urlsafe_b64encode(b"s").decode())
    assert "&signature=" in url
