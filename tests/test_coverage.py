import json

from x_local_archive.db import doctor, import_json, stats
from x_local_archive.inspect import inspect_export


def payload(**metadata):
    base = {
        "account": "alice",
        "type": "bookmark",
        "exported_at": "2026-12-19T01:00:00.000Z",
        "tweets": [
            {
                "id": "100",
                "author_username": "alice",
                "author_name": "Alice",
                "text": "hello",
                "created_at": "2026-12-18T00:00:00.000Z",
            }
        ],
    }
    base.update(metadata)
    return base


def test_import_stores_coverage_metadata(write_json, database):
    source = write_json(
        "bookmarks_alice_20261219-090000.json",
        payload(
            mode="incremental",
            pages=12,
            completed=True,
            stop_reason="已到达上次断点 123456",
            started_at="2026-12-19T01:00:00.000Z",
        ),
    )
    import_json(database, source, "alice", "bookmark")

    last = stats(database)["last_import"]
    assert last["mode"] == "incremental"
    assert last["pages"] == 12
    assert last["completed"] == 1
    assert last["stop_reason"] == "已到达上次断点 123456"
    assert last["captured_started_at"] == "2026-12-19T01:00:00+00:00"


def test_inspect_reports_coverage_and_warns_on_incomplete(tmp_path):
    path = tmp_path / "bookmarks_alice.json"
    path.write_text(
        json.dumps(
            payload(
                mode="incremental",
                pages=3,
                completed=False,
                stop_reason="用户手动停止",
                started_at="2026-12-19T01:00:00.000Z",
            )
        ),
        encoding="utf-8",
    )

    report = inspect_export(path)
    assert report["declared"]["mode"] == "incremental"
    assert report["declared"]["pages"] == 3
    assert report["declared"]["completed"] is False
    assert report["declared"]["stop_reason"] == "用户手动停止"
    assert report["declared"]["started_at"] == "2026-12-19T01:00:00.000Z"
    assert any("did not complete" in warning for warning in report["warnings"])


def test_doctor_warns_when_last_import_did_not_complete(write_json, database):
    source = write_json(
        "bookmarks_alice_20261219-090000.json",
        payload(completed=False, stop_reason="已达到滚动上限 30 屏"),
    )
    import_json(database, source, "alice", "bookmark")

    result = doctor(database)
    assert any("did not complete" in warning for warning in result["warnings"])
    assert "已达到滚动上限 30 屏" in " ".join(result["warnings"])


def test_doctor_does_not_warn_when_last_import_completed(write_json, database):
    source = write_json(
        "bookmarks_alice_20261219-090000.json",
        payload(completed=True, stop_reason="已到达时间线底部"),
    )
    import_json(database, source, "alice", "bookmark")

    result = doctor(database)
    assert not any("did not complete" in warning for warning in result["warnings"])
