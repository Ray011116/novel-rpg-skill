"""NovelRPG local command. JSON object from stdin or --input file; UTF-8."""

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
import uuid
import zipfile
from contextlib import closing
from pathlib import Path

from engine import (
    FORMAT,
    RULES,
    SCHEMA,
    allowed,
    branch_info,
    bind_memories,
    change,
    checked_page,
    connect,
    digest,
    dump,
    identifier,
    make_page,
    menu_fact,
    require,
    snapshot,
    trail,
    validate_facts,
)

PACK = Path(__file__).resolve().parents[1]
MUTATIONS = ("act", "note", "finish", "record", "publish", "polish", "adopt", "correct")


def optional_resource(relative):
    """Look in the installation or the checkout's optional example pack."""
    local = PACK / relative
    return local if local.is_file() else PACK.parent / "examples" / relative


def build_opening(root, data):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "story.sqlite"
    # An existing work is never reset.
    with path.open("xb"):
        pass
    db = sqlite3.connect(path)
    try:
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        db.execute(f"PRAGMA user_version={FORMAT}")
        seed = data.get("starter", "custom")
        template = {}
        if seed != "custom":
            require(isinstance(seed, str) and re.fullmatch(r"[a-z0-9_-]+", seed), "Invalid starter ID")
            path = optional_resource(Path("assets") / (seed + ".json"))
            require(path.is_file(), "Starter not installed: install the selected pack or use custom")
            template = json.loads(path.read_text(encoding="utf-8"))
        node = uuid.uuid4().hex
        facts = template.get("facts", []) + data.get("facts", [])
        if "choices" in data:
            facts.append(menu_fact(data["choices"]))
        facts = validate_facts(facts)
        event = {"kind": "opening", "facts": facts}
        (root / "正文").mkdir(exist_ok=True)
        opening = data.get("opening", template.get("opening"))
        bind_memories(facts, opening.get("text") if opening else None)
        if opening:
            page = {key: opening[key] for key in ("volume", "chapter", "text")}
            if data.get("session") is True:
                page["source_type"] = "session"
            event["page"] = make_page(root, db, node, page)
        setting = data.get("setting", template.get("setting", "# 创作约定\n"))
        require(isinstance(setting, str), "setting must be text")
        if not (root / "设定.md").exists():
            with (root / "设定.md").open("x", encoding="utf-8") as out:
                out.write(setting)
        db.execute("INSERT INTO nodes VALUES(?,?,?)", (node, None, dump(event)))
        db.execute("INSERT INTO branches(name,head) VALUES('main',?)", (node,))
        db.execute(
            "INSERT INTO meta VALUES('title',?)",
            (data.get("title", template.get("title", "新作")),),
        )
        db.execute("INSERT INTO meta VALUES('rules',?)", (RULES,))
        db.commit()
        return {
            "branch": "main",
            "head": node,
            "title": data.get("title", template.get("title", "新作")),
        }
    except BaseException:
        db.rollback()
        db.close()
        path.unlink(missing_ok=True)
        raise
    finally:
        db.close()


def publish_new(source, target):
    if os.name == "nt":
        source.rename(target)
    else:
        os.link(source, target)


def init(root, data):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "story.sqlite"
    require(not path.exists(), "Work already exists; use resume")
    # SQLite releases this creation lock even when a host process dies.
    with closing(sqlite3.connect(root / ".novelrpg-init.lock")) as lock:
        lock.execute("BEGIN IMMEDIATE")
        require(not path.exists(), "Work already exists; use resume")
        with tempfile.TemporaryDirectory(dir=root, prefix=".novelrpg-build-") as tmp:
            stage = Path(tmp)
            result = build_opening(stage, data)
            for folder in ("正文", "实录"):
                if (stage / folder).is_dir():
                    (root / folder).mkdir(exist_ok=True)
                    for page in (stage / folder).iterdir():
                        publish_new(page, root / folder / page.name)
            if not (root / "设定.md").exists():
                publish_new(stage / "设定.md", root / "设定.md")
            publish_new(stage / "story.sqlite", path)
        return result


