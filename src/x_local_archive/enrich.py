"""Opt-in enrichment from the public FxTwitter API (api.fxtwitter.com).

The userscript collector only sees what X's own pages load, so older exports
left gaps: unknown authors, unknown media types, missing relations — and there
is no way to tell whether a bookmarked post still exists. FxTwitter is a
public, read-only JSON API that returns a single post by snowflake id. It
needs no account or API key and is enough to fill those gaps without reading
cookies or issuing authenticated X calls.

It deliberately does *not* replace the collector: FxTwitter has no bookmarks
or likes endpoints, so archive membership still comes from the userscript.

Safety rules kept from the rest of the project:

- dry-run by default; ``apply=True`` writes and only after a verified backup;
- only fills missing fields — never overwrites data already captured;
- the original import record in ``tweets.raw_json`` is left untouched; every
  API response used is archived in ``enrich_snapshots`` for provenance;
- one request per tweet, paced by ``sleep`` (default 1s), far below the
  documented 1000 requests/minute/IP limit;
- resumable: a tweet is only marked ``status_checked_at`` after a definitive
  answer, so transient errors are retried on the next run.
"""

from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .db import (
    _connect_read,
    _int_or_none,
    _normalize,
    _sync_metrics,
    _sync_user,
    backup,
    connect,
    initialize,
    to_index_text,
    utc_now,
)

FX_BASE_URL = "https://api.fxtwitter.com"
FX_USER_AGENT = f"x-local-archive/{__version__}"
FX_SOURCE = "fxtwitter"

# Tombstone reasons documented by the API; anything else is treated as the
# generic "unavailable" status.
_KNOWN_REASONS = {"deleted", "suspended", "private", "blocked", "unavailable"}
_ENRICH_MODES = ("all", "author", "media", "status")


@dataclass(frozen=True)
class FetchResult:
    """Outcome of one status lookup.

    ``outcome`` is one of ``ok``, ``tombstone``, ``not_found`` or ``error``.
    For a tombstone, ``message`` carries the API's ``reason``.
    """

    outcome: str
    http_status: int | None = None
    payload: dict[str, Any] | None = None
    message: str = ""


