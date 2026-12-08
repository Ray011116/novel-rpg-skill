"""Immutable action history, shared by all hosts. Python 3.9+, standard library."""

import hashlib
import json
import os
import secrets
import sqlite3
import uuid

FORMAT = 1
RULES = "d20-v1"
SCHEMA = """
CREATE TABLE nodes(id TEXT PRIMARY KEY, parent TEXT REFERENCES nodes(id), data TEXT NOT NULL);
CREATE TABLE branches(name TEXT PRIMARY KEY, head TEXT REFERENCES nodes(id), archived INTEGER DEFAULT 0,
    fresh_at TEXT);
CREATE TABLE receipts(branch TEXT, request TEXT, payload TEXT, node TEXT, PRIMARY KEY(branch,request));
CREATE TABLE marks(name TEXT PRIMARY KEY, node TEXT REFERENCES nodes(id));
CREATE TABLE rolls(parent TEXT, signature TEXT, result TEXT, PRIMARY KEY(parent,signature));
CREATE INDEX by_parent ON nodes(parent);
CREATE TABLE meta(name TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE manuscript(hash TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE acknowledged(file TEXT PRIMARY KEY, observed TEXT NOT NULL);
"""


def dump(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def identifier(value, name="id"):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 200, "Invalid " + name)
    return value


def menu_fact(choices):
    require(isinstance(choices, list) and choices, "Provide concrete options")
    for choice in choices:
        narrative(choice, "choice")
    custom = "都不满意，自行输入"
    suggestions = [choice for choice in choices if choice != custom]
    require(suggestions, "Provide a concrete option before custom input")
    return {"key": "ui.choice", "value": suggestions + [custom], "audience": ["player"]}


def number(value, lo, hi):
    require(type(value) is int and lo <= value <= hi, f"Expected integer {lo}..{hi}")
    return value


def narrative(value, label):
    require(isinstance(value, str) and bool(value.strip()), "Missing " + label)
    return value


