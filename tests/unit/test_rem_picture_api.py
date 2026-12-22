"""Picture choices on the same desktop routes that Settings and the board use."""

from tests.unit.test_rem_kanban import api_server as api_server


def test_desktop_restores_colour_only_artwork_with_the_displayed_revision(api_server) -> None:
    request, _ = api_server
    url = "/api/rem/rems"
    added = request("POST", url, body={"name": "Pax", "picture": "rose"}).json()
    path = f"{url}/{added['added']['id']}"
    parts = {"version": 1, "face": "curious", "ears": "folded", "fur": "rose", "background": "sky"}
    saved = request("PATCH", path, body={"picture_parts": parts}).json()
    restore = {"colour_only_picture": "rose", "revision": saved["revision"]}
    for invalid in (
        {"colour_only_picture": "rose"},
        {**restore, "revision": added["revision"]},
        {**restore, "colour_only_picture": "unknown"},
        {**restore, "picture": "teal"},
        {**restore, "picture_parts": parts},
    ):
        assert 400 <= request("PATCH", path, body=invalid).status < 500
    assert request("PATCH", f"{url}/rem", body=restore).status >= 400
    row = request("GET", url).json()["rems"][1]
    assert row["picture_parts"] == parts and row["previous_picture"] == {"picture": "rose"}
    restored = request("PATCH", path, body=restore).json()["rems"][1]
    assert restored["picture"] == "rose" and "picture_parts" not in restored
    assert restored["previous_picture"] == {"picture": "rose", "picture_parts": parts}


def test_desktop_round_trips_picture_parts_and_legacy_colour_edits(api_server) -> None:
    request, _ = api_server
    url = "/api/rem/rems"
    parts = {
        "version": 1,
        "face": "curious",
        "ears": "pointed",
        "fur": "lime",
        "background": "amber",
    }
    added = request("POST", url, body={"name": "Pax", "picture_parts": parts}).json()["added"]
    assert added["picture_parts"] == parts and added["picture"] == "lime"
    identity = added["id"]
    path = f"{url}/{identity}"
    parts = {**parts, "face": "sleepy", "fur": "sky"}
    request("PATCH", path, body={"picture_parts": parts})
    row = request("GET", url).json()["rems"][1]
    assert row["picture_parts"] == parts and row["picture"] == "sky"
    changed = request("PATCH", path, body={"picture": "coral"}).json()
    parts = {**parts, "fur": "coral"}
    assert changed["rems"][1]["picture_parts"] == parts
    board = request("GET", "/api/rem/kanban").json()["board"]
    assert board["participants"][1]["picture_parts"] == parts
    removed = request("DELETE", path, body={"revision": changed["revision"]}).json()
    assert removed["former"][identity] == {
        "name": "Pax",
        "picture": "coral",
        "picture_parts": parts,
    }
