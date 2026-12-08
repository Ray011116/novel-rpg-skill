import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "novel-rpg" / "scripts"))
import engine
from story import run


def fact(key, value, audience=None, tags=()):
    return dict(
        key=key,
        value=value,
        audience=["*"] if audience is None else audience,
        tags=list(tags),
    )


class Campaign(unittest.TestCase):
    def test_recall_checks_recipient_branch_and_original_revision(self):
        self.call("fork", name="before")
        line = "等末班车回来，我就还你钥匙。"
        action = self.write("act", intent="说话")
        facts = [
            dict(key="promise.key", value="答应还钥匙", audience=["player", "阿遥"],
                 recall=dict(people=["阿遥"], places=["车站"], promise="open", quote=line)),
            dict(key="weather", value="听见报站", tags=["车站"], audience=["*"],
                 recall=dict(quote="各位请下车。")),
            dict(key="guess.key", value="我的猜想", tags=["车站"], audience=["*"]),
        ]
        source = self.write("record", action=action["head"], text="各位请下车。她低声说：" + line,
                            volume="第一卷", facts=facts)["head"]
        self.write("polish", slot=source, text="这里是后来修订的稿子。")
        self.write("note", facts=[dict(key="legacy", value="记得相约", tags=["车站"], audience=["*"])])
        before = self.call("resume")["head"]
        for viewer in ("gm", "player", "阿遥", "路人"):
            items = self.call("recall", viewer=viewer, places=["车站"])["items"]
            self.assertEqual(any(i.get("quote") == line and i["revision"] == source for i in items),
                             viewer != "路人")
            self.assertIn("各位请下车。", [i.get("quote") for i in items])
            self.assertFalse(any(i["key"] == "guess.key" for i in items))
            self.assertNotIn("quote", next(i for i in items if i["key"] == "legacy"))
        self.assertFalse(self.call("recall", branch="before", people=["阿遥"])["items"])
        self.assertEqual(self.call("resume")["head"], before)
        # Someone who learns about the settlement later never inherits the private words.
        self.write("note", facts=[dict(key="promise.key", value="钥匙已还",
                   audience=["player", "阿遥", "路人"], recall=dict(places=["车站"], promise="fulfilled"))])
        for viewer in ("阿遥", "路人"):
            result = self.call("recall", viewer=viewer, places=["车站"])["items"]
            promise = next(i for i in result if i["key"] == "promise.key")
            self.assertEqual(promise.get("quote"), line if viewer == "阿遥" else None)
        gm = self.call("recall", viewer="gm", places=["车站"])["items"]
        self.assertNotIn("路人", next(i for i in gm if i["key"] == "promise.key")["heardBy"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "book"
        self.start = self.call("init", starter="fantasy")["head"]
        self.i = 0

    def call(self, op, **data):
        return run(self.root, dict(op=op, **data))

    def write(self, op, branch="main", **data):
        self.i += 1
        head = self.call("resume", branch=branch, viewer="gm")["head"]
        return self.call(op, branch=branch, expected=head, request=str(self.i), **data)

    def roll(self):
        return dict(
            key="渡井/最后一卷/救人",
            dc=12,
            rank=2,
            modifier=0,
            stakes="成功救人，失败退回",
        )

    def test_interrupted_commit_retry_and_concurrent_writers(self):
        req = dict(
            expected=self.start,
            request="rescue",
            intent="拉弥砂过井",
            roll=self.roll(),
            facts=[fact("scroll", 0)],
            effects={"success": [fact("rescue", "获救")]},
        )
        with patch.object(engine, "die", return_value=10) as rng:
            committed = self.call("act", **req)
            self.assertTrue(self.call("act", **req)["replayed"])
            self.assertEqual(rng.call_count, 1)
        self.assertEqual(committed["result"]["total"], 12)
        self.assertEqual(
            self.call("resume", viewer="gm")["pending"]["action"], committed["head"]
        )
        with self.assertRaisesRegex(ValueError, "Head changed"):
            self.call("act", **dict(req, request="racing"))
        self.write(
            "finish",
            action=committed["head"],
            volume="一",
            chapter="井底",
            text="她握住绳。",
        )
        self.assertNotIn("pending", self.call("resume", viewer="gm"))
        self.assertEqual(len(self.call("history", key="scroll")["changes"]), 2)

    def test_session_menu_material_and_edition(self):
        self.root = self.root.parent / "实录作品"
        menu = ["接班", "等同事留下签名"]
        start = self.call("init", title="交班", session=True, choices=menu,
                          opening=dict(volume="第一卷", chapter="夜班", text="仪表亮了。"))
        self.assertEqual(self.call("resume")["choices"], menu + ["都不满意，自行输入"])
        self.assertEqual(self.call("index"), {"pages": [], "volumes": ["第一卷"]})
        self.assertTrue((self.root / "实录").is_dir())
        self.assertEqual(self.call("length")["passages"], 0)
        with self.assertRaisesRegex(ValueError, "compile"):
            self.call("export", preview=True, volume="第一卷")
        self.call("fork", at=start["head"], name="early")
        action = self.write("act", intent="等同事。原话：我等你签字。",
                            facts=[fact("班次", "夜班"), fact("幕后动机", "尚未揭晓", [])])
        self.assertNotIn("choices", self.call("resume"))
        req = dict(expected=action["head"], request="shift-scene", action=action["head"],
                   text="我等你签字。她把工牌放在了桌上。", choices=["收卷", "继续"])
        self.call("record", **req)
        self.assertTrue(self.call("record", **req)["replayed"])
        self.assertNotIn("pending", self.call("resume", viewer="gm"))
        self.assertEqual(self.call("resume")["choices"][-1], "都不满意，自行输入")
        self.assertEqual(self.call("material", volume="第一卷", branch="early")["total"], 1)
        packet = self.call("material", volume="第一卷", offset=1, limit=1)
        self.assertEqual(packet["scenes"][0]["intent"], "等同事。原话：我等你签字。")
        self.assertEqual(packet["scenes"][0]["changes"], [{"key": "班次", "value": "夜班"}])
        self.assertNotIn("收卷", str(packet["scenes"]))
        self.write("publish", volume="第一卷", chapter="交班", text="工牌落在桌上。“我等你签字。”")
        self.assertEqual(self.call("material", volume="第一卷")["total"], 2)
        exported = self.call("export", preview=True, volume="第一卷")["text"]
        self.assertIn("工牌落在桌上", exported)
        self.assertNotIn("仪表亮了", exported)
        self.assertNotIn("都不满意", exported)
        self.assertEqual(self.call("resume")["last"]["excerpt"], req["text"])
        self.assertEqual(self.call("length", volume="第一卷")["passages"], 1)

    def test_editing_legacy_volume_preserves_sources_and_branch(self):
        original = self.call("index")["pages"][0]
        volume = original["volume"]
        self.call("fork", name="old")
        self.write("publish", volume=volume, chapter="新章", text="一次新的编排。")
        slot = self.call("index")["pages"][0]["slot"]
        self.write("polish", slot=slot, text="成稿。")
        self.assertEqual(self.call("material", volume=volume)["scenes"][0]["slot"], original["slot"])
        self.assertEqual(self.call("index", branch="old")["pages"][0], original)
        self.assertNotIn(original["chapter"], self.call("export", preview=True)["text"])
        self.assertIn("成稿。", self.call("export", preview=True)["text"])

    def test_chapter_sources_survive_source_edits_and_respect_branches(self):
        volume = self.call("index")["volumes"][0]
        scene = self.call("material", volume=volume)["scenes"][0]
        ref = {key: scene[key] for key in ("slot", "revision")}
        self.call("fork", name="earlier")
        chapter = dict(volume=volume, chapter="交还", text="她交回了工钱。")
        edition = self.write("publish", sources=[ref], **chapter)["head"]
        self.write("polish", slot=ref["slot"], text="后来核准的原文。")
        self.write("polish", slot=edition, text="她把工钱交了回去。")
        self.assertEqual(self.call("read", slot=edition)["sources"], [ref])
        self.assertEqual(self.call("read", **ref)["text"], scene["scene"])
        self.assertEqual(self.call("read", slot=ref["slot"])["text"], "后来核准的原文。")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            self.write("polish", slot=edition, text="重编。", sources=[ref])
        with self.assertRaisesRegex(ValueError, "Unknown source"):
            self.write("polish", slot=edition, text="重编。", sources=[dict(slot=edition, revision=edition)])
        latest = self.call("material", volume=volume)["scenes"][0]
        updated = dict(slot=latest["slot"], revision=latest["revision"])
        with self.assertRaisesRegex(ValueError, "Unknown page revision"):
            self.call("read", branch="earlier", **updated)
        self.write("polish", slot=edition, text="重编。", sources=[updated])
        self.assertEqual(self.call("read", slot=edition)["sources"], [updated])
        self.assertNotIn(ref["slot"], self.call("export", preview=True)["text"])

    def test_forks_and_fresh_luck(self):
        self.call("mark", name="渡井前")
        with patch.object(engine, "die", side_effect=[3, 19]) as rng:
            first = self.write("act", intent="过井", roll=self.roll())
            self.call("fork", name="parallel", mark="渡井前")
            other = self.write(
                "act", branch="parallel", intent="纵身过井", roll=self.roll()
            )
            self.assertEqual(first["result"], other["result"])
            self.call("fork", name="luck", mark="渡井前", retry_luck=True)
            new = self.write("act", branch="luck", intent="过井", roll=self.roll())
            self.assertEqual(new["result"]["raw"], 19)
            self.assertEqual(rng.call_count, 2)

    def test_rules(self):
        self.assertEqual(
            engine.score(dict(dc=8, rank=6, modifier=1), 1)["outcome"], "success"
        )
        self.assertFalse(engine.score(dict(dc=20, modifier=-2), 20)["extra"])
        self.assertTrue(engine.score(dict(dc=20), 20)["extra"])
        self.assertEqual(engine.score(dict(opponent={}), 10, 10)["outcome"], "tie")
        self.assertEqual(
            engine.score(dict(dc=16, partial=12), 14)["outcome"], "partial"
        )
        with self.assertRaises(ValueError):
            engine.score(dict(dc=8, modifier=7), 9)

    def test_simultaneous_retry_draws_and_charges_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        barrier = Barrier(2)

        def submit():
            barrier.wait()
            return self.call(
                "act",
                expected=self.start,
                request="one",
                intent="救人",
                roll=self.roll(),
                facts=[fact("scroll", 0)],
            )

        with (
            patch.object(engine, "die", return_value=10) as rng,
            ThreadPoolExecutor(2) as pool,
        ):
            jobs = [pool.submit(submit) for _ in range(2)]
            results = [j.result() for j in jobs]
        self.assertEqual(results[0]["head"], results[1]["head"])
        self.assertEqual(rng.call_count, 1)
        self.assertEqual(len(self.call("history", key="scroll")["changes"]), 2)

    def test_correct_published_scene_preserves_other_branch(self):
        with patch.object(engine, "die", return_value=9):
            original = self.write("act", intent="搭桥", roll=self.roll())
        self.write(
            "finish",
            action=original["head"],
            volume="井",
            chapter="一",
            text="纸桥折断。",
        )
        self.call("fork", name="original")
        corrected = self.write(
            "correct",
            action=original["head"],
            adjust={"modifier": 2},
            reason="遗漏绳索",
        )
        self.write(
            "finish",
            action=corrected["head"],
            volume="井",
            chapter="一",
            text="绳索拉紧，弥砂上岸。",
        )
        self.assertNotIn("纸桥折断", self.call("export", preview=True)["text"])
        self.assertIn("纸桥折断", self.call("export", preview=True, branch="original")["text"])

    def test_hidden_roll_and_correction(self):
        with patch.object(engine, "die", return_value=11):
            rolled = self.write(
                "act",
                intent="暗中端详票根",
                roll=dict(self.roll(), rank=0, hidden=True),
            )
        self.assertNotIn("端详", self.call("export", review=True)["text"])
        correction = self.write(
            "correct",
            action=rolled["head"],
            adjust={"rank": 2},
            reason="漏计既有专长",
            facts=[fact("reveal:" + rolled["head"], True)],
        )
        self.assertEqual(correction["result"]["raw"], 11)
        self.assertEqual(correction["result"]["outcome"], "success")
        self.assertIn("端详", self.call("export", review=True)["text"])

    def test_polish_and_external_edit_leave_sibling_intact(self):
        p = self.call("resume")["last"]
        self.call("fork", name="old")
        body = "旧话，换了一种停顿。"
        (self.root / p["file"]).write_text(body, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "changed externally"):
            self.call("export", preview=True)
        self.call(
            "adopt",
            expected=self.start,
            request="adopt",
            slot=p["slot"],
            observed=engine.digest(body),
            text=body,
        )
        self.assertIn(body, self.call("export", preview=True)["text"])
        self.assertNotIn(body, self.call("export", preview=True, branch="old")["text"])
        self.write("polish", slot=p["slot"], text="修订第二稿。")
        self.assertIn("修订第二稿", self.call("export", preview=True)["text"])

    def test_turns_share_a_chapter_until_an_explicit_break(self):
        self.root = self.root.parent / "原创"
        self.call("init", title="原创")

        def scene(text, branch="main", **placement):
            action = self.write("act", branch=branch, intent=text)
            self.write("finish", branch=branch, action=action["head"], text=text, **placement)

        scene("先听。")
        self.call("fork", name="early")
        scene("再问。")
        self.assertEqual(self.call("length", volume="第一卷", chapter="第一章")["passages"], 2)
        scene("终于明白。", chapter="迟来的回答")
        scene("那天过后。", volume="第二卷")
        scene("另一个选择。", branch="early")
        self.assertEqual(self.call("resume")["last"]["chapter"], "第一章")
        self.assertEqual(self.call("resume", branch="early")["last"]["volume"], "第一卷")
        text = self.call("export", preview=True)["text"]
        self.assertEqual([line for line in text.splitlines() if line.startswith("### ")],
                         ["### 第一章", "### 迟来的回答", "### 第一章"])
        self.assertNotIn("另一个选择", text)

    def test_length_tracks_current_prose_in_the_selected_branch_and_chapter(self):
        page = self.call("resume")["last"]
        before = self.call("length")
        self.call("fork", name="early")
        self.write("polish", slot=page["slot"], text="## 小标题\n水，𠮷。\n A 〇")
        self.assertEqual(
            self.call("length", volume=page["volume"], chapter=page["chapter"]),
            {"han": 3, "nonspace": 6, "passages": 1},
        )
        self.assertEqual(self.call("length", branch="early"), before)
        self.assertEqual(self.call("length", chapter="不存在")["passages"], 0)

    def test_volume_minimum_counts_punctuation_without_a_ceiling(self):
        page = self.call("resume")["last"]
        slot, volume = page["slot"], page["volume"]
        prefix = "## 不计入字数的标题\n　\t"
        body = "路！" * 39999 + "𠮷"
        self.write("polish", slot=slot, text=prefix + body)
        path = self.root.parent / "完整卷.md"
        with self.assertRaisesRegex(ValueError, "79,999.*还差 1 字"):
            self.call("export", volume=volume, to=str(path))
        self.assertFalse(path.exists())
        self.assertIn("试读稿", self.call("export", volume=volume, preview=True)["text"])
        for count in (80000, 120001):
            self.write("polish", slot=slot, text=prefix + body + "。" * (count - len(body)))
            self.assertEqual(self.call("length", volume=volume)["nonspace"], count)
            self.assertNotIn("试读稿", self.call("export", volume=volume)["text"])
        act = self.write("act", intent="继续")
        self.write("finish", action=act["head"], volume="后卷", chapter="河岸", text="到岸。")
        with self.assertRaisesRegex(ValueError, "后卷"):
            self.call("export")

    def test_cross_volume_resume_and_migration_package(self):
        line = "阿穗，剑穗要系两圈。"
        self.write(
            "note",
            facts=[
                fact("sword", "真剑在我手中", ["player"]),
                fact("identity", "青衣客是铸剑人", []),
            ],
        )
        self.call("mark", name="借剑前")
        a = self.write("act", intent="借剑给师姐")
        f = self.write(
            "finish",
            action=a["head"],
            volume="第一卷",
            chapter="拜别",
            text=line,
            facts=[fact("sword", "原剑借给师姐", ["player", "sister"])],
        )
        self.write(
            "note",
            facts=[
                fact(
                    "old-quote",
                    dict(quote=line, slot=f["head"]),
                    ["player", "sister"],
                    ["师姐", "旧约"],
                )
            ],
        )
        a = self.write(
            "act", intent="幕后调包", facts=[fact("actual", "真剑藏在窑里", [])]
        )
        self.write(
            "finish",
            action=a["head"],
            volume="第二卷",
            chapter="窑外",
            text="窑上的火熄了。",
        )
        a = self.write(
            "act",
            intent="收下归还的剑",
            facts=[
                fact("sword", "我相信已拿回真剑", ["player"]),
                fact("nick", "茎上没有旧缺口，疑为赝品；不知换剑者", ["sister"]),
            ],
        )
        self.write(
            "finish",
            action=a["head"],
            volume="第三卷",
            chapter="还剑",
            text="她的指尖在剑茎上停了一刻。",
        )
        player = json.dumps(self.call("lookup", viewer="player"), ensure_ascii=False)
        sister = json.dumps(self.call("resume", viewer="sister"), ensure_ascii=False)
        self.assertIn("相信已拿回", player)
        self.assertNotIn("疑为赝品", player)
        self.assertIn("不知换剑者", sister)
        self.assertNotIn("窑里", sister)
        self.assertNotIn("窑里", player)
        self.assertEqual(self.call("read", slot=f["head"])["text"], line)
        self.call("fork", name="early", mark="借剑前")
        self.assertNotIn("归还", self.call("export", preview=True, branch="early")["text"])
        early = self.call("resume", branch="early", viewer="gm")
        self.assertTrue(any(i["key"] == "identity" for i in early["facts"]))
        self.assertFalse(any(i["key"] == "actual" for i in early["facts"]))
        archive = Path(self.tmp.name) / "搬家.zip"
        self.call("backup", to=str(archive))
        dest = Path(self.tmp.name) / "another-host"
        with ZipFile(archive) as z:
            z.extractall(dest)
        self.assertEqual(run(dest, {"op": "export", "preview": True}), self.call("export", preview=True))
        with closing(sqlite3.connect(dest / "story.sqlite")) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.call("archive", branch="early", expected=early["head"])
        with self.assertRaisesRegex(ValueError, "archived"):
            self.write("note", branch="early", facts=[])

    def test_sheet_tracks_visible_state_without_answering_or_advancing(self):
        self.root = self.root.parent / "灯港"
        rows = [
            {"group": "状态", "label": "体力", "key": "stamina"},
            {"group": "背包", "label": "灯芯", "key": "wicks"},
            {"group": "作品设定", "label": "潮印", "key": "mark"},
        ]
        opening = self.call("init", choices=["修灯", "回家"], facts=[
            fact("sheet.player", rows, ["player"]), fact("stamina", {"current": 4, "max": 8}),
            fact("wicks", 1), fact("mark", "一重", ["gm"]),
        ])
        original = self.call("sheet")
        self.assertEqual(original["head"], opening["head"])
        self.assertEqual([f["label"] for f in original["fields"]], ["体力", "灯芯"])
        self.assertEqual(self.call("resume")["choices"], ["修灯", "回家", "都不满意，自行输入"])
        self.call("fork", name="before")
        request = dict(expected=opening["head"], request="fix", intent="修灯",
                       facts=[fact("stamina", {"current": 3, "max": 8}), fact("wicks", 0)])
        action = self.call("act", **request)
        self.assertTrue(self.call("act", **request)["replayed"])
        card = self.call("sheet")
        self.assertEqual([f["value"] for f in card["fields"]], [{"current": 3, "max": 8}, 0])
        self.assertEqual(card["fields"][1]["source"], action["head"])
        self.assertEqual(self.call("resume", viewer="gm")["pending"]["action"], action["head"])
        self.assertEqual(self.call("sheet", branch="before"), original)
        self.assertEqual(self.call("sheet", character="旅客")["fields"], [])

    def test_legacy_sheet_and_existing_item_keys(self):
        self.assertEqual(self.call("sheet")["fields"][1]["value"], "1")
        self.write("act", intent="用卷轴", facts=[fact("scroll", 0)])
        self.assertEqual(self.call("sheet")["fields"][1]["value"], 0)
        self.root = self.root.parent / "旧档"
        opening = self.call("init", facts=[fact("character:player", "会修灯"), fact("secret", 2, [])])
        legacy = self.call("sheet")
        self.assertFalse(legacy["configured"])
        self.assertEqual([f["value"] for f in legacy["fields"]], ["会修灯"])
        self.assertEqual(self.call("resume")["head"], opening["head"])

    def test_starter_visibility_and_clean_exports(self):
        for stem in ("mystery", "romance", "fantasy"):
            root = Path(self.tmp.name) / stem
            run(root, dict(op="init", starter=stem))
            public = run(root, dict(op="resume"))
            self.assertNotIn("truth", [i["key"] for i in public["facts"]])
            self.assertTrue(public["last"]["excerpt"])
            self.assertNotIn("判定", run(root, dict(op="export", preview=True))["text"])

    def test_role_packet_and_default_branch(self):
        self.call("fork", name="new")
        self.call("switch", branch="new")
        self.write(
            "note",
            branch="new",
            facts=[
                fact("unrevealed-key", "只看见一扇门", ["misa"], ["幕后姓名"]),
                fact("private", "未见过的委托书", ["player"]),
            ],
        )
        self.assertEqual(self.call("resume")["branch"], "new")
        visible = self.call("role", viewer="misa")
        self.assertIn("只看见一扇门", visible["observations"])
        encoded = json.dumps(visible, ensure_ascii=False)
        for text in ("未见过的委托书", "unrevealed-key", "幕后姓名", "失踪的封蜡"):
            self.assertNotIn(text, encoded)
        self.assertNotIn(
            "只看见一扇门",
            self.call("role", viewer="misa", branch="main")["observations"],
        )
        with self.assertRaises(ValueError):
            self.call("role", viewer="gm")

    def test_future_format_preserves_original(self):
        dest = Path(self.tmp.name) / "before-upgrade.zip"
        self.call("backup", to=str(dest))
        with closing(sqlite3.connect(self.root / "story.sqlite")) as db:
            db.execute("PRAGMA user_version=2")
        with self.assertRaisesRegex(ValueError, "Unsupported save format"):
            self.call("resume")
        fresh = Path(self.tmp.name) / "restored"
        with ZipFile(dest) as backup:
            backup.extractall(fresh)
        self.assertEqual(run(fresh, {"op": "resume"})["head"], self.start)


if __name__ == "__main__":
    unittest.main()
