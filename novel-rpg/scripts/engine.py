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
            pages[page["slot"]] = dict(page, source=node)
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
        file=f"正文/{node}.md",
        hash=digest(content),
    )
    # Unique path. Flush a complete file before publishing its reference in SQLite.
    with (root / page["file"]).open("x", encoding="utf-8", newline="\n") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    db.execute("INSERT OR IGNORE INTO manuscript VALUES(?,?)", (page["hash"], content))
    return page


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
    elif kind == "finish":
        require(pending and req["action"] == pending, "Action is not pending here")
        event["action"] = pending
        slot = actions[pending].get("replace_slot")
        if slot:
            checked_page(root, db, pages[slot])
        previous = pages[slot] if slot else next(reversed(pages.values()), {})
        volume = req.get("volume", previous.get("volume", "第一卷"))
        chapter = previous.get("chapter", "第一章") if volume == previous.get("volume") else "第一章"
        page = dict(req, volume=volume, chapter=req.get("chapter", chapter))
        event["page"] = make_page(root, db, node, page, slot)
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
        event["page"] = make_page(
            root, db, node, dict(oldpage, text=req["text"]), oldpage["slot"]
        )
    else:
        require(kind == "note", "Unknown mutation")
    db.execute("INSERT INTO nodes VALUES(?,?,?)", (node, parent, dump(event)))
    db.execute("UPDATE branches SET head=? WHERE name=?", (node, branch))
    db.execute("INSERT INTO receipts VALUES(?,?,?,?)", (branch, request, payload, node))
    return {"head": node, **({"result": event["result"]} if "result" in event else {})}
