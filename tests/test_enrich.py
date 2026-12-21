import io
import json
import sqlite3
import urllib.error

import pytest

from x_local_archive.cli import main
from x_local_archive.db import doctor, import_json, search, stats
from x_local_archive.enrich import (
    FetchResult,
    enrich_database,
    fetch_fx_status,
    fx_status_to_record,
)

TWEET_A = "1700000000000000001"
TWEET_B = "1700000000000000002"


def thin_payload() -> dict:
    return {
        "account": "alice",
        "type": "bookmark",
        "tweets": [
            {
                "id": TWEET_A,
                "text": "",
                "author_username": "unknown",
                "media": [
                    {
                        "url": "https://pbs.twimg.com/media/ABC.jpg?name=orig",
                        "type": "unknown",
                    }
                ],
            },
            {"id": TWEET_B, "text": "keep me", "author_username": "unknown"},
        ],
    }


def fx_status(tweet_id: str = TWEET_A, *, with_media: bool = True) -> dict:
    media = (
        {
            "all": [
                {
                    "id": "9001",
                    "type": "photo",
                    "url": "https://pbs.twimg.com/media/ABC.jpg?name=orig",
                    "width": 1200,
                    "height": 800,
                    "altText": "alt",
                },
                {
                    "id": "9002",
                    "type": "video",
                    "url": "https://video.twimg.com/v.mp4",
                    "width": 1920,
                    "height": 1080,
                    "duration": 3930.4,
                    "formats": [{"url": "https://video.twimg.com/v.mp4", "container": "mp4"}],
                },
            ]
        }
        if with_media
        else {}
    )
    return {
        "type": "status",
        "id": tweet_id,
        "url": f"https://x.com/alice/status/{tweet_id}",
        "text": "enriched text",
        "created_at": "Mon Dec 21 00:00:00 +0000 2026",
        "lang": "en",
        "source": "Twitter Web App",
        "likes": 12,
        "reposts": 3,
        "quotes": 1,
        "replies": 4,
        "bookmarks": 2,
        "views": 500,
        "author": {
            "screen_name": "alice",
            "name": "Alice",
            "id": "42",
            "followers": 99,
            "avatar_url": "https://pbs.twimg.com/a.jpg",
            "verification": {"verified": True},
        },
        "raw_text": {
            "text": "enriched text",
            "facets": [
                {"type": "url", "original": "https://t.co/x", "replacement": "https://example.com"},
                {"type": "mention", "original": "bob"},
                {"type": "hashtag", "original": "tag"},
            ],
        },
        "media": media,
        "quote": {"type": "status", "id": "1600000000000000009"},
        "replying_to": {"screen_name": "bob", "status": "1600000000000000008"},
    }


class FakeFetcher:
    def __init__(self, responses: dict[str, FetchResult]):
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, tweet_id: str) -> FetchResult:
        self.calls.append(tweet_id)
        return self.responses.get(tweet_id, FetchResult("error", None, None, "no fixture"))


def ok_result(tweet_id: str, *, with_media: bool = True) -> FetchResult:
    payload = {"code": 200, "status": fx_status(tweet_id, with_media=with_media)}
    return FetchResult("ok", 200, payload)


def seed(database, write_json) -> None:
    source = write_json("export.json", thin_payload())
    import_json(database, source, "alice", "bookmark")


def test_dry_run_counts_candidates_without_network(database, write_json):
    seed(database, write_json)

    def boom(_tweet_id: str) -> FetchResult:
        raise AssertionError("network must not be called in dry-run")

    result = enrich_database(database, fetcher=boom)

    assert result["applied"] is False
    assert result["candidates"] == 2
    assert result["by_category"] == {"author": 2, "media": 1, "status": 0}
    assert result["processed"] == 0
    assert result["backup"] is None


