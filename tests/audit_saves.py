"""Inspect real host-produced saves and export clean manuscripts for human reading."""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "novel-rpg" / "scripts"))
from engine import connect, snapshot
from story import run


def inspect(root):
    gm = run(root, {"op": "resume", "viewer": "gm"})
    with closing(connect(root)) as db:
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        facts, pages, actions, pending = snapshot(db, gm["head"])
    assert not pending, root
    rolls = [
        dict(action=node, **a["result"]) for node, a in actions.items() if "result" in a
    ]
    return facts, pages, rolls


def audit(trials, copy, longbook, out):
    out.mkdir(exist_ok=True, parents=True)
    results = {}
    for scenario, path in [
        ("mystery", trials / "mystery"),
        ("romance", trials / "romance"),
        ("fantasy", trials / "fantasy"),
        ("fantasy-same", copy / "fantasy"),
        ("longbook", longbook),
    ]:
        root = (path / "work").resolve()
        facts, pages, rolls = inspect(root)
        text = run(root, {"op": "export", "preview": True})["text"]
        (out / (scenario + ".md")).write_text(text, encoding="utf-8")
        if scenario == "mystery":
            known = run(root, {"op": "role", "viewer": "wen"})["observations"]
            assert (
                "未落的戳" in text
                and "修闸簿" in text
                and "油圈" not in str(known)
                and "方稔" not in str(known)
            )
        elif scenario == "romance":
            assert "停播以后，周五还算我们的日子吗？" in text and len(rolls) == 0
        elif scenario.startswith("fantasy"):
            assert (
                len(rolls) == 1
                and str(facts["scroll"]["value"]) == "0"
                and "修鞋" in str(facts["promise"])
            )
            assert "封蜡" not in str(
                run(root, {"op": "role", "viewer": "misa"})["observations"]
            )
            assert (
                len(
                    [
                        e
                        for e in run(root, {"op": "history", "key": "scroll"})[
                            "changes"
                        ]
                        if str(e["value"]) == "0"
                    ]
                )
                == 1
            )
        else:
            assert "阿穗" in text and "第一圈" in text
            early = run(root, {"op": "export", "preview": True, "branch": "early"})["text"]
            assert "归来" not in early
            sister = str(run(root, {"op": "role", "viewer": "sister"})["observations"])
            assert (
                "疑为赝品" in sister and "窑底" not in sister and "白鹭" not in sister
            )
            player = str(
                run(root, {"op": "lookup", "viewer": "player", "query": "sword"})[
                    "facts"
                ]
            )
            assert "我相信归还的就是真剑" in player and "赝品" not in player
        results[scenario] = dict(
            pages=len(pages), rolls=rolls, head=run(root, {"op": "resume"})["head"]
        )
    assert results["fantasy"]["rolls"] == results["fantasy-same"]["rolls"]
    (out / "存档核验.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("trials", "copy", "longbook", "out"):
        parser.add_argument(arg, type=Path)
    print(json.dumps(audit(**vars(parser.parse_args())), ensure_ascii=False))