def connect(root):
    require((root / "story.sqlite").is_file(), "No story.sqlite in work directory")
    db = sqlite3.connect(
        (root / "story.sqlite").as_uri() + "?mode=rw", uri=True, isolation_level=None
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version != FORMAT:
        db.close()
        raise ValueError(
            f"Unsupported save format {version}; preserve original and back up before migration"
        )
    return db


def trail(db, head):
    rows = db.execute(
        """WITH RECURSIVE path(id,parent,data,depth) AS (
        SELECT id,parent,data,0 FROM nodes WHERE id=?
        UNION ALL SELECT n.id,n.parent,n.data,p.depth+1 FROM nodes n JOIN path p ON n.id=p.parent
    ) SELECT id,data FROM path ORDER BY depth DESC""",
        (head,),
    )
    for row in rows:
        yield row["id"], json.loads(row["data"])


def branch_info(db, branch):
    row = db.execute("SELECT * FROM branches WHERE name=?", (branch,)).fetchone()
    require(row is not None, "Unknown branch: " + branch)
    return row


def snapshot(db, head):
    facts, pages, actions = {}, {}, {}
    pending = None
    for node, event in trail(db, head):
        for fact in event.get("facts", []):
            facts.pop(fact["key"], None)
            facts[fact["key"]] = dict(fact, source=node)
        if "page" in event:
            page = event["page"]
            slot = page["slot"]
            current = dict(page, source=node)
            action = event.get("action") or pages.get(slot, {}).get("action")
            if action:
                current["action"] = action
            pages[slot] = current
        if event["kind"] in ("act", "correct"):
            actions[node] = event
            pending = node if event.get("pending", True) else None
        if event["kind"] == "finish":
            pending = None
    return facts, pages, actions, pending


def allowed(fact, viewer):
    return viewer == "gm" or "*" in fact["audience"] or viewer in fact["audience"]


def validate_facts(facts):
    require(isinstance(facts, list), "facts must be a list")
    seen = set()
    for fact in facts:
        require(isinstance(fact, dict), "Invalid fact")
        key = identifier(fact["key"], "fact key")
        require(key not in seen, "Duplicate fact key: " + key)
        seen.add(key)
        require("value" in fact, "Missing fact value")
        audience = fact["audience"]
        require(
            isinstance(audience, list)
            and all(isinstance(a, str) and a for a in audience),
            "Specify audience per fact; [] is GM only",
        )
        tags = fact.get("tags", [])
        require(
            isinstance(tags, list) and all(isinstance(tag, str) for tag in tags),
            "Invalid tags",
        )
    return facts


def bind_memories(facts, text=None):
    """A quote is authorized only by a witnessed fact recorded with its scene."""
    for fact in facts:
        if "recall" not in fact:
            continue
        meta = fact["recall"]
        require(isinstance(meta, dict) and isinstance(fact["value"], str), "Invalid memory")
        for field in ("people", "places"):
            names = meta.get(field, [])
            require(isinstance(names, list) and len(names) <= 24 and all(
                isinstance(n, str) and 0 < len(n.strip()) <= 100 for n in names
            ), "Invalid memory subjects")
        require(meta.get("promise") in (None, "open", "fulfilled"), "Invalid promise status")
        if "quote" in meta:
            quote = meta["quote"]
            require(isinstance(quote, str) and 0 < len(quote.strip()) <= 1000
                    and isinstance(text, str) and text.count(quote) == 1,
                    "Quote must identify one exact passage in the recorded scene")


def die():
    return secrets.randbelow(20) + 1


def bonus(spec):
    rank = spec.get("rank", 0)
    require(type(rank) is int and rank in (0, 2, 4, 6), "Unknown proficiency")
    return rank + number(spec.get("modifier", 0), -5, 5)


def score(spec, raw, other=None):
    total = raw + bonus(spec)
    oppose = "opponent" in spec
    target = other + bonus(spec["opponent"]) if oppose else number(spec["dc"], 1, 40)
    outcome = "success" if total >= target else "failure"
    if oppose and total == target:
        outcome = "tie"
    if (
        not oppose
        and "partial" in spec
        and number(spec["partial"], 1, target - 1) <= total < target
    ):
        outcome = "partial"
    result = dict(
        raw=raw,
        total=total,
        target=target,
        outcome=outcome,
        extra=raw == 20 and outcome == "success",
    )
    if oppose:
        result["opponent_raw"] = other
    return result


def resolve_roll(db, parent, spec, fresh):
    identifier(spec["key"], "canonical action and conditions")
    narrative(spec["stakes"], "stakes")
    # The key names the action, stakes and circumstances. Wording of the prose is free.
    mechanics = {
        k: spec[k]
        for k in ("key", "dc", "rank", "modifier", "opponent", "partial")
        if k in spec
    }
    mechanics.update(rank=spec.get("rank", 0), modifier=spec.get("modifier", 0))
    signature = digest(dump(mechanics))
    row = db.execute(
        "SELECT result FROM rolls WHERE parent=? AND signature=?", (parent, signature)
    ).fetchone()
    if row and not fresh:
        raw, other = json.loads(row[0])
    else:
        raw, other = die(), die() if "opponent" in spec else None
    result = score(spec, raw, other)
    db.execute(
        "INSERT OR IGNORE INTO rolls VALUES (?,?,?)",
        (parent, signature, dump([raw, other])),
    )
    return result


def checked_page(root, db, page):
    path = root / page["file"]
    require(path.is_file(), "Missing manuscript: " + page["file"])
    content = path.read_text(encoding="utf-8-sig")
    observed = digest(content)
    if (
        observed != page["hash"]
        and db.execute(
            "SELECT 1 FROM acknowledged WHERE file=? AND observed=?",
            (page["file"], observed),
        ).fetchone()
    ):
        return db.execute(
            "SELECT body FROM manuscript WHERE hash=?", (page["hash"],)
        ).fetchone()[0]
    require(
        observed == page["hash"],
        "Manuscript changed externally: "
        + page["file"]
        + "; inspect changes, then use adopt or restore the accepted text",
    )
    return content


def make_page(root, db, node, data, slot=None):
    content = narrative(data["text"], "prose").replace("\r\n", "\n").replace("\r", "\n")
    page = dict(
        slot=slot or node,
        volume=identifier(data["volume"]),
        chapter=identifier(data["chapter"]),
        file=f"{'实录' if data.get('source_type') == 'session' else '正文'}/{node}.md",
        hash=digest(content),
    )
    if "source_type" in data:
        page["source_type"] = data["source_type"]
    if "action" in data:
        page["action"] = data["action"]
    if "sources" in data:
        page["sources"] = data["sources"]
    (root / page["file"]).parent.mkdir(exist_ok=True)
    # Unique path. Flush a complete file before publishing its reference in SQLite.
    with (root / page["file"]).open("x", encoding="utf-8", newline="\n") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    db.execute("INSERT OR IGNORE INTO manuscript VALUES(?,?)", (page["hash"], content))
    return page


def edition_sources(refs, pages, volume):
    """Pin the exact source versions read by the editor on this branch."""
    require(isinstance(refs, list) and refs, "Expected chapter sources")
    sources = []
    seen = set()
    volumes = set()
    for ref in refs:
        require(isinstance(ref, dict), "Expected a source slot and revision")
        slot = identifier(ref.get("slot"), "source slot")
        page = pages.get(slot)
        require(page and page.get("source_type") != "edition", "Unknown source scene on this branch")
        require(page["source"] == ref.get("revision"), "Source changed; reread material")
        require(slot not in seen, "Duplicate source scene")
        seen.add(slot)
        volumes.add(page["volume"])
        sources.append({"slot": slot, "revision": page["source"]})
    require(volume in volumes, "Include a source scene from the chapter's volume")
    return sources


def change(root, db, branch, req):
    request = identifier(req["request"], "retry ID")
    payload = dump(req)
    old = db.execute(
        "SELECT payload,node FROM receipts WHERE branch=? AND request=?",
        (branch, request),
    ).fetchone()
    if old:
        require(old["payload"] == payload, "Retry ID already used for different input")
        return {"head": old["node"], "replayed": True}
    state = branch_info(db, branch)
    parent = state["head"]
    require(not state["archived"], "Branch archived")
    require(
        req["expected"] == parent,
        "Head changed: resume and decide or fork at expected node",
    )
    kind = req["op"]
    facts, pages, actions, pending = snapshot(db, parent)
    node = uuid.uuid4().hex
    event = {"kind": kind, "facts": validate_facts(req.get("facts", []))}
    bind_memories(event["facts"], req.get("text") if kind in ("record", "finish") else None)
    if "choices" in req:
        require(kind in ("record", "note"), "Choices belong to a scene or setup")
        event["facts"] = validate_facts(event["facts"] + [menu_fact(req["choices"])])
    elif (kind in ("correct", "record", "finish") or (kind == "act" and req.get("pending", True))) and facts.get("ui.choice", {}).get("value"):
        event["facts"] = validate_facts(event["facts"] + [{"key": "ui.choice", "value": None, "audience": ["player"]}])
    if kind == "act":
        require(not pending, "Finish pending action first: " + str(pending))
        event.update(
            intent=narrative(req["intent"], "intent"),
            rules=RULES,
            pending=req.get("pending", True),
            private=req.get("private", False),
        )
        if "roll" in req:
            spec = req["roll"]
            effects = req.get("effects", {})
            require(
                isinstance(effects, dict)
                and set(effects) <= {"success", "failure", "partial", "tie"},
                "Unknown result in effects",
            )
            for additions in effects.values():
                validate_facts(event["facts"] + additions)
                bind_memories(additions)
            score(spec, 1, 1 if "opponent" in spec else None)
            result = resolve_roll(db, parent, spec, state["fresh_at"] == parent)
            event.update(roll=spec, result=result)
            event["facts"] = event["facts"] + effects.get(result["outcome"], [])
    elif kind == "correct":
        original = actions[req["action"]]
        require(
            "roll" in original and req.get("reason"),
            "Correction needs a roll and reason",
        )
        require(
            pending in (None, req["action"]), "Finish unrelated pending action first"
        )
        spec = dict(original["roll"], **req["adjust"])
        require(
            set(req["adjust"]) <= {"rank", "modifier", "dc", "opponent", "partial"},
            "Invalid correction",
        )
        result = score(
            spec, original["result"]["raw"], original["result"].get("opponent_raw")
        )
        event.update(
            roll=spec,
            result=result,
            corrects=req["action"],
            reason=req["reason"],
            intent=original["intent"],
            rules=original["rules"],
            pending=True,
            private=original.get("private", False),
        )
        for _, previous in trail(db, parent):
            if previous.get("kind") == "finish" and previous["action"] == req["action"]:
                event["replace_slot"] = previous["page"]["slot"]
    elif kind in ("record", "finish"):
        event["kind"] = "finish"
        require(pending and req["action"] == pending, "Action is not pending here")
        event["action"] = pending
        slot = actions[pending].get("replace_slot")
        if slot:
            checked_page(root, db, pages[slot])
        previous = pages[slot] if slot else next((p for p in reversed(pages.values()) if p.get("source_type") != "edition"), {})
        volume = req.get("volume", previous.get("volume", "第一卷"))
        chapter = previous.get("chapter", "第一章") if volume == previous.get("volume") else "第一章"
        page = dict(text=req["text"], volume=volume, chapter=req.get("chapter", chapter), action=pending)
        if kind == "record" or (slot and previous.get("source_type") == "session"):
            page["source_type"] = "session"
        event["page"] = make_page(root, db, node, page, slot)
    elif kind == "publish":
        require(not event["facts"], "Publishing cannot change story facts")
        volume = identifier(req["volume"], "volume")
        chapter = identifier(req["chapter"], "chapter")
        require(any(p["volume"] == volume and p.get("source_type") != "edition" for p in pages.values()), "No source scenes for volume")
        require(not any(p["volume"] == volume and p["chapter"] == chapter and p.get("source_type") == "edition" for p in pages.values()), "Chapter already published; use polish")
        page = dict(volume=volume, chapter=chapter, text=req["text"], source_type="edition")
        if "sources" in req:
            page["sources"] = edition_sources(req["sources"], pages, volume)
        event["page"] = make_page(root, db, node, page)
    elif kind in ("polish", "adopt"):
        oldpage = pages[req["slot"]]
        require(not event["facts"], "Edit facts through a separate correction")
        if kind == "polish":
            checked_page(root, db, oldpage)
        else:
            require(
                digest((root / oldpage["file"]).read_text(encoding="utf-8-sig"))
                == req["observed"],
                "File changed again",
            )
            db.execute(
                "INSERT OR REPLACE INTO acknowledged VALUES(?,?)",
                (oldpage["file"], req["observed"]),
            )
        page = dict(oldpage, text=req["text"])
        if "sources" in req:
            require(page.get("source_type") == "edition", "Only editions cite source scenes")
            page["sources"] = edition_sources(req["sources"], pages, page["volume"])
        event["page"] = make_page(root, db, node, page, oldpage["slot"])
    else:
        require(kind == "note", "Unknown mutation")
    db.execute("INSERT INTO nodes VALUES(?,?,?)", (node, parent, dump(event)))
    db.execute("UPDATE branches SET head=? WHERE name=?", (node, branch))
    db.execute("INSERT INTO receipts VALUES(?,?,?,?)", (branch, request, payload, node))
    return {"head": node, **({"result": event["result"]} if "result" in event else {})}