def fetch_fx_status(
    tweet_id: str,
    *,
    base_url: str = FX_BASE_URL,
    timeout: float = 20.0,
    opener: Callable[..., Any] = urllib.request.urlopen,
) -> FetchResult:
    """Look up one post on FxTwitter. Never raises for network/HTTP failures."""
    url = f"{base_url.rstrip('/')}/2/status/{tweet_id}"
    request = urllib.request.Request(
        url, headers={"User-Agent": FX_USER_AGENT, "Accept": "application/json"}
    )
    http_status: int | None = None
    body: bytes | None = None
    try:
        with opener(request, timeout=timeout) as response:
            http_status = int(getattr(response, "status", 200))
            body = response.read()
    except urllib.error.HTTPError as error:
        http_status = int(error.code)
        try:
            body = error.read()
        except OSError:
            body = None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return FetchResult("error", message=f"network error: {error}")

    payload: Any = None
    if body:
        try:
            payload = json.loads(body.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            payload = None
    if not isinstance(payload, dict):
        if http_status == 404:
            return FetchResult("not_found", http_status=http_status, message="HTTP 404")
        return FetchResult(
            "error", http_status=http_status, message=f"non-JSON response (HTTP {http_status})"
        )
    return _classify(payload, http_status)


def _classify(payload: dict[str, Any], http_status: int | None) -> FetchResult:
    """Classify a JSON body. The body ``code`` is checked before HTTP status."""
    code = _int_or_none(payload.get("code"))
    if code is not None and code != 200:
        message = str(payload.get("message") or f"upstream code {code}")
        outcome = "not_found" if code == 404 else "error"
        return FetchResult(outcome, http_status=http_status, payload=payload, message=message)
    status = payload.get("status")
    if not isinstance(status, dict):
        outcome = "not_found" if http_status == 404 else "error"
        return FetchResult(
            outcome, http_status=http_status, payload=payload, message="response has no status"
        )
    kind = status.get("type")
    if kind == "tombstone":
        reason = str(status.get("reason") or "unavailable")
        return FetchResult("tombstone", http_status=http_status, payload=payload, message=reason)
    if kind == "status":
        return FetchResult("ok", http_status=http_status, payload=payload)
    return FetchResult(
        "error",
        http_status=http_status,
        payload=payload,
        message=f"unexpected status type: {kind!r}",
    )


def _fx_media(media: Any) -> list[dict[str, Any]]:
    """Convert FxTwitter's media object into the flat list ``_normalize`` reads."""
    data = _dict_of(media)
    items = data.get("all")
    if not isinstance(items, list):
        items = []
        for key in ("photos", "videos"):
            value = data.get(key)
            if isinstance(value, list):
                items.extend(value)
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        duration = item.get("duration")
        formats = item.get("formats")
        result.append(
            {
                "url": url,
                "type": str(item.get("type") or "unknown"),
                "media_id": str(item.get("id") or "") or None,
                "width": _int_or_none(item.get("width")),
                "height": _int_or_none(item.get("height")),
                # FxTwitter's `duration` mirrors X's duration_millis.
                "duration_ms": _int_or_none(round(duration))
                if isinstance(duration, (int, float)) and not isinstance(duration, bool)
                else None,
                "alt_text": item.get("altText"),
                "variants": json.dumps(formats, ensure_ascii=False, sort_keys=True)
                if isinstance(formats, list) and formats
                else None,
            }
        )
    return result


def _fx_entities(raw_text: Any) -> dict[str, list[dict[str, Any]]]:
    """Convert ``raw_text.facets`` into the entity dict ``_normalize`` reads."""
    raw = _dict_of(raw_text)
    facets = raw.get("facets")
    if not isinstance(facets, list):
        return {}
    hashtags: list[dict[str, Any]] = []
    mentions: list[dict[str, Any]] = []
    urls: list[dict[str, Any]] = []
    for facet in facets:
        if not isinstance(facet, dict):
            continue
        kind = facet.get("type")
        original = str(facet.get("original") or "")
        replacement = str(facet.get("replacement") or "")
        if kind == "hashtag":
            tag = (replacement or original).lstrip("#")
            if tag:
                hashtags.append({"text": tag})
        elif kind == "mention":
            handle = original.lstrip("@")
            if handle:
                mentions.append({"screen_name": handle})
        elif kind == "url" and (original or replacement):
            urls.append({"url": original or replacement, "expanded_url": replacement or original})
    entities: dict[str, list[dict[str, Any]]] = {}
    if hashtags:
        entities["hashtags"] = hashtags
    if mentions:
        entities["user_mentions"] = mentions
    if urls:
        entities["urls"] = urls
    return entities


def _snowflake(value: Any) -> str | None:
    text = str(value or "").strip()
    return text if text.isdigit() else None


def _dict_of(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def fx_status_to_record(status: dict[str, Any]) -> dict[str, Any]:
    """Map an FxTwitter ``status`` object onto the record shape ``_normalize`` reads."""
    author = _dict_of(status.get("author"))
    verification = _dict_of(author.get("verification"))
    quote = _dict_of(status.get("quote"))
    replying = _dict_of(status.get("replying_to"))
    return {
        "id": str(status.get("id") or ""),
        "url": status.get("url"),
        "text": status.get("text") or "",
        "created_at": status.get("created_at"),
        "lang": status.get("lang"),
        "source": status.get("source"),
        "author": {"screen_name": author.get("screen_name"), "name": author.get("name")},
        "author_id": author.get("id"),
        "author_followers": author.get("followers"),
        "author_verified": verification.get("verified"),
        "author_avatar": author.get("avatar_url"),
        "media": _fx_media(status.get("media")),
        "entities": _fx_entities(status.get("raw_text")),
        "metrics": {
            "favorite": status.get("likes"),
            "retweet": status.get("reposts"),
            "reply": status.get("replies"),
            "quote": status.get("quotes"),
            "bookmark": status.get("bookmarks"),
            "views": status.get("views"),
        },
        "relations": {
            "quoted_id": _snowflake(quote.get("id")),
            "in_reply_to_id": _snowflake(replying.get("status")),
        },
        "status": "available",
    }


def _select_candidates(
    connection: sqlite3.Connection,
    only: str,
    max_age_days: float | None,
    limit: int | None,
) -> tuple[list[str], dict[str, int]]:
    buckets: dict[str, list[str]] = {"author": [], "media": [], "status": []}
    if only in ("all", "author"):
        buckets["author"] = [
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM tweets WHERE author_username IN ('', 'unknown') ORDER BY id"
            )
        ]
    if only in ("all", "media"):
        buckets["media"] = [
            str(row["id"])
            for row in connection.execute(
                """SELECT DISTINCT t.id FROM tweets t JOIN tweet_media m ON m.tweet_id=t.id
                WHERE m.media_type IS NULL OR m.media_type IN ('', 'unknown') ORDER BY t.id"""
            )
        ]
    if only == "status":
        if max_age_days is None:
            rows = connection.execute(
                "SELECT id FROM tweets WHERE status_checked_at IS NULL ORDER BY id"
            ).fetchall()
        else:
            cutoff = (datetime.now(UTC) - timedelta(days=max_age_days)).isoformat(
                timespec="seconds"
            )
            rows = connection.execute(
                "SELECT id FROM tweets WHERE status_checked_at IS NULL OR status_checked_at <= ?"
                " ORDER BY id",
                (cutoff,),
            ).fetchall()
        buckets["status"] = [str(row["id"]) for row in rows]
    ordered = list(dict.fromkeys([*buckets["author"], *buckets["media"], *buckets["status"]]))
    if limit is not None:
        ordered = ordered[:limit]
    return ordered, {key: len(value) for key, value in buckets.items()}


def _match_media(rows: list[sqlite3.Row], item: dict[str, Any]) -> sqlite3.Row | None:
    media_id = item.get("media_id")
    if media_id:
        for row in rows:
            if row["media_id"] == media_id:
                return row
    url = item["url"]
    for row in rows:
        if row["media_url"] == url:
            return row
    base = url.split("?", 1)[0]
    for row in rows:
        if str(row["media_url"]).split("?", 1)[0] == base:
            return row
    return None


def _merge_media(connection: sqlite3.Connection, tweet: dict[str, Any]) -> tuple[int, int]:
    """Fill missing media metadata without removing existing rows or values."""
    rows = connection.execute(
        "SELECT * FROM tweet_media WHERE tweet_id=?", (tweet["id"],)
    ).fetchall()
    added = filled = 0
    for item in tweet["media"]:
        match = _match_media(rows, item)
        if match is None:
            connection.execute(
                """INSERT INTO tweet_media(tweet_id,media_url,media_type,media_id,width,
                height,duration_ms,alt_text,variants_json) VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    tweet["id"],
                    item["url"],
                    item["type"],
                    item.get("media_id"),
                    item.get("width"),
                    item.get("height"),
                    item.get("duration_ms"),
                    item.get("alt_text"),
                    item.get("variants"),
                ),
            )
            added += 1
            continue
        updates: dict[str, Any] = {}
        if match["media_type"] in (None, "", "unknown") and item["type"] not in (
            None,
            "",
            "unknown",
        ):
            updates["media_type"] = item["type"]
        for column in ("media_id", "width", "height", "duration_ms", "alt_text", "variants_json"):
            if match[column] in (None, "") and item.get(column) not in (None, ""):
                updates[column] = item[column]
        if updates:
            assignments = ",".join(f"{column}=?" for column in updates)
            connection.execute(
                f"UPDATE tweet_media SET {assignments} WHERE id=?",
                (*updates.values(), match["id"]),
            )
            filled += 1
    return added, filled


def _merge_entities(connection: sqlite3.Connection, tweet: dict[str, Any]) -> None:
    rows = [
        (tweet["id"], item["kind"], item["value"], item["expanded"]) for item in tweet["entities"]
    ]
    if rows:
        connection.executemany(
            "INSERT OR IGNORE INTO tweet_entities(tweet_id,kind,value,expanded) VALUES(?,?,?,?)",
            rows,
        )


def _apply_record(
    connection: sqlite3.Connection, tweet: dict[str, Any], now: str
) -> tuple[dict[str, int], int, int]:
    """Fill only what the stored tweet is missing. Returns filled fields/media counts."""
    stored = connection.execute("SELECT * FROM tweets WHERE id=?", (tweet["id"],)).fetchone()
    if stored is None:
        return {}, 0, 0
    filled: dict[str, int] = {}
    updates: dict[str, Any] = {}
    if stored["author_username"] in ("", "unknown") and tweet["author_username"] not in (
        "",
        "unknown",
    ):
        updates["author_username"] = tweet["author_username"]
        filled["author_username"] = 1
    if not (stored["author_name"] or "") and tweet["author_name"]:
        updates["author_name"] = tweet["author_name"]
        filled["author_name"] = 1
    if not (stored["text"] or "") and tweet["text"]:
        updates["text"] = tweet["text"]
        filled["text"] = 1
    offered = {
        "author_id": tweet["author_id"],
        "created_at": tweet["created_at"],
        "url": tweet["url"],
        "lang": tweet["lang"],
        "source": tweet["source"],
        "conversation_id": tweet["relations"]["conversation_id"],
        "in_reply_to_id": tweet["relations"]["in_reply_to_id"],
        "quoted_tweet_id": tweet["relations"]["quoted_id"],
        "retweeted_tweet_id": tweet["relations"]["retweeted_id"],
    }
    for column, value in offered.items():
        if stored[column] in (None, "") and value not in (None, ""):
            updates[column] = value
            filled[column] = 1
    if any(key in updates for key in ("text", "author_name", "author_username")):
        effective_text = updates.get("text", stored["text"])
        effective_author_name = updates.get("author_name", stored["author_name"] or "")
        updates["fts_text"] = to_index_text(effective_text)
        updates["fts_author"] = to_index_text(effective_author_name)
    updates["status"] = "available"
    updates["last_checked_at"] = now
    updates["status_checked_at"] = now
    updates["enriched_at"] = now
    updates["updated_at"] = now
    assignments = ",".join(f"{column}=?" for column in updates)
    connection.execute(
        f"UPDATE tweets SET {assignments} WHERE id=?",
        (*updates.values(), tweet["id"]),
    )
    media_added, media_filled = _merge_media(connection, tweet)
    _merge_entities(connection, tweet)
    _sync_user(connection, tweet, now)
    _sync_metrics(connection, tweet, now)
    return filled, media_added, media_filled


def _mark_status(connection: sqlite3.Connection, tweet_id: str, status: str, now: str) -> None:
    connection.execute(
        "UPDATE tweets SET status=?, last_checked_at=?, status_checked_at=?, updated_at=?"
        " WHERE id=?",
        (status, now, now, now, tweet_id),
    )


def _store_snapshot(
    connection: sqlite3.Connection, tweet_id: str, fetched_at: str, fetched: FetchResult
) -> None:
    payload_json = (
        json.dumps(fetched.payload, ensure_ascii=False, sort_keys=True)
        if fetched.payload is not None
        else None
    )
    connection.execute(
        """INSERT INTO enrich_snapshots(tweet_id,fetched_at,source,http_status,outcome,
        payload_json) VALUES(?,?,?,?,?,?)
        ON CONFLICT(tweet_id,fetched_at) DO UPDATE SET
        source=excluded.source, http_status=excluded.http_status,
        outcome=excluded.outcome, payload_json=excluded.payload_json""",
        (tweet_id, fetched_at, FX_SOURCE, fetched.http_status, fetched.outcome, payload_json),
    )


def enrich_database(
    database: str | Path,
    *,
    apply: bool = False,
    only: str = "all",
    limit: int | None = None,
    sleep: float = 1.0,
    max_age_days: float | None = None,
    base_url: str = FX_BASE_URL,
    timeout: float = 20.0,
    backup_dir: str | Path | None = None,
    fetcher: Callable[[str], FetchResult] | None = None,
    sleeper: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Report (and with ``apply=True`` fill) gaps using the public FxTwitter API."""
    if only not in _ENRICH_MODES:
        raise ValueError(f"only must be one of {', '.join(_ENRICH_MODES)}")
    if limit is not None and limit < 1:
        raise ValueError("limit must be >= 1")
    if sleep < 0:
        raise ValueError("sleep must be >= 0")
    if max_age_days is not None and max_age_days < 0:
        raise ValueError("max_age_days must be >= 0")
    database = Path(database)
    if not database.is_file():
        raise FileNotFoundError(f"database does not exist: {database}")

    initialize(database)
    with closing(_connect_read(database)) as connection:
        candidates, by_category = _select_candidates(connection, only, max_age_days, limit)

    result: dict[str, Any] = {
        "database": str(database.resolve()),
        "only": only,
        "applied": False,
        "candidates": len(candidates),
        "by_category": by_category,
        "processed": 0,
        "ok": 0,
        "tombstone": 0,
        "not_found": 0,
        "errors": 0,
        "updated_tweets": 0,
        "fields_filled": {},
        "media_rows_added": 0,
        "media_rows_filled": 0,
        "status_changes": {},
        "snapshots": 0,
        "backup": None,
        "aborted": None,
        "error_samples": [],
    }
    if not apply or not candidates:
        return result

    backup_path = backup(database, backup_dir) if backup_dir is not None else None
    fetch = fetcher or (
        lambda tweet_id: fetch_fx_status(tweet_id, base_url=base_url, timeout=timeout)
    )
    fields_filled: dict[str, int] = {}
    status_changes: dict[str, int] = {}
    error_samples: list[str] = []
    ok = tombstone = not_found = errors = updated = media_added = media_filled = snapshots = 0
    processed = 0
    aborted: str | None = None

    with closing(connect(database)) as connection:
        for index, tweet_id in enumerate(candidates):
            if index and sleep > 0:
                sleeper(sleep)
            fetched = fetch(tweet_id)
            processed += 1
            now = utc_now()
            with connection:
                if fetched.outcome == "ok" and fetched.payload is not None:
                    status_obj = fetched.payload.get("status")
                    try:
                        if not isinstance(status_obj, dict):
                            raise ValueError("response has no status object")
                        normalized = _normalize(fx_status_to_record(status_obj))
                    except (KeyError, TypeError, ValueError) as exc:
                        errors += 1
                        error_samples.append(f"{tweet_id}: {exc}")
                        continue
                    filled, added, filled_media = _apply_record(connection, normalized, now)
                    ok += 1
                    updated += 1
                    for key in filled:
                        fields_filled[key] = fields_filled.get(key, 0) + 1
                    media_added += added
                    media_filled += filled_media
                    _store_snapshot(connection, tweet_id, now, fetched)
                    snapshots += 1
                elif fetched.outcome == "tombstone":
                    reason = fetched.message if fetched.message in _KNOWN_REASONS else "unavailable"
                    _mark_status(connection, tweet_id, reason, now)
                    status_changes[reason] = status_changes.get(reason, 0) + 1
                    _store_snapshot(connection, tweet_id, now, fetched)
                    tombstone += 1
                    snapshots += 1
                elif fetched.outcome == "not_found":
                    _mark_status(connection, tweet_id, "unavailable", now)
                    status_changes["unavailable"] = status_changes.get("unavailable", 0) + 1
                    _store_snapshot(connection, tweet_id, now, fetched)
                    not_found += 1
                    snapshots += 1
                else:
                    errors += 1
                    error_samples.append(f"{tweet_id}: {fetched.message or 'error'}")
                    if fetched.http_status == 429:
                        aborted = "rate_limited"
                        break

    result.update(
        applied=True,
        processed=processed,
        ok=ok,
        tombstone=tombstone,
        not_found=not_found,
        errors=errors,
        updated_tweets=updated,
        fields_filled=fields_filled,
        media_rows_added=media_added,
        media_rows_filled=media_filled,
        status_changes=status_changes,
        snapshots=snapshots,
        backup=str(backup_path) if backup_path else None,
        aborted=aborted,
        error_samples=error_samples[:5],
    )
    return result
