import json
import sqlite3

from x_local_archive.cli import main
from x_local_archive.db import (
    clean_quoted_leaks,
    doctor,
    import_json,
    stats,
    verify_database,
)


def tweet(tweet_id: str, text: str, quoted_id: str | None = None) -> dict:
    record = {
        "id": tweet_id,
        "author_username": "alice",
        "author_name": "Alice",
        "text": text,
        "created_at": "2024-04-22T00:00:00.000Z",
    }
    if quoted_id:
        record["relations"] = {"quoted_id": quoted_id}
    return record


def write_export(exports_dir, name, entry_type, tweets):
    exports_dir.mkdir(parents=True, exist_ok=True)
    path = exports_dir / name
    payload = {"account": "ethan151300", "type": entry_type, "tweets": tweets}
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_clean_quoted_leaks_dry_run_then_apply(tmp_path, database):
    exports = tmp_path / "exports"
    bookmark_file = write_export(
        exports,
        "bookmarks_ethan151300.json",
        "bookmark",
        [
            tweet("100", "quoter", quoted_id="200"),
            tweet("200", "quoted body"),
            tweet("300", "primary"),
        ],
    )
    import_json(database, bookmark_file, "ethan151300", "bookmark")

    report = clean_quoted_leaks(database, exports)
    assert report["leaks"] == 1
    assert report["leaks_by_type"] == {"bookmark": 1, "like": 0}
    assert report["applied"] is False
    assert stats(database)["bookmarks"] == 3  # dry-run leaves the database untouched

    applied = clean_quoted_leaks(database, exports, apply=True, backup_dir=tmp_path / "backups")
    assert applied["applied"] is True
    assert applied["entries_removed"] == 1
    assert applied["orphan_tweets_removed"] == 1
    assert applied["backup"]
    assert stats(database)["bookmarks"] == 2
    assert stats(database)["tweets"] == 2
    assert verify_database(database) == {"integrity": "ok", "foreign_keys": "ok", "fts": "ok"}
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "SELECT count(*) FROM entry_runs WHERE tweet_id='200'"
        ).fetchone() == (0,)


def test_clean_quoted_leaks_keeps_primary_in_another_type(tmp_path, database):
    exports = tmp_path / "exports"
    bookmark_file = write_export(
        exports,
        "bookmarks_ethan151300.json",
        "bookmark",
        [tweet("100", "quoter", quoted_id="200"), tweet("200", "quoted body")],
    )
    like_file = write_export(
        exports,
        "likes_ethan151300.json",
        "like",
        [tweet("200", "quoted body"), tweet("400", "liked")],
    )
    import_json(database, bookmark_file, "ethan151300", "bookmark")
    import_json(database, like_file, "ethan151300", "like")

    report = clean_quoted_leaks(database, exports, apply=True)
    assert report["leaks"] == 1
    assert report["protected_primary"] == 1
    assert report["entries_removed"] == 1
    assert report["orphan_tweets_removed"] == 0
    summary = stats(database)
    assert summary["bookmarks"] == 1
    assert summary["likes"] == 2
    assert summary["tweets"] == 3


def test_clean_quoted_leaks_treats_non_adjacent_quoted_target_as_primary(tmp_path, database):
    exports = tmp_path / "exports"
    bookmark_file = write_export(
        exports,
        "bookmarks_ethan151300.json",
        "bookmark",
        [
            tweet("100", "quoter", quoted_id="200"),
            tweet("300", "other"),
            tweet("200", "also bookmarked"),
        ],
    )
    import_json(database, bookmark_file, "ethan151300", "bookmark")

    report = clean_quoted_leaks(database, exports)
    assert report["leaks"] == 0
    assert report["protected_primary"] == 1


def test_cli_clean_quoted(tmp_path, database, capsys):
    exports = tmp_path / "exports"
    bookmark_file = write_export(
        exports,
        "bookmarks_ethan151300.json",
        "bookmark",
        [tweet("100", "quoter", quoted_id="200"), tweet("200", "quoted body")],
    )
    import_json(database, bookmark_file, "ethan151300", "bookmark")

    assert main(["--database", str(database), "clean-quoted", "--exports", str(exports)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["leaks"] == 1
    assert report["applied"] is False

    assert (
        main(
            [
                "--database",
                str(database),
                "clean-quoted",
                "--exports",
                str(exports),
                "--apply",
                "--backup-dir",
                str(tmp_path / "backups"),
            ]
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["applied"] is True
    assert report["entries_removed"] == 1


def test_doctor_warns_about_import_errors(write_json, database):
    source = write_json(
        "bad.json",
        {
            "tweets": [
                {"id": "https://t.co/x", "text": "bad"},
                {"id": "1", "text": "good"},
            ]
        },
    )
    import_json(database, source, "alice", "bookmark")
    result = doctor(database)
    assert result["counts"]["import_errors"] == 1
    assert any("import error" in warning for warning in result["warnings"])