def test_apply_fills_gaps_without_overwriting_existing(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher(
        {TWEET_A: ok_result(TWEET_A), TWEET_B: ok_result(TWEET_B, with_media=False)}
    )

    result = enrich_database(
        database, apply=True, sleep=0, fetcher=fetcher, backup_dir=database.parent / "backups"
    )

    assert result["applied"] is True
    assert result["ok"] == 2
    assert result["errors"] == 0
    assert result["updated_tweets"] == 2
    assert result["media_rows_added"] == 1
    assert result["media_rows_filled"] == 1
    assert result["snapshots"] == 2
    assert result["fields_filled"]["author_username"] == 2
    assert result["fields_filled"]["text"] == 1
    assert fetcher.calls == [TWEET_A, TWEET_B]

    with sqlite3.connect(database) as connection:
        connection.row_factory = sqlite3.Row
        tweet_a = connection.execute("SELECT * FROM tweets WHERE id=?", (TWEET_A,)).fetchone()
        tweet_b = connection.execute("SELECT * FROM tweets WHERE id=?", (TWEET_B,)).fetchone()
        assert tweet_a["author_username"] == "alice"
        assert tweet_a["author_name"] == "Alice"
        assert tweet_a["author_id"] == "42"
        assert tweet_a["text"] == "enriched text"
        assert tweet_a["created_at"] == "2026-12-21T00:00:00+00:00"
        assert tweet_a["quoted_tweet_id"] == "1600000000000000009"
        assert tweet_a["in_reply_to_id"] == "1600000000000000008"
        assert tweet_a["status"] == "available"
        assert tweet_a["last_checked_at"] is not None
        assert tweet_a["status_checked_at"] is not None
        assert tweet_a["enriched_at"] is not None
        # Existing good data is kept.
        assert tweet_b["text"] == "keep me"
        assert tweet_b["author_username"] == "alice"

        media = {
            row["media_url"]: row
            for row in connection.execute("SELECT * FROM tweet_media WHERE tweet_id=?", (TWEET_A,))
        }
        photo = media["https://pbs.twimg.com/media/ABC.jpg?name=orig"]
        assert photo["media_type"] == "photo"
        assert (photo["width"], photo["height"]) == (1200, 800)
        assert photo["alt_text"] == "alt"
        assert photo["media_id"] == "9001"
        video = media["https://video.twimg.com/v.mp4"]
        assert video["media_type"] == "video"
        assert video["duration_ms"] == 3930
        assert json.loads(video["variants_json"])[0]["container"] == "mp4"

        kinds = {
            row["kind"]
            for row in connection.execute(
                "SELECT kind FROM tweet_entities WHERE tweet_id=?", (TWEET_A,)
            )
        }
        assert kinds == {"url", "mention", "hashtag"}

        user = connection.execute("SELECT * FROM users WHERE user_id='42'").fetchone()
        assert user["handle"] == "alice"
        assert user["followers"] == 99
        assert user["verified"] == 1

        metric = connection.execute(
            "SELECT * FROM tweet_metrics WHERE tweet_id=?", (TWEET_A,)
        ).fetchone()
        assert metric["favorite_count"] == 12
        assert metric["view_count"] == 500

        snapshots = connection.execute("SELECT * FROM enrich_snapshots").fetchall()
        assert len(snapshots) == 2
        assert {row["outcome"] for row in snapshots} == {"ok"}
        assert {row["source"] for row in snapshots} == {"fxtwitter"}

    # The filled author and text are searchable through FTS.
    assert search(database, "enriched")[0]["id"] == TWEET_A
    assert search(database, "enriched", author="alice")[0]["id"] == TWEET_A
    summary = stats(database)
    assert summary["tweet_status"] == {"available": 2}
    assert summary["enriched"] == 2
    report = doctor(database)
    assert report["counts"]["tweets_dead"] == 0
    assert report["counts"]["enriched"] == 2
    # The backup was written before any change.
    assert result["backup"] is not None
    with sqlite3.connect(result["backup"]) as backup_connection:
        stored = backup_connection.execute(
            "SELECT author_username FROM tweets WHERE id=?", (TWEET_A,)
        ).fetchone()
        assert stored[0] == "unknown"


def test_tombstone_and_not_found_mark_status(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher(
        {
            TWEET_A: FetchResult(
                "tombstone",
                200,
                {"code": 200, "status": {"type": "tombstone", "reason": "deleted"}},
                "deleted",
            ),
            TWEET_B: FetchResult("not_found", 404, {"code": 404}, "missing"),
        }
    )

    result = enrich_database(database, apply=True, sleep=0, fetcher=fetcher)

    assert result["tombstone"] == 1
    assert result["not_found"] == 1
    assert result["status_changes"] == {"deleted": 1, "unavailable": 1}
    assert result["snapshots"] == 2
    with sqlite3.connect(database) as connection:
        rows = dict(connection.execute("SELECT id, status FROM tweets").fetchall())
        checked = connection.execute(
            "SELECT count(*) FROM tweets WHERE status_checked_at IS NULL"
        ).fetchone()[0]
        text = connection.execute("SELECT text FROM tweets WHERE id=?", (TWEET_A,)).fetchone()[0]
    assert rows == {TWEET_A: "deleted", TWEET_B: "unavailable"}
    assert checked == 0
    assert text == ""
    report = doctor(database)
    assert report["counts"]["tweets_dead"] == 2


def test_unknown_tombstone_reason_falls_back_to_unavailable(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher(
        {
            TWEET_A: FetchResult(
                "tombstone", 200, {"code": 200, "status": {"type": "tombstone"}}, "weird"
            ),
            TWEET_B: ok_result(TWEET_B),
        }
    )
    result = enrich_database(database, apply=True, sleep=0, fetcher=fetcher)
    assert result["status_changes"] == {"unavailable": 1}
    assert result["ok"] == 1


def test_errors_are_counted_and_not_marked_checked(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher(
        {
            TWEET_A: FetchResult("error", 500, None, "boom"),
            TWEET_B: ok_result(TWEET_B),
        }
    )

    result = enrich_database(database, apply=True, sleep=0, fetcher=fetcher)

    assert result["errors"] == 1
    assert result["ok"] == 1
    assert result["error_samples"] == [f"{TWEET_A}: boom"]
    with sqlite3.connect(database) as connection:
        row = connection.execute(
            "SELECT status, status_checked_at FROM tweets WHERE id=?", (TWEET_A,)
        ).fetchone()
    assert row == ("available", None)


def test_invalid_payload_counts_as_error(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher(
        {
            TWEET_A: FetchResult("ok", 200, {"code": 200, "status": {"type": "status"}}),
            TWEET_B: ok_result(TWEET_B),
        }
    )
    result = enrich_database(database, apply=True, sleep=0, fetcher=fetcher)
    assert result["errors"] == 1
    assert "tweet id is missing" in result["error_samples"][0]


def test_rate_limit_aborts_the_run(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher({TWEET_A: FetchResult("error", 429, None, "rate limited")})

    result = enrich_database(database, apply=True, sleep=0, fetcher=fetcher)

    assert result["aborted"] == "rate_limited"
    assert result["processed"] == 1
    assert fetcher.calls == [TWEET_A]


def test_limit_and_sleep_are_respected(database, write_json, tmp_path):
    seed(database, write_json)
    fetcher = FakeFetcher({TWEET_A: ok_result(TWEET_A), TWEET_B: ok_result(TWEET_B)})

    limited = enrich_database(database, apply=True, sleep=0, limit=1, fetcher=fetcher)
    assert limited["candidates"] == 1
    assert limited["ok"] == 1
    assert fetcher.calls == [TWEET_A]

    waits: list[float] = []
    fetcher = FakeFetcher({TWEET_A: ok_result(TWEET_A), TWEET_B: ok_result(TWEET_B)})
    rest = enrich_database(database, apply=True, sleep=0.5, fetcher=fetcher, sleeper=waits.append)
    assert rest["candidates"] == 1  # only TWEET_B still lacks an author
    assert fetcher.calls == [TWEET_B]
    assert waits == []

    # A fresh database has two candidates, so one sleep happens between requests.
    other = tmp_path / "other.sqlite3"
    seed(other, write_json)
    waits.clear()
    fetcher = FakeFetcher({TWEET_A: ok_result(TWEET_A), TWEET_B: ok_result(TWEET_B)})
    both = enrich_database(other, apply=True, sleep=0.5, fetcher=fetcher, sleeper=waits.append)
    assert both["ok"] == 2
    assert waits == [0.5]


def test_status_mode_selects_unchecked_tweets(database, write_json):
    seed(database, write_json)
    fetcher = FakeFetcher({TWEET_A: ok_result(TWEET_A), TWEET_B: ok_result(TWEET_B)})

    dry = enrich_database(database, only="status")
    assert dry["by_category"] == {"author": 0, "media": 0, "status": 2}

    enrich_database(database, apply=True, only="status", sleep=0, fetcher=fetcher)
    assert enrich_database(database, only="status")["candidates"] == 0
    # max_age_days=0 re-selects everything that was checked before "now".
    assert enrich_database(database, only="status", max_age_days=0)["candidates"] == 2
    assert enrich_database(database, only="author")["candidates"] == 0


def test_invalid_arguments_are_rejected(database, write_json, tmp_path):
    seed(database, write_json)
    with pytest.raises(ValueError):
        enrich_database(database, only="bogus")
    with pytest.raises(ValueError):
        enrich_database(database, limit=0)
    with pytest.raises(ValueError):
        enrich_database(database, sleep=-1)
    with pytest.raises(ValueError):
        enrich_database(database, max_age_days=-1)
    with pytest.raises(FileNotFoundError):
        enrich_database(tmp_path / "missing.sqlite3")


def test_fx_status_to_record_maps_fields():
    record = fx_status_to_record(fx_status())
    assert record["id"] == TWEET_A
    assert record["author"] == {"screen_name": "alice", "name": "Alice"}
    assert record["author_id"] == "42"
    assert record["author_verified"] is True
    assert record["metrics"]["favorite"] == 12
    assert record["metrics"]["views"] == 500
    assert record["relations"] == {
        "quoted_id": "1600000000000000009",
        "in_reply_to_id": "1600000000000000008",
    }
    assert record["entities"] == {
        "hashtags": [{"text": "tag"}],
        "user_mentions": [{"screen_name": "bob"}],
        "urls": [{"url": "https://t.co/x", "expanded_url": "https://example.com"}],
    }
    assert record["media"][0]["type"] == "photo"
    assert record["media"][1]["duration_ms"] == 3930
    assert json.loads(record["media"][1]["variants"])[0]["container"] == "mp4"
    # Non-numeric relation ids are ignored.
    broken = fx_status()
    broken["quote"] = {"id": "not-a-number"}
    broken["replying_to"] = {"status": "https://x.com/i/status/1"}
    assert fx_status_to_record(broken)["relations"] == {
        "quoted_id": None,
        "in_reply_to_id": None,
    }


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_returning(body: bytes, status: int = 200):
    seen = {}

    def _opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["user_agent"] = request.get_header("User-agent")
        return FakeResponse(body, status)

    return _opener, seen


def test_fetch_fx_status_success():
    body = json.dumps({"code": 200, "status": {"type": "status", "id": TWEET_A}}).encode()
    opener, seen = opener_returning(body)
    result = fetch_fx_status(TWEET_A, opener=opener, timeout=5)
    assert result.outcome == "ok"
    assert result.http_status == 200
    assert result.payload is not None
    assert seen["url"] == f"https://api.fxtwitter.com/2/status/{TWEET_A}"
    assert seen["user_agent"].startswith("x-local-archive/")


def test_fetch_fx_status_checks_body_code_on_http_200():
    body = json.dumps({"code": 404, "message": "gone", "status": None}).encode()
    opener, _ = opener_returning(body, 200)
    result = fetch_fx_status(TWEET_A, opener=opener)
    assert result.outcome == "not_found"
    assert result.message == "gone"


def test_fetch_fx_status_tombstone_and_unexpected_type():
    tombstone = json.dumps(
        {"code": 200, "status": {"type": "tombstone", "reason": "suspended"}}
    ).encode()
    result = fetch_fx_status(TWEET_A, opener=opener_returning(tombstone)[0])
    assert result.outcome == "tombstone"
    assert result.message == "suspended"

    other = json.dumps({"code": 200, "status": {"type": "poll"}}).encode()
    result = fetch_fx_status(TWEET_A, opener=opener_returning(other)[0])
    assert result.outcome == "error"

    missing_status = json.dumps({"code": 200, "status": None}).encode()
    result = fetch_fx_status(TWEET_A, opener=opener_returning(missing_status)[0])
    assert result.outcome == "error"


def test_fetch_fx_status_handles_http_errors_and_network_failures():
    error_body = json.dumps({"code": 429, "message": "slow down"}).encode()

    def rate_limited(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url, 429, "Too Many Requests", None, io.BytesIO(error_body)
        )

    result = fetch_fx_status(TWEET_A, opener=rate_limited)
    assert result.outcome == "error"
    assert result.http_status == 429
    assert "slow down" in result.message

    def not_found(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", None, None)

    assert fetch_fx_status(TWEET_A, opener=not_found).outcome == "not_found"

    def offline(request, timeout=None):
        raise urllib.error.URLError("dns failure")

    result = fetch_fx_status(TWEET_A, opener=offline)
    assert result.outcome == "error"
    assert "network error" in result.message

    result = fetch_fx_status(TWEET_A, opener=opener_returning(b"<html>")[0])
    assert result.outcome == "error"
    assert "non-JSON" in result.message


def test_cli_enrich_dry_run(database, write_json, capsys):
    seed(database, write_json)
    assert main(["--database", str(database), "enrich"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["applied"] is False
    assert output["candidates"] == 2
    assert output["by_category"]["media"] == 1
