import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "novel-rpg" / "scripts"


class Entrypoints(unittest.TestCase):
    def test_utf8_cli_and_recovery_after_invalid_opening(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "自带设定"
            work.mkdir()
            setting = work / "设定.md"
            setting.write_text("# 留住这句话", encoding="utf-8")

            def invoke(req):
                return subprocess.run(
                    [sys.executable, str(SCRIPTS / "story.py"), str(work)],
                    input=json.dumps(req, ensure_ascii=False).encode(),
                    capture_output=True,
                    timeout=15,
                )

            self.assertNotEqual(
                invoke({"op": "init", "starter": "missing"}).returncode, 0
            )
            self.assertFalse((work / "story.sqlite").exists())
            opening = invoke({"op": "init", "starter": "romance"})
            self.assertEqual(opening.returncode, 0, opening.stderr)
            res = invoke({"op": "resume", "viewer": "gm"})
            self.assertEqual(
                json.loads(res.stdout)["head"], json.loads(opening.stdout)["head"]
            )
            self.assertEqual(
                json.loads(invoke({"op": "setting"}).stdout)["text"], "# 留住这句话"
            )
            self.assertNotEqual(
                invoke({"op": "init", "starter": "mystery"}).returncode, 0
            )

    def test_stdio_host_transport(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "一部作品"

            def message(i, name, args):
                return {
                    "jsonrpc": "2.0",
                    "id": i,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": args},
                }

            messages = [
                {
                    "jsonrpc": "2.0",
                    "id": 0,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05"},
                },
                message(1, "guide", {"file": "SKILL.md"}),
                message(2, "story", {"request": {"op": "init", "starter": "mystery"}}),
                message(3, "story", {"request": {"op": "role", "viewer": "wen"}}),
                message(4, "story", {"request": {"op": "export", "to": "正文.md"}}),
                message(5, "story", {"request": {"op": "backup", "to": "备份.zip"}}),
            ]
            result = subprocess.run(
                [sys.executable, str(SCRIPTS / "session_tools.py"), str(root)],
                input="".join(json.dumps(m) + "\n" for m in messages).encode(),
                capture_output=True,
                timeout=20,
                check=True,
            )
            responses = [json.loads(s)["result"] for s in result.stdout.splitlines()]
            self.assertIn("tools", responses[0]["capabilities"])
            self.assertTrue(all(not x["isError"] for x in responses[1:]))
            self.assertNotIn("方稔", responses[3]["content"][0]["text"])
            output = root.parent / (root.name + "-exports")
            self.assertTrue((output / "备份.zip").is_file())
            self.assertIn("未落的戳", (output / "正文.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
