from __future__ import annotations

import base64
import csv
import difflib
import io
import json
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("DB_PATH", str(BASE_DIR / "data" / "hardware.db")))
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.environ.get("GITHUB_REPO", "bfish2/hardware-drawers").strip()
GITHUB_BRANCH = os.environ.get("GITHUB_BRANCH", "main").strip()
GITHUB_BACKUP_PATH = os.environ.get("GITHUB_BACKUP_PATH", "hardware-drawers-backup.json").strip()

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


def get_db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS cabinets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                letter TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL DEFAULT '',
                cols INTEGER NOT NULL DEFAULT 6,
                rows INTEGER NOT NULL DEFAULT 5,
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS drawers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cabinet_id INTEGER NOT NULL,
                row_num INTEGER NOT NULL,
                col_num INTEGER NOT NULL,
                row_span INTEGER NOT NULL DEFAULT 1,
                col_span INTEGER NOT NULL DEFAULT 1,
                custom_label TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (cabinet_id) REFERENCES cabinets(id) ON DELETE CASCADE,
                UNIQUE (cabinet_id, row_num, col_num)
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                drawer_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                position TEXT NOT NULL DEFAULT 'Full',
                tags TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (drawer_id) REFERENCES drawers(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_drawers_cabinet ON drawers(cabinet_id);
            CREATE INDEX IF NOT EXISTS idx_items_drawer ON items(drawer_id);
            """
        )

        # Seed one example cabinet on very first launch so the UI demonstrates
        # small drawers, 3 medium drawers, 1 large bottom drawer, and Front/Back items.
        count = conn.execute("SELECT COUNT(*) FROM cabinets").fetchone()[0]
        if count == 0 and os.environ.get("SKIP_SEED", "").lower() not in ("1", "true", "yes"):
            _seed_example(conn)


def _seed_example(conn: sqlite3.Connection) -> None:
    cur = conn.execute(
        "INSERT INTO cabinets (letter, name, cols, rows, sort_order) VALUES (?, ?, ?, ?, ?)",
        ("A", "Example Fasteners Cabinet", 6, 5, 0),
    )
    cab_id = cur.lastrowid

    # Rows 1-3: 6 small 1x1 drawers per row
    drawer_ids: dict[tuple[int, int], int] = {}
    for r in range(1, 4):
        for c in range(1, 7):
            dcur = conn.execute(
                "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                (cab_id, r, c),
            )
            drawer_ids[(r, c)] = dcur.lastrowid

    # Row 4: 3 medium drawers (each spanning 2 columns)
    for c in (1, 3, 5):
        dcur = conn.execute(
            "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 2)",
            (cab_id, 4, c),
        )
        drawer_ids[(4, c)] = dcur.lastrowid

    # Row 5: 1 large bottom drawer (spanning all 6 columns)
    dcur = conn.execute(
        "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 6)",
        (cab_id, 5, 1),
    )
    drawer_ids[(5, 1)] = dcur.lastrowid

    sample_items = [
        (drawer_ids[(1, 1)], "M3 x 8mm Socket Head Cap Screws", "Front", "M3, metric, stainless, bolts"),
        (drawer_ids[(1, 1)], "M3 x 12mm Socket Head Cap Screws", "Back", "M3, metric, stainless, bolts"),
        (drawer_ids[(1, 2)], "M3 Hex Nuts & Lock Washers", "Full", "M3, metric, nuts, washers"),
        (drawer_ids[(1, 3)], "M4 x 16mm Pan Head Screws", "Front", "M4, metric, screws"),
        (drawer_ids[(1, 3)], "M4 x 25mm Pan Head Screws", "Back", "M4, metric, screws"),
        (drawer_ids[(2, 1)], "#8 x 1-1/4\" Coarse Drywall Screws", "Full", "drywall, wood, screws"),
        (drawer_ids[(2, 2)], "Plastic Ribbed Wall Anchors #6-#8", "Front", "anchors, drywall, mounting"),
        (drawer_ids[(2, 2)], "Brass Threaded Inserts M4", "Back", "3d-print, inserts, brass, M4"),
        (drawer_ids[(3, 4)], "1/4-20 Wing Nuts", "Full", "imperial, nuts, 1/4-20"),
        (drawer_ids[(4, 1)], "Assorted Heat Shrink Tubing", "Left", "electrical, wiring"),
        (drawer_ids[(4, 1)], "WAGO 221 Lever Connectors", "Right", "electrical, wago, connectors"),
        (drawer_ids[(4, 3)], "Zip Ties 4\" & 8\" Black", "Full", "cable, organizing, electrical"),
        (drawer_ids[(5, 1)], "Long Carriage Bolts & Heavy Brackets", "Full", "structural, large, brackets"),
    ]
    conn.executemany(
        "INSERT INTO items (drawer_id, name, position, tags) VALUES (?, ?, ?, ?)",
        sample_items,
    )


def compute_drawer_codes(letter: str, drawers: list[sqlite3.Row]) -> dict[int, str]:
    """Compute human-friendly drawer codes: LETTER-ROW-INDEX (left-to-right per row).

    For standard rows (all 1x1), INDEX matches column number 1..cols.
    For merged rows (e.g., 3 medium drawers in row 4, or 1 large drawer in row 5),
    drawers are numbered cleanly left-to-right (e.g., A-4-1, A-4-2, A-4-3 and A-5-1).
    If a drawer has a custom_label, that label is returned instead.
    """
    by_row: dict[int, list[sqlite3.Row]] = {}
    for d in drawers:
        by_row.setdefault(d["row_num"], []).append(d)

    codes: dict[int, str] = {}
    for row_num, row_drawers in by_row.items():
        row_drawers.sort(key=lambda d: d["col_num"])
        for idx, d in enumerate(row_drawers, start=1):
            custom = (d["custom_label"] or "").strip()
            codes[d["id"]] = custom if custom else f"{letter}-{row_num}-{idx}"
    return codes


def fetch_full_catalog(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    cabinets = conn.execute(
        "SELECT * FROM cabinets ORDER BY letter ASC"
    ).fetchall()
    all_drawers = conn.execute(
        "SELECT * FROM drawers ORDER BY cabinet_id, row_num, col_num"
    ).fetchall()
    all_items = conn.execute(
        "SELECT * FROM items ORDER BY id ASC"
    ).fetchall()

    pos_rank = {
        "Full": 0,
        "Front": 1,
        "Back": 2,
        "Left": 3,
        "Right": 4,
        "Front-Left": 5,
        "Front-Right": 6,
        "Back-Left": 7,
        "Back-Right": 8,
    }

    drawers_by_cab: dict[int, list[sqlite3.Row]] = {}
    for d in all_drawers:
        drawers_by_cab.setdefault(d["cabinet_id"], []).append(d)

    items_by_drawer: dict[int, list[dict[str, Any]]] = {}
    for it in all_items:
        items_by_drawer.setdefault(it["drawer_id"], []).append(
            {
                "id": it["id"],
                "drawer_id": it["drawer_id"],
                "name": it["name"],
                "position": it["position"],
                "tags": it["tags"],
                "tags_list": [t.strip() for t in (it["tags"] or "").split(",") if t.strip()],
                "created_at": it["created_at"],
                "updated_at": it["updated_at"],
            }
        )

    for item_list in items_by_drawer.values():
        item_list.sort(key=lambda x: (pos_rank.get(x["position"], 50), x["name"].lower()))

    result: list[dict[str, Any]] = []
    for cab in cabinets:
        cab_drawers = drawers_by_cab.get(cab["id"], [])
        codes = compute_drawer_codes(cab["letter"], cab_drawers)
        drawer_dicts = []
        total_items = 0
        for d in cab_drawers:
            d_items = items_by_drawer.get(d["id"], [])
            total_items += len(d_items)
            drawer_dicts.append(
                {
                    "id": d["id"],
                    "cabinet_id": d["cabinet_id"],
                    "row_num": d["row_num"],
                    "col_num": d["col_num"],
                    "row_span": d["row_span"],
                    "col_span": d["col_span"],
                    "custom_label": d["custom_label"],
                    "code": codes[d["id"]],
                    "items": d_items,
                }
            )
        result.append(
            {
                "id": cab["id"],
                "letter": cab["letter"],
                "name": cab["name"],
                "cols": cab["cols"],
                "rows": cab["rows"],
                "sort_order": cab["sort_order"],
                "drawer_count": len(drawer_dicts),
                "item_count": total_items,
                "drawers": drawer_dicts,
            }
        )
    return result


def normalize_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def fuzzy_token_score(q_tok: str, text_norm: str, text_tokens: list[str]) -> float:
    """Return 0.0..1.0 fuzzy match score for a single query token against target text."""
    if not q_tok:
        return 0.0

    # Exact token match
    if q_tok in text_tokens:
        return 1.0

    # Prefix match on any token
    for t in text_tokens:
        if t.startswith(q_tok):
            return 0.92 + 0.06 * (len(q_tok) / max(len(t), 1))

    # Substring match anywhere
    if q_tok in text_norm:
        return 0.85

    # Compact match (handles e.g. "a11" -> "a 1 1", "1420" -> "1 4 20")
    compact_text = text_norm.replace(" ", "")
    if q_tok in compact_text and len(q_tok) >= 2:
        return 0.82

    # Fuzzy similarity against individual tokens (handles typos like "scrw", "washr", "heatsrhink")
    best = 0.0
    q_len = len(q_tok)
    if q_len >= 2:
        for t in text_tokens:
            if abs(len(t) - q_len) > max(3, q_len // 2):
                continue
            ratio = difflib.SequenceMatcher(None, q_tok, t).ratio()
            # Also check prefix slice for partial typos like "drywl" vs "drywall"
            if len(t) > q_len:
                prefix_ratio = difflib.SequenceMatcher(None, q_tok, t[:q_len]).ratio()
                ratio = max(ratio, prefix_ratio * 0.95)
            if ratio > best:
                best = ratio

    threshold = 0.62 if q_len >= 4 else 0.72
    if best >= threshold:
        return best * 0.80
    return 0.0


def score_item_match(query: str, name: str, tags: str, drawer_code: str, cab_name: str, position: str) -> float:
    q_norm = normalize_text(query)
    if not q_norm:
        return 0.0
    q_tokens = q_norm.split()

    name_norm = normalize_text(name)
    tags_norm = normalize_text(tags)
    code_norm = normalize_text(drawer_code)
    cab_norm = normalize_text(cab_name)
    pos_norm = normalize_text(position)

    combined_norm = " ".join(filter(None, [name_norm, tags_norm, code_norm, cab_norm, pos_norm]))
    combined_tokens = combined_norm.split()

    name_tokens = name_norm.split()
    tags_tokens = tags_norm.split()
    code_tokens = code_norm.split()

    total = 0.0
    for qt in q_tokens:
        s_name = fuzzy_token_score(qt, name_norm, name_tokens) * 1.00
        s_tags = fuzzy_token_score(qt, tags_norm, tags_tokens) * 0.92
        s_code = fuzzy_token_score(qt, code_norm, code_tokens) * 0.95
        s_pos = fuzzy_token_score(qt, pos_norm, pos_norm.split()) * 0.50
        s_cab = fuzzy_token_score(qt, cab_norm, cab_norm.split()) * 0.45
        best_tok = max(s_name, s_tags, s_code, s_pos, s_cab)
        if best_tok == 0.0:
            # Allow slight whole-string fallback for short single-word typos
            if len(q_tokens) == 1:
                s_any = fuzzy_token_score(qt, combined_norm, combined_tokens)
                if s_any == 0.0:
                    return 0.0
                best_tok = s_any * 0.7
            else:
                return 0.0
        total += best_tok

    score = total / len(q_tokens)

    # Bonus for exact full phrase match in name or drawer code
    if q_norm in name_norm:
        score += 0.20
    if q_norm.replace(" ", "") == code_norm.replace(" ", ""):
        score += 0.35

    return round(score, 4)


def _create_drawers_from_preset(conn: sqlite3.Connection, cab_id: int, cols: int, rows: int, preset: str) -> None:
    """Populate a cabinet with drawers based on preset layout."""
    if preset == "mixed_3med_1large" and rows >= 2:
        # Top (rows - 2) rows: 1x1 small drawers
        small_rows = max(0, rows - 2)
        for r in range(1, small_rows + 1):
            for c in range(1, cols + 1):
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                    (cab_id, r, c),
                )
        # Second-to-last row: 3 medium drawers (or as evenly split as possible)
        med_row = rows - 1
        base = cols // 3
        rem = cols % 3
        if cols >= 3:
            col_cursor = 1
            for i in range(3):
                span = base + (1 if i < rem else 0)
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, ?)",
                    (cab_id, med_row, col_cursor, span),
                )
                col_cursor += span
        else:
            for c in range(1, cols + 1):
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                    (cab_id, med_row, c),
                )
        # Bottom row: 1 large full-width drawer
        conn.execute(
            "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, 1, 1, ?)",
            (cab_id, rows, cols),
        )
    elif preset == "med_and_large" and rows >= 2:
        # All rows except last: 3 medium drawers (if cols divisible or >= 3)
        for r in range(1, rows):
            if cols >= 3:
                base = cols // 3
                rem = cols % 3
                col_cursor = 1
                for i in range(3):
                    span = base + (1 if i < rem else 0)
                    conn.execute(
                        "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, ?)",
                        (cab_id, r, col_cursor, span),
                    )
                    col_cursor += span
            else:
                for c in range(1, cols + 1):
                    conn.execute(
                        "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                        (cab_id, r, c),
                    )
        # Bottom row: 1 large full-width drawer
        conn.execute(
            "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, 1, 1, ?)",
            (cab_id, rows, cols),
        )
    else:
        for r in range(1, rows + 1):
            for c in range(1, cols + 1):
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                    (cab_id, r, c),
                )


def _find_occupied_cells(drawers: list[sqlite3.Row], exclude_ids: set[int] | None = None) -> dict[tuple[int, int], int]:
    occ: dict[tuple[int, int], int] = {}
    excl = exclude_ids or set()
    for d in drawers:
        if d["id"] in excl:
            continue
        for rr in range(d["row_num"], d["row_num"] + d["row_span"]):
            for cc in range(d["col_num"], d["col_num"] + d["col_span"]):
                occ[(rr, cc)] = d["id"]
    return occ


# ---------------- Routes ----------------

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def health():
    return jsonify({"status": "ok", "githubSyncConfigured": bool(GITHUB_TOKEN)})


@app.route("/api/catalog", methods=["GET"])
def get_catalog():
    with get_db() as conn:
        cabinets = fetch_full_catalog(conn)
        # Collect unique tags with counts
        tag_counts: dict[str, int] = {}
        total_items = 0
        total_drawers = 0
        for cab in cabinets:
            total_drawers += cab["drawer_count"]
            total_items += cab["item_count"]
            for d in cab["drawers"]:
                for it in d["items"]:
                    for t in it["tags_list"]:
                        key = t.strip()
                        tag_counts[key] = tag_counts.get(key, 0) + 1

        tags_sorted = [
            {"tag": k, "count": v}
            for k, v in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
        ]
        return jsonify(
            {
                "cabinets": cabinets,
                "tags": tags_sorted,
                "stats": {
                    "cabinet_count": len(cabinets),
                    "drawer_count": total_drawers,
                    "item_count": total_items,
                },
            }
        )


@app.route("/api/search", methods=["GET"])
def search_items():
    q = (request.args.get("q") or "").strip()
    tag_filter = (request.args.get("tag") or "").strip().lower()
    if not q and not tag_filter:
        return jsonify({"results": []})

    with get_db() as conn:
        cabinets = fetch_full_catalog(conn)
        results: list[dict[str, Any]] = []
        for cab in cabinets:
            for d in cab["drawers"]:
                for it in d["items"]:
                    if tag_filter:
                        if not any(t.lower() == tag_filter for t in it["tags_list"]):
                            continue
                    if q:
                        score = score_item_match(
                            q, it["name"], it["tags"], d["code"], cab["name"], it["position"]
                        )
                        if score <= 0:
                            continue
                    else:
                        score = 1.0
                    results.append(
                        {
                            "score": score,
                            "item": it,
                            "drawer": {
                                "id": d["id"],
                                "code": d["code"],
                                "row_num": d["row_num"],
                                "col_num": d["col_num"],
                                "row_span": d["row_span"],
                                "col_span": d["col_span"],
                            },
                            "cabinet": {
                                "id": cab["id"],
                                "letter": cab["letter"],
                                "name": cab["name"],
                            },
                        }
                    )

        results.sort(key=lambda r: (-r["score"], r["cabinet"]["letter"], r["drawer"]["row_num"], r["drawer"]["col_num"], r["item"]["name"].lower()))
        return jsonify({"results": results[:100]})


# --- Cabinet CRUD & Layout ---

@app.route("/api/cabinets", methods=["POST"])
def create_cabinet():
    data = request.get_json(force=True) or {}
    letter = (data.get("letter") or "").strip().upper()
    name = (data.get("name") or "").strip()
    preset = (data.get("preset") or "grid").strip()
    try:
        cols = max(1, min(20, int(data.get("cols", 6))))
        rows = max(1, min(20, int(data.get("rows", 5))))
    except (TypeError, ValueError):
        return jsonify({"error": "Rows and columns must be valid numbers."}), 400

    if not letter or len(letter) > 6 or not re.match(r"^[A-Z0-9]+$", letter):
        return jsonify({"error": "Cabinet letter must be 1–6 letters/digits (e.g. A, B, C)."}), 400

    with get_db() as conn:
        exists = conn.execute("SELECT id FROM cabinets WHERE letter = ?", (letter,)).fetchone()
        if exists:
            return jsonify({"error": f"Cabinet '{letter}' already exists."}), 409

        max_sort = conn.execute("SELECT COALESCE(MAX(sort_order), -1) FROM cabinets").fetchone()[0]
        cur = conn.execute(
            "INSERT INTO cabinets (letter, name, cols, rows, sort_order) VALUES (?, ?, ?, ?, ?)",
            (letter, name, cols, rows, max_sort + 1),
        )
        cab_id = cur.lastrowid
        _create_drawers_from_preset(conn, cab_id, cols, rows, preset)
        return jsonify({"id": cab_id, "letter": letter}), 201


@app.route("/api/cabinets/<int:cab_id>", methods=["PUT"])
def update_cabinet(cab_id: int):
    data = request.get_json(force=True) or {}
    with get_db() as conn:
        cab = conn.execute("SELECT * FROM cabinets WHERE id = ?", (cab_id,)).fetchone()
        if not cab:
            return jsonify({"error": "Cabinet not found."}), 404

        letter = (data.get("letter", cab["letter"]) or "").strip().upper()
        name = (data.get("name", cab["name"]) or "").strip()

        if not letter or len(letter) > 6 or not re.match(r"^[A-Z0-9]+$", letter):
            return jsonify({"error": "Cabinet letter must be 1–6 letters/digits."}), 400

        dup = conn.execute(
            "SELECT id FROM cabinets WHERE letter = ? AND id != ?", (letter, cab_id)
        ).fetchone()
        if dup:
            return jsonify({"error": f"Cabinet '{letter}' already exists."}), 409

        conn.execute(
            "UPDATE cabinets SET letter = ?, name = ? WHERE id = ?",
            (letter, name, cab_id),
        )
        return jsonify({"ok": True})


@app.route("/api/cabinets/<int:cab_id>", methods=["DELETE"])
def delete_cabinet(cab_id: int):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM cabinets WHERE id = ?", (cab_id,))
        if cur.rowcount == 0:
            return jsonify({"error": "Cabinet not found."}), 404
        return jsonify({"ok": True})


@app.route("/api/cabinets/<int:cab_id>/add-row", methods=["POST"])
def add_cabinet_row(cab_id: int):
    data = request.get_json(silent=True) or {}
    style = data.get("style", "small")  # small | medium3 | large1
    with get_db() as conn:
        cab = conn.execute("SELECT * FROM cabinets WHERE id = ?", (cab_id,)).fetchone()
        if not cab:
            return jsonify({"error": "Cabinet not found."}), 404
        if cab["rows"] >= 20:
            return jsonify({"error": "Maximum of 20 rows reached."}), 400
        new_row = cab["rows"] + 1
        cols = cab["cols"]
        conn.execute("UPDATE cabinets SET rows = ? WHERE id = ?", (new_row, cab_id))
        if style == "large1":
            conn.execute(
                "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, 1, 1, ?)",
                (cab_id, new_row, cols),
            )
        elif style == "medium3" and cols >= 3:
            base = cols // 3
            rem = cols % 3
            cursor = 1
            for i in range(3):
                span = base + (1 if i < rem else 0)
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, ?)",
                    (cab_id, new_row, cursor, span),
                )
                cursor += span
        else:
            for c in range(1, cols + 1):
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                    (cab_id, new_row, c),
                )
        return jsonify({"ok": True, "rows": new_row})


@app.route("/api/cabinets/<int:cab_id>/remove-row", methods=["POST"])
def remove_cabinet_row(cab_id: int):
    with get_db() as conn:
        cab = conn.execute("SELECT * FROM cabinets WHERE id = ?", (cab_id,)).fetchone()
        if not cab:
            return jsonify({"error": "Cabinet not found."}), 404
        if cab["rows"] <= 1:
            return jsonify({"error": "Cabinet must have at least 1 row."}), 400
        last_row = cab["rows"]
        # Prevent deleting if any drawer spanning into last_row has items
        spanning = conn.execute(
            """
            SELECT d.id FROM drawers d
            WHERE d.cabinet_id = ? AND d.row_num + d.row_span - 1 >= ?
            """,
            (cab_id, last_row),
        ).fetchall()
        for d in spanning:
            cnt = conn.execute("SELECT COUNT(*) FROM items WHERE drawer_id = ?", (d["id"],)).fetchone()[0]
            if cnt > 0:
                return jsonify({"error": "Move or delete items in the bottom row before removing it."}), 400
        # Shrink drawers that start above last_row and span into it; delete drawers starting on last_row
        conn.execute(
            "DELETE FROM drawers WHERE cabinet_id = ? AND row_num = ?", (cab_id, last_row)
        )
        conn.execute(
            "UPDATE drawers SET row_span = row_span - 1 WHERE cabinet_id = ? AND row_num + row_span - 1 >= ?",
            (cab_id, last_row),
        )
        conn.execute("UPDATE cabinets SET rows = ? WHERE id = ?", (last_row - 1, cab_id))
        return jsonify({"ok": True, "rows": last_row - 1})


# --- Drawer Layout Actions (Merge / Split / Custom Label) ---

@app.route("/api/drawers/<int:drawer_id>", methods=["PUT"])
def update_drawer(drawer_id: int):
    data = request.get_json(force=True) or {}
    with get_db() as conn:
        d = conn.execute("SELECT * FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Drawer not found."}), 404
        custom_label = (data.get("custom_label", d["custom_label"]) or "").strip()
        conn.execute("UPDATE drawers SET custom_label = ? WHERE id = ?", (custom_label, drawer_id))
        return jsonify({"ok": True})


@app.route("/api/drawers/<int:drawer_id>/merge-right", methods=["POST"])
def merge_drawer_right(drawer_id: int):
    with get_db() as conn:
        d = conn.execute("SELECT * FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Drawer not found."}), 404
        cab = conn.execute("SELECT * FROM cabinets WHERE id = ?", (d["cabinet_id"],)).fetchone()
        target_col = d["col_num"] + d["col_span"]
        if target_col > cab["cols"]:
            return jsonify({"error": "Already at the right edge of the cabinet."}), 400

        neighbor = conn.execute(
            "SELECT * FROM drawers WHERE cabinet_id = ? AND row_num = ? AND col_num = ?",
            (d["cabinet_id"], d["row_num"], target_col),
        ).fetchone()
        if not neighbor:
            return jsonify({"error": "No aligned drawer immediately to the right."}), 400
        if neighbor["row_span"] != d["row_span"]:
            return jsonify({"error": "Can only merge drawers with the same height (row span)."}), 400

        # Move any items from neighbor into this drawer
        conn.execute("UPDATE items SET drawer_id = ? WHERE drawer_id = ?", (d["id"], neighbor["id"]))
        new_span = d["col_span"] + neighbor["col_span"]
        conn.execute("DELETE FROM drawers WHERE id = ?", (neighbor["id"],))
        conn.execute("UPDATE drawers SET col_span = ? WHERE id = ?", (new_span, d["id"]))
        return jsonify({"ok": True})


@app.route("/api/drawers/<int:drawer_id>/merge-down", methods=["POST"])
def merge_drawer_down(drawer_id: int):
    with get_db() as conn:
        d = conn.execute("SELECT * FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Drawer not found."}), 404
        cab = conn.execute("SELECT * FROM cabinets WHERE id = ?", (d["cabinet_id"],)).fetchone()
        target_row = d["row_num"] + d["row_span"]
        if target_row > cab["rows"]:
            return jsonify({"error": "Already at the bottom edge of the cabinet."}), 400

        neighbor = conn.execute(
            "SELECT * FROM drawers WHERE cabinet_id = ? AND row_num = ? AND col_num = ?",
            (d["cabinet_id"], target_row, d["col_num"]),
        ).fetchone()
        if not neighbor:
            return jsonify({"error": "No aligned drawer directly below."}), 400
        if neighbor["col_span"] != d["col_span"]:
            return jsonify({"error": "Can only merge drawers with the same width (column span)."}), 400

        conn.execute("UPDATE items SET drawer_id = ? WHERE drawer_id = ?", (d["id"], neighbor["id"]))
        new_span = d["row_span"] + neighbor["row_span"]
        conn.execute("DELETE FROM drawers WHERE id = ?", (neighbor["id"],))
        conn.execute("UPDATE drawers SET row_span = ? WHERE id = ?", (new_span, d["id"]))
        return jsonify({"ok": True})


@app.route("/api/drawers/<int:drawer_id>/split", methods=["POST"])
def split_drawer(drawer_id: int):
    with get_db() as conn:
        d = conn.execute("SELECT * FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Drawer not found."}), 404
        if d["row_span"] == 1 and d["col_span"] == 1:
            return jsonify({"error": "Drawer is already a single 1×1 cell."}), 400

        orig_r, orig_c = d["row_num"], d["col_num"]
        orig_rs, orig_cs = d["row_span"], d["col_span"]
        # Shrink original drawer to 1x1 (keeps all its items)
        conn.execute(
            "UPDATE drawers SET row_span = 1, col_span = 1 WHERE id = ?",
            (drawer_id,),
        )
        # Fill remaining cells with new 1x1 drawers
        for r in range(orig_r, orig_r + orig_rs):
            for c in range(orig_c, orig_c + orig_cs):
                if r == orig_r and c == orig_c:
                    continue
                conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span) VALUES (?, ?, ?, 1, 1)",
                    (d["cabinet_id"], r, c),
                )
        return jsonify({"ok": True})


# --- Item CRUD ---

@app.route("/api/items", methods=["POST"])
def create_item():
    data = request.get_json(force=True) or {}
    name = (data.get("name") or "").strip()
    position = (data.get("position") or "Full").strip() or "Full"
    tags = (data.get("tags") or "").strip()
    drawer_id = data.get("drawer_id")

    if not name:
        return jsonify({"error": "Item name is required."}), 400
    if not drawer_id:
        return jsonify({"error": "drawer_id is required."}), 400

    with get_db() as conn:
        d = conn.execute("SELECT id FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Drawer not found."}), 404
        cur = conn.execute(
            "INSERT INTO items (drawer_id, name, position, tags) VALUES (?, ?, ?, ?)",
            (drawer_id, name, position, tags),
        )
        return jsonify({"id": cur.lastrowid}), 201


@app.route("/api/items/<int:item_id>", methods=["PUT"])
def update_item(item_id: int):
    data = request.get_json(force=True) or {}
    with get_db() as conn:
        it = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not it:
            return jsonify({"error": "Item not found."}), 404

        name = (data.get("name", it["name"]) or "").strip()
        position = (data.get("position", it["position"]) or "Full").strip() or "Full"
        tags = (data.get("tags", it["tags"]) or "").strip()
        drawer_id = data.get("drawer_id", it["drawer_id"])

        if not name:
            return jsonify({"error": "Item name is required."}), 400
        d = conn.execute("SELECT id FROM drawers WHERE id = ?", (drawer_id,)).fetchone()
        if not d:
            return jsonify({"error": "Target drawer not found."}), 404

        conn.execute(
            """
            UPDATE items
            SET drawer_id = ?, name = ?, position = ?, tags = ?, updated_at = datetime('now')
            WHERE id = ?
            """,
            (drawer_id, name, position, tags, item_id),
        )
        return jsonify({"ok": True})


@app.route("/api/items/<int:item_id>", methods=["DELETE"])
def delete_item(item_id: int):
    with get_db() as conn:
        cur = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        if cur.rowcount == 0:
            return jsonify({"error": "Item not found."}), 404
        return jsonify({"ok": True})


# --- Export & Restore ---

@app.route("/api/github-sync", methods=["POST"])
def github_sync():
    if not GITHUB_TOKEN:
        return (
            jsonify(
                {
                    "ok": False,
                    "configured": False,
                    "error": (
                        "GITHUB_TOKEN is not set yet. Add a fine-grained PAT "
                        "(Contents: Read & write for bfish2/hardware-drawers) "
                        "in Arcane Environment and redeploy."
                    ),
                }
            ),
            400,
        )

    with get_db() as conn:
        cabinets = fetch_full_catalog(conn)

    synced_at = datetime.now(timezone.utc).isoformat()
    payload = {
        "app": "hardware-drawer-tracker",
        "version": 1,
        "exported_at": synced_at,
        "cabinets": cabinets,
    }
    json_text = json.dumps(payload, indent=2)
    stamp = synced_at.replace("T", " ")[:16] + " UTC"
    api_url = f"https://api.github.com/repos/{GITHUB_REPO}/contents/{urllib.parse.quote(GITHUB_BACKUP_PATH)}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "hardware-drawers",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    try:
        sha = None
        get_req = urllib.request.Request(
            f"{api_url}?ref={urllib.parse.quote(GITHUB_BRANCH)}",
            headers=headers,
            method="GET",
        )
        try:
            with urllib.request.urlopen(get_req, timeout=15) as resp:
                meta = json.loads(resp.read().decode("utf-8"))
                sha = meta.get("sha")
        except urllib.error.HTTPError as err:
            if err.code != 404:
                return (
                    jsonify({"ok": False, "error": f"GitHub GET {GITHUB_BACKUP_PATH} returned HTTP {err.code}"}),
                    502,
                )

        body: dict[str, Any] = {
            "message": f"Sync live {GITHUB_BACKUP_PATH} ({stamp})",
            "content": base64.b64encode(json_text.encode("utf-8")).decode("ascii"),
            "branch": GITHUB_BRANCH,
        }
        if sha:
            body["sha"] = sha

        put_req = urllib.request.Request(
            api_url,
            data=json.dumps(body).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="PUT",
        )
        with urllib.request.urlopen(put_req, timeout=15) as resp:
            resp.read()

        return jsonify({"ok": True, "syncedAt": synced_at, "repo": GITHUB_REPO, "path": GITHUB_BACKUP_PATH})
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="ignore")[:160]
        return jsonify({"ok": False, "error": f"GitHub PUT {GITHUB_BACKUP_PATH} returned HTTP {err.code}: {detail}"}), 502
    except Exception as err:
        return jsonify({"ok": False, "error": str(err)}), 502


@app.route("/api/export/json", methods=["GET"])
def export_json():
    with get_db() as conn:
        cabinets = fetch_full_catalog(conn)
    payload = {
        "app": "hardware-drawer-tracker",
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "cabinets": cabinets,
    }
    stamp = datetime.now().strftime("%Y%m%d")
    return Response(
        json.dumps(payload, indent=2),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="hardware-drawers-backup-{stamp}.json"'},
    )


@app.route("/api/export/csv", methods=["GET"])
def export_csv():
    with get_db() as conn:
        cabinets = fetch_full_catalog(conn)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["Cabinet", "Cabinet Name", "Drawer", "Row", "Col", "Col Span", "Row Span", "Position", "Item Name", "Tags"])
    for cab in cabinets:
        for d in cab["drawers"]:
            if not d["items"]:
                writer.writerow([cab["letter"], cab["name"], d["code"], d["row_num"], d["col_num"], d["col_span"], d["row_span"], "", "", ""])
            else:
                for it in d["items"]:
                    writer.writerow([
                        cab["letter"], cab["name"], d["code"], d["row_num"], d["col_num"],
                        d["col_span"], d["row_span"], it["position"], it["name"], it["tags"],
                    ])
    stamp = datetime.now().strftime("%Y%m%d")
    return Response(
        buf.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="hardware-drawers-{stamp}.csv"'},
    )


@app.route("/api/import/json", methods=["POST"])
def import_json():
    data = request.get_json(force=True) or {}
    cabinets = data.get("cabinets")
    if not isinstance(cabinets, list):
        return jsonify({"error": "Invalid backup file: missing 'cabinets' list."}), 400

    with get_db() as conn:
        conn.execute("DELETE FROM items")
        conn.execute("DELETE FROM drawers")
        conn.execute("DELETE FROM cabinets")
        for idx, cab in enumerate(cabinets):
            letter = (cab.get("letter") or "").strip().upper()
            if not letter:
                continue
            cur = conn.execute(
                "INSERT INTO cabinets (letter, name, cols, rows, sort_order) VALUES (?, ?, ?, ?, ?)",
                (
                    letter,
                    (cab.get("name") or "").strip(),
                    int(cab.get("cols", 6)),
                    int(cab.get("rows", 5)),
                    int(cab.get("sort_order", idx)),
                ),
            )
            cab_id = cur.lastrowid
            for d in cab.get("drawers", []):
                dcur = conn.execute(
                    "INSERT INTO drawers (cabinet_id, row_num, col_num, row_span, col_span, custom_label) VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        cab_id,
                        int(d.get("row_num", 1)),
                        int(d.get("col_num", 1)),
                        int(d.get("row_span", 1)),
                        int(d.get("col_span", 1)),
                        (d.get("custom_label") or "").strip(),
                    ),
                )
                d_id = dcur.lastrowid
                for it in d.get("items", []):
                    name = (it.get("name") or "").strip()
                    if not name:
                        continue
                    conn.execute(
                        "INSERT INTO items (drawer_id, name, position, tags) VALUES (?, ?, ?, ?)",
                        (
                            d_id,
                            name,
                            (it.get("position") or "Full").strip() or "Full",
                            (it.get("tags") or "").strip(),
                        ),
                    )
        return jsonify({"ok": True, "cabinet_count": len(cabinets)})


# Initialize DB on module load (works for both `python app.py` and `gunicorn app:app`)
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("FLASK_DEBUG") == "1")
