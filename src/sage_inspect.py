"""Read-only HTML memory inspector (R7-C3), extracted from sage_mcp_server.

Pure render functions are unit-tested without a database. The route handler in
sage_mcp_server calls fetch_inspect_data + render_inspect + INSPECT_CSP headers.
"""
from __future__ import annotations

import html

import asyncpg

INSPECT_RECENT_FACTS = 50
INSPECT_SUPERSEDED = 25
INSPECT_TEXT_PREVIEW = 300
INSPECT_CSP = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"

INSPECT_RESPONSE_HEADERS = {
    "Content-Security-Policy": INSPECT_CSP,
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

INSPECT_STYLE = """
body{font:14px/1.5 system-ui,sans-serif;margin:2rem auto;max-width:70rem;padding:0 1rem}
h1{font-size:1.4rem;margin-bottom:0}h2{font-size:1.05rem;margin-top:2rem}
.sub{color:#666;font-size:.85rem;margin-top:.25rem}
table{border-collapse:collapse;width:100%;margin-top:.5rem}
th,td{text-align:left;padding:.35rem .6rem;border-bottom:1px solid #ddd;vertical-align:top}
th{font-weight:600;background:#f6f6f6;position:sticky;top:0}
.num{font-variant-numeric:tabular-nums}
.mono{font-family:ui-monospace,monospace;font-size:.85em;color:#555}
.doc{white-space:pre-wrap;background:#f6f6f6;padding:.75rem;border-radius:4px}
.empty{color:#888;font-style:italic}
@media(prefers-color-scheme:dark){
 body{background:#111;color:#ddd}th{background:#1c1c1c}th,td{border-color:#333}
 .doc{background:#1c1c1c}.mono{color:#aaa}}
"""


def esc(value: object) -> str:
    """HTML-escape for inspection page (public alias: _esc in tests)."""
    if value is None:
        return "—"
    return html.escape(str(value), quote=True)


_esc = esc  # tests import _esc


def preview(text: str | None, limit: int = INSPECT_TEXT_PREVIEW) -> str:
    if not text:
        return "<span class='empty'>(empty)</span>"
    clipped = text[:limit]
    suffix = "…" if len(text) > limit else ""
    return esc(clipped) + suffix


_preview = preview


def table(headers: list[str], rows: list[list[str]], *, empty: str) -> str:
    if not rows:
        return f"<p class='empty'>{esc(empty)}</p>"
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


_table = table


def render_inspect(data: dict) -> str:
    """Build full HTML document from fetch_inspect_data payload."""
    doc = data.get("profile_doc") or ""
    doc_html = (
        f"<div class='doc'>{esc(doc)}</div>"
        if doc
        else "<p class='empty'>No profile doc yet — the worker writes one "
        "after PROFILE_UPDATE_THRESHOLD records.</p>"
    )

    counts = table(
        ["fact_type", "status", "count"],
        [
            [esc(c["fact_type"]), esc(c["status"]), f"<span class='num'>{esc(c['n'])}</span>"]
            for c in data.get("counts", [])
        ],
        empty="No facts stored for this profile.",
    )

    recent = table(
        ["created", "type", "conf", "source", "text"],
        [
            [
                esc(f["created_at"]),
                esc(f["fact_type"]),
                esc(f["confidence"]),
                esc(f["source"]),
                preview(f["text"]),
            ]
            for f in data.get("recent", [])
        ],
        empty="No active facts.",
    )

    superseded = table(
        ["superseded at", "old text", "replaced by"],
        [
            [
                esc(s["created_at"]),
                preview(s["text"]),
                f"<span class='mono'>{esc(s['superseded_by'])}</span>",
            ]
            for s in data.get("superseded", [])
        ],
        empty="Nothing superseded yet.",
    )

    topics = table(
        ["updated", "title", "summary", "records"],
        [
            [
                esc(t["updated_at"]),
                esc(t["title"]),
                preview(t["summary"]),
                f"<span class='num'>{esc(t['n_records'])}</span>",
            ]
            for t in data.get("topics", [])
        ],
        empty="No topic tracks yet.",
    )

    cp = data.get("checkpoint")
    checkpoint = (
        table(
            [
                "last message consolidated",
                "records since topic update",
                "records since profile update",
                "checkpoint updated",
            ],
            [
                [
                    esc(cp["last_message_created_at"]),
                    f"<span class='num'>{esc(cp['records_since_topic_update'])}</span>",
                    f"<span class='num'>{esc(cp['records_since_profile_update'])}</span>",
                    esc(cp["updated_at"]),
                ]
            ],
            empty="",
        )
        if cp
        else "<p class='empty'>No consolidation checkpoint — the worker has not run "
        "for this profile yet.</p>"
    )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>SAGE memory inspector</title>"
        f"<style>{INSPECT_STYLE}</style></head><body>"
        "<h1>SAGE memory inspector</h1>"
        "<p class='sub'>Read-only. Scoped to the authenticated profile by RLS. "
        "All content below is stored, untrusted text — it is displayed, never executed.</p>"
        f"<h2>Profile doc (L3)</h2>{doc_html}"
        f"<h2>Topic tracks (L2)</h2>{topics}"
        f"<h2>Record counts</h2>{counts}"
        f"<h2>Recent active facts (L1, newest {INSPECT_RECENT_FACTS})</h2>{recent}"
        f"<h2>Supersede chain (last {INSPECT_SUPERSEDED})</h2>{superseded}"
        f"<h2>Consolidation checkpoint</h2>{checkpoint}"
        "</body></html>"
    )


_render_inspect = render_inspect


async def fetch_inspect_data(conn: asyncpg.Connection, profile_id: str) -> dict:
    """Run bounded inspect queries inside an existing tenant-scoped transaction."""
    profile_row = await conn.fetchrow(
        "SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1",
        profile_id,
    )
    count_rows = await conn.fetch(
        "SELECT fact_type, status, COUNT(*) AS n FROM facts "
        "WHERE profile_id = $1 GROUP BY fact_type, status ORDER BY n DESC",
        profile_id,
    )
    recent_rows = await conn.fetch(
        "SELECT text, fact_type, source, confidence, created_at FROM facts "
        "WHERE profile_id = $1 AND status = 'active' "
        "ORDER BY created_at DESC LIMIT $2",
        profile_id,
        INSPECT_RECENT_FACTS,
    )
    superseded_rows = await conn.fetch(
        "SELECT text, superseded_by, created_at FROM facts "
        "WHERE profile_id = $1 AND status = 'superseded' "
        "ORDER BY created_at DESC LIMIT $2",
        profile_id,
        INSPECT_SUPERSEDED,
    )
    topic_rows = await conn.fetch(
        "SELECT title, summary, record_ids, updated_at FROM topic_tracks "
        "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
        profile_id,
    )
    checkpoint_row = await conn.fetchrow(
        "SELECT last_message_created_at, records_since_topic_update, "
        "records_since_profile_update, updated_at "
        "FROM consolidation_state WHERE profile_id = $1",
        profile_id,
    )

    return {
        "profile_doc": profile_row["profile_doc"] if profile_row else "",
        "profile_doc_updated_at": profile_row["profile_doc_updated_at"] if profile_row else None,
        "counts": [dict(r) for r in count_rows],
        "recent": [dict(r) for r in recent_rows],
        "superseded": [dict(r) for r in superseded_rows],
        "topics": [
            {
                "title": r["title"],
                "summary": r["summary"],
                "n_records": len(r["record_ids"] or []),
                "updated_at": r["updated_at"],
            }
            for r in topic_rows
        ],
        "checkpoint": dict(checkpoint_row) if checkpoint_row else None,
    }