def packet(root, db, head, data):
    viewer = data.get("viewer", "player")
    facts, pages, actions, pending = snapshot(db, head)
    query = data.get("query", "").casefold()

    def matches(fact):
        return (
            allowed(fact, viewer)
            and not personal_note(fact)
            and fact["value"] is not None
            and (not query or query in dump(fact).casefold())
        )

    selected = [f for f in facts.values() if matches(f)]
    limit = max(1, min(100, int(data.get("limit", 24))))
    pinned = [f for f in selected if f.get("pinned")]
    # Leave room for recent information too, even in long works.
    recent = list(reversed(selected))
    chosen = {f["key"]: f for f in (recent if query else pinned[: limit // 2] + recent)}
    output = dict(facts=list(chosen.values())[:limit], matches=len(selected))
    if viewer not in ("player", "gm"):
        return output
    output.update(head=head)
    if pending and viewer == "gm":
        output["pending"] = {"action": pending, **actions[pending]}
    menu = facts.get("ui.choice", {}).get("value")
    if menu and not query and not pending:
        output["choices"] = menu
    last = next((p for p in reversed(pages.values()) if p.get("source_type") != "edition"), None)
    if last and not query:
        output["last"] = {**last, "excerpt": checked_page(root, db, last)[-1200:]}
    return output


def personal_note(fact):
    namespaces = {"favorite", "bookmark", "memo", "guess", "speculation", "private_note"}
    return (any(part in namespaces for part in re.split(r"[.:]", fact["key"]))
            or fact.get("kind") in tuple(namespaces))


def version_body(db, page):
    return db.execute("SELECT body FROM manuscript WHERE hash=?", (page["hash"],)).fetchone()[0]


def promise_origin(db, revision, key, viewer):
    # Follow this same key only up to its settlement. A retraction, a change
    # of audience or a fresh unquoted promise ends the previous quotation.
    origin = None
    for node, event in trail(db, revision):
        if node == revision:
            break
        for fact in event.get("facts", []):
            if fact["key"] != key:
                continue
            meta = fact.get("recall", {})
            origin = None
            if (allowed(fact, viewer) and not personal_note(fact) and fact["value"] is not None
                    and meta.get("promise") == "open" and meta.get("quote") and event.get("page")):
                origin = (node, event["page"], meta["quote"], fact["audience"])
    return origin


def recall(db, head, viewer, query="", people=(), places=(), limit=8, facts=None):
    """Rank branch-local, audience-approved facts before fetching any source text."""
    if facts is None:
        facts = snapshot(db, head)[0]
    require(isinstance(query, str) and all(isinstance(group, (list, tuple)) and
            all(isinstance(s, str) for s in group) for group in (people, places)), "Invalid recall query")
    query = query.casefold()
    subjects = {s.casefold() for s in (*people, *places) if s}
    ranked = []
    for order, f in enumerate(facts.values()):
        if not allowed(f, viewer) or personal_note(f) or not isinstance(f["value"], str):
            continue
        if f["key"].startswith(("desk.", "ui.", "plan.", "sheet.", "character:", "backstage.roll.")):
            continue
        meta = f.get("recall", {})
        labels = {s.casefold() for s in (*meta.get("people", []), *meta.get("places", []),
                  *f.get("tags", []), *f["audience"]) if s not in ("*", "gm", "player") and s}
        summary = f["value"].casefold()
        matches = sum(s in labels or s in summary for s in subjects)
        mentions = sum(s in query for s in labels)
        if not (matches or mentions or (query and query in summary)
                or (not subjects and not query and meta.get("promise") == "open")):
            continue
        ranked.append(((matches + mentions, meta.get("promise") == "open", bool(meta), order), f))
    items = []
    for _, fact in sorted(ranked, key=lambda row: row[0], reverse=True)[:max(1, min(int(limit), 16))]:
        rev = fact["source"]  # From this branch's snapshot, never a client-supplied revision.
        event = json.loads(db.execute("SELECT data FROM nodes WHERE id=?", (rev,)).fetchone()[0])
        page = event.get("page")
        item = {"key": fact["key"], "revision": rev, "summary": fact["value"][:1000]}
        quote = fact.get("recall", {}).get("quote")
        heard_by = fact["audience"]
        if fact.get("recall", {}).get("promise"):
            item["promise"] = fact["recall"]["promise"]
        if item.get("promise") == "fulfilled" and not quote:
            origin = promise_origin(db, rev, fact["key"], viewer)
            if origin:
                item["revision"], page, quote, heard_by = origin
                item["statusRevision"] = rev
        if page and page.get("source_type") != "edition":
            item.update(slot=page["slot"], volume=page["volume"], chapter=page["chapter"])
            if quote and quote in version_body(db, page):
                item["quote"] = quote
                if viewer == "gm":
                    item["heardBy"] = heard_by
        items.append(item)
    return items


def character_sheet(db, head, character):
    """Read the selected character's sheet as known to the player at this head."""
    facts = snapshot(db, head)[0]
    public = {key: fact for key, fact in facts.items()
              if allowed(fact, "player") and not personal_note(fact) and fact["value"] is not None}
    index = public.get("sheet." + character)
    rows = []
    if index is not None:
        rows = index["value"]
        require(isinstance(rows, list), "Card index must list its fields")
    elif "character:" + character in public:
        rows = [{"group": "人物", "label": "人物小传", "key": "character:" + character}]

    fields = []
    for row in rows:
        require(isinstance(row, dict), "Invalid card field")
        key = identifier(row.get("key"), "card field key")
        if key in public:
            fields.append({
                "group": identifier(row.get("group"), "card field group"),
                "label": identifier(row.get("label"), "card field label"),
                "key": key, "value": public[key]["value"], "source": public[key]["source"],
            })
    return {"character": character, "head": head, "configured": index is not None, "fields": fields}


def reading_pages(pages):
    """An edited volume supersedes its legacy passages in the reading copy."""
    editions = {p["volume"] for p in pages.values() if p.get("source_type") == "edition"}
    if not editions:
        return [p for p in pages.values() if p.get("source_type") != "session"]
    by_volume = {}
    for page in pages.values():
        volume = page["volume"]
        group = by_volume.setdefault(volume, [])
        if page.get("source_type") == "edition" or (volume not in editions and page.get("source_type") != "session"):
            group.append(page)
    return [page for group in by_volume.values() for page in group]


def material(root, db, head, req):
    volume = identifier(req["volume"], "volume")
    _, pages, actions, _ = snapshot(db, head)
    scenes = [p for p in pages.values() if p["volume"] == volume and p.get("source_type") != "edition"]
    offset = max(0, int(req.get("offset", 0)))
    limit = max(1, min(50, int(req.get("limit", 8))))
    entries = []
    for page in scenes[offset:offset + limit]:
        entry = {"slot": page["slot"], "revision": page["source"], "chapter": page["chapter"], "scene": checked_page(root, db, page)}
        action = actions.get(page.get("action"), {})
        if action and not action.get("private") and not action.get("roll", {}).get("hidden"):
            entry["intent"] = action["intent"]
            entry["changes"] = [
                {"key": fact["key"], "value": fact["value"]}
                for fact in action["facts"]
                if fact["key"] != "ui.choice" and allowed(fact, "player")
            ]
            if "result" in action:
                entry["outcome"] = action["result"]["outcome"]
        entries.append(entry)
    return {"head": head, "volume": volume, "total": len(scenes), "scenes": entries}


MIN_VOLUME_CHARS = 80_000


def body_lines(text):
    return (line for line in text.splitlines() if not re.match(r"^ {0,3}#{1,6}(?:\s|$)", line))


def body_characters(text):
    return sum(len("".join(line.split())) for line in body_lines(text))


def require_complete_volume(volume, count):
    require(count >= MIN_VOLUME_CHARS,
            f"{volume}定稿正文 {count:,} 字，距成卷还差 {MIN_VOLUME_CHARS - count:,} 字。可导出试读稿。")


def manuscript_length(root, db, head, req):
    han = nonspace = passages = 0
    for page in reading_pages(snapshot(db, head)[1]):
        if any(key in req and page[key] != req[key] for key in ("volume", "chapter")):
            continue
        passages += 1
        for line in body_lines(checked_page(root, db, page)):
            for char in line:
                nonspace += not char.isspace()
                han += char == "〇" or unicodedata.name(char, "").startswith(
                    ("CJK UNIFIED IDEOGRAPH-", "CJK COMPATIBILITY IDEOGRAPH-")
                )
    return {"han": han, "nonspace": nonspace, "passages": passages}


def export(root, db, head, req):
    require(not (req.get("review") and "volume" in req), "Volume filter applies to reading copies")
    facts, pages, actions, _ = snapshot(db, head)
    lines = [
        "# " + db.execute("SELECT value FROM meta WHERE name='title'").fetchone()[0]
    ]
    previous = (None, None)
    reading = reading_pages(pages)
    if "volume" in req:
        reading = [page for page in reading if page["volume"] == req["volume"]]
        require(reading, "No manuscript for this volume; compile its material first")
    if not reading and pages and not req.get("review"):
        raise ValueError("Only session records exist; compile a volume first")
    preview = req.get("preview") is True
    complete = not preview and not req.get("review")
    if preview:
        lines[0] += " · 试读稿"
    if complete:
        require(reading, "还没有可成卷的正文")
    counts = {}
    for page in reading:
        if page["volume"] != previous[0]:
            lines.append("## " + page["volume"])
        if (page["volume"], page["chapter"]) != previous:
            lines.append("### " + page["chapter"])
        text = checked_page(root, db, page)
        lines.append(text)
        if complete:
            volume = page["volume"]
            counts[volume] = counts.get(volume, 0) + body_characters(text)
        previous = (page["volume"], page["chapter"])
    for volume, count in counts.items():
        require_complete_volume(volume, count)
    if req.get("review"):
        lines.append("## 游玩复盘")
        for node, action in actions.items():
            reveal = facts.get("reveal:" + node, {})
            if (action.get("private") or action.get("roll", {}).get("hidden")) and not (
                req.get("spoilers") or reveal.get("value") is True
            ):
                continue
            lines.append(action["intent"])
            if "result" in action:
                r = action["result"]
                lines.append(
                    f"{action['roll']['stakes']} · d20 {r['raw']} · 熟练 {action['roll'].get('rank', 0):+d}"
                    f" · 情境 {action['roll'].get('modifier', 0):+d} · 合计 {r['total']} / {r['target']} · {r['outcome']}"
                )
                if "opponent_raw" in r:
                    lines.append(f"对手原骰 {r['opponent_raw']}")
                if "corrects" in action:
                    lines.append("更正依据：" + action["reason"])
    return {"text": "\n\n".join(lines) + "\n"}


def backup(root, db, target):
    target = Path(target).resolve()
    require(root not in target.parents, "Choose a destination outside the work")
    require(not target.exists(), "Destination exists")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        copy = Path(tmp) / "story.sqlite"
        with closing(sqlite3.connect(copy)) as replica:
            source = connect(root)
            try:
                source.backup(replica)
            finally:
                source.close()
        # BEGIN IMMEDIATE on the main connection keeps database and manuscript references aligned.
        packed = Path(tmp) / "book.zip"
        with zipfile.ZipFile(packed, "x", zipfile.ZIP_DEFLATED) as archive:
            archive.write(copy, "story.sqlite")
            for f in root.rglob("*"):
                relative = f.relative_to(root)
                if relative.parts[0].startswith(
                    (".novelrpg-init.lock", ".novelrpg-build-")
                ):
                    continue
                if relative.as_posix() in (
                    "story.sqlite",
                    "story.sqlite-wal",
                    "story.sqlite-shm",
                    "story.sqlite-journal",
                ):
                    continue
                if f.is_file() and not f.is_symlink():
                    archive.write(f, relative)
        # Publish a complete ZIP without replacing a concurrently created backup.
        publish_new(packed, target)
    return {"archive": str(target)}


def run(root, req):
    op = req["op"]
    if op == "init":
        return init(root, req)
    db = connect(root)
    try:
        writes = op in (*MUTATIONS, "fork", "mark", "archive", "backup", "switch")
        db.execute("BEGIN IMMEDIATE" if writes else "BEGIN")
        active = db.execute("SELECT value FROM meta WHERE name='active'").fetchone()
        branch = req.get("branch", active[0] if active else "main")
        info = branch_info(db, branch)
        head = info["head"]
        if op in MUTATIONS:
            result = change(root, db, branch, req)
        elif op == "sheet":
            result = character_sheet(db, head, identifier(req.get("character", "player"), "character"))
        elif op == "role":
            actor = identifier(req["viewer"], "role")
            require(actor not in ("gm", "*", "player"), "Choose a named NPC")
            packet_facts = packet(root, db, head, req)["facts"]
            result = {"observations": [f["value"] for f in packet_facts]}
        elif op in ("resume", "lookup"):
            result = packet(root, db, head, req)
            if req.get("viewer", "player") in ("player", "gm"):
                result["branch"] = branch
        elif op == "switch":
            require(not info["archived"], "Branch archived")
            db.execute("INSERT OR REPLACE INTO meta VALUES('active',?)", (branch,))
            result = {"branch": branch, "head": head}
        elif op == "read" and "revision" in req:
            revision = identifier(req["revision"], "revision")
            event = next((e for n, e in trail(db, head) if n == revision), {})
            page = event.get("page")
            require(page and page["slot"] == req["slot"], "Unknown page revision on this branch")
            body = version_body(db, page)
            result = {**page, "source": revision, "text": body}
        elif op == "recall":
            result = {"items": recall(db, head, req.get("viewer", "player"), req.get("query", ""),
                                      req.get("people", []), req.get("places", []), req.get("limit", 8))}
        elif op == "read":
            pages = snapshot(db, head)[1]
            page = pages[req["slot"]]
            result = {**page, "text": checked_page(root, db, page)}
        elif op == "compare":
            page = snapshot(db, head)[1][req["slot"]]
            manuscript = (root / page["file"]).read_text(encoding="utf-8-sig")
            accepted = db.execute(
                "SELECT body FROM manuscript WHERE hash=?", (page["hash"],)
            ).fetchone()[0]
            result = {
                "head": head,
                "accepted": accepted,
                "external": manuscript,
                "observed": digest(manuscript),
            }
        elif op == "material":
            result = material(root, db, head, req)
        elif op == "index":
            pages = snapshot(db, head)[1]
            result = {
                "volumes": list(dict.fromkeys(p["volume"] for p in pages.values())),
                "pages": reading_pages(pages),
            }
        elif op == "length":
            result = manuscript_length(root, db, head, req)
        elif op == "setting":
            result = {"text": (root / "设定.md").read_text(encoding="utf-8-sig")}
        elif op == "history":
            viewer = req.get("viewer", "player")
            key = identifier(req["key"])
            result = {
                "changes": [
                    dict(f, source=n)
                    for n, e in trail(db, head)
                    for f in e["facts"]
                    if f["key"] == key and allowed(f, viewer)
                ]
            }
        elif op == "list":
            result = {
                "branches": [
                    dict(r)
                    for r in db.execute(
                        "SELECT * FROM branches WHERE archived=0 OR ?",
                        (int(bool(req.get("include_archived"))),),
                    )
                ],
                "marks": [dict(r) for r in db.execute("SELECT * FROM marks")],
            }
        elif op in ("mark", "fork"):
            point = req.get("at", head)
            if "mark" in req:
                mark = db.execute(
                    "SELECT node FROM marks WHERE name=?", (req["mark"],)
                ).fetchone()
                require(mark, "Unknown mark")
                point = mark[0]
            require(
                any(n == point for n, _ in trail(db, head)),
                "Point outside source branch",
            )
            name = identifier(req["name"])
            if op == "mark":
                db.execute("INSERT INTO marks VALUES(?,?)", (name, point))
            else:
                db.execute(
                    "INSERT INTO branches(name,head,fresh_at) VALUES(?,?,?)",
                    (name, point, point if req.get("retry_luck") else None),
                )
            result = {"name": name, "head": point}
        elif op == "archive":
            require(head == req["expected"], "Head changed")
            db.execute(
                "UPDATE branches SET archived=? WHERE name=?",
                (int(req.get("archived", True)), branch),
            )
            result = {"head": head}
        elif op == "backup":
            result = backup(root, db, req["to"])
        elif op == "export":
            result = export(root, db, head, req)
            if req.get("to"):
                with Path(req["to"]).open("x", encoding="utf-8") as f:
                    f.write(result["text"])
                result = {"file": req["to"]}
        else:
            raise ValueError("Unknown operation: " + op)
        db.commit()
        return result
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--input", type=Path, help="UTF-8 JSON request; default stdin")
    args = parser.parse_args()
    try:
        text = (
            args.input.read_text(encoding="utf-8-sig")
            if args.input
            else sys.stdin.buffer.read().decode("utf-8-sig")
        )
        reply = run(args.work.resolve(), json.loads(text))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        print(dump({"error": str(error)}))
        return 1
    print(dump(reply))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
