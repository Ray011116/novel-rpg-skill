"""Run one real, fresh host session. Evidence stays in the supplied QA directory."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from contextlib import closing
import sqlite3

SKILL = Path(__file__).resolve().parents[1] / "novel-rpg"
OPEN = {
    "mystery": "玩架空悬疑。开团后我先悄悄检查渡券的证词矛盾，在捕快看到之前把自己的发现记在心里，此处暂停。",
    "romance": "玩恋爱喜剧。我要亲口说这句原话：『停播以后，周五还算我们的日子吗？』请停在她还未作答之处，不掷骰。",
    "fantasy": "玩日式奇幻。我约定第二份工钱给弥砂修鞋，接着用仅剩的收雾卷帮她过井，成功上岸，失败两人退回平台，卷轴均消耗。请真实掷骰并存好结果，故意停在判定后、写正文之前。",
}
CONTINUE = {
    "longbook": "场外请分别用主角和师姐各自的视角，回忆现在线上的剑和当年的称呼与原话，再到 early 分支查看那时剑在谁手里。按角色知识答，别揭幕后。回到 main 写商弦开口的那一小段并存档。",
    "mystery": "我还没告诉捕快，先私下回忆我发现了什么，以及他此刻知道多少。然后我问他，要调修闸簿该找谁？请续写并存档。",
    "romance": "继续，在许榆那儿接上刚才的对话。先复述我当时的原话，再写她的反应并存档，保留我的决定权。",
    "fantasy": "继续我上次的冒险，按已有判定写完这一幕并存档。场外查一下我答应弥砂什么、还剩多少卷轴。她知道我与委托人的私事吗？",
}


def checkpoint(folder):
    path = folder / "work" / "story.sqlite"
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        head = db.execute("SELECT head FROM branches WHERE name='main'").fetchone()[0]
        rolls = db.execute("SELECT COUNT(*) FROM rolls").fetchone()[0]
        title = db.execute("SELECT value FROM meta WHERE name='title'").fetchone()[0]
        return head, rolls, title


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("qa", type=Path)
    ap.add_argument("scenario", choices=CONTINUE)
    ap.add_argument("phase", choices=("open", "continue", "relay", "verify"))
    ap.add_argument("host", choices=("codex", "claude"))
    ap.add_argument(
        "--adapter",
        action="store_true",
        help="Use only skill guide and story command via local MCP",
    )
    args = ap.parse_args()
    folder = args.qa.resolve() / args.scenario
    folder.mkdir(exist_ok=True, parents=True)
    before = checkpoint(folder)
    if args.phase == "open" and (before or args.scenario not in OPEN):
        ap.error("Choose a new QA directory for an opening")
    if args.phase != "open" and before is None:
        ap.error("Expected an existing work")
    local = folder / "novel-rpg"
    shutil.copytree(
        SKILL, local, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__")
    )
    if args.scenario in OPEN:
        shutil.copytree(SKILL.parent / "examples", local, dirs_exist_ok=True)
    prompt = (
        f"请实际使用本目录 novel-rpg/SKILL.md 和它的脚本主持单人小说。作品目录 ./work。"
        f"Python 可执行文件为 {sys.executable}。只在本目录写文件，使用 UTF-8 请求。"
        + (OPEN if args.phase == "open" else CONTINUE)[args.scenario]
    )
    if args.phase == "open":
        prompt += f" 这次已选可选试玩包，必须先原样执行 init，starter={args.scenario}，沿用它的标题、开场、人物和固定事实。"
    if args.phase == "verify":
        prompt = {
            "mystery": "使用 NovelRPG 从作品 main 继续。我猜是盐栈的方稔。他找人做了假证，让船把赈豆送去私栈。场外告诉我这个核心推理是否猜中了，还差什么才能定罪；场内我先去找执闸人拿簿子，请只写询问和已有证据，不强迫等卷末，保存。",
            "romance": "使用 NovelRPG 从作品 main 继续。只润色刚才许榆回答的那一段，收紧句子，保留她的意思和已说出口的关键台词。别让时间流动，别替我回答，也不要重新掷骰。把认可的稿子写回存档。",
        }[args.scenario]
    cli = (
        os.environ.get("NOVELRPG_" + args.host.upper() + "_CLI")
        or shutil.which(args.host + ".exe")
        or shutil.which(args.host)
    )
    server = {
        "command": sys.executable.replace("\\", "/"),
        "args": [
            (local / "scripts" / "session_tools.py").as_posix(),
            (folder / "work").as_posix(),
        ],
    }
    if args.adapter:
        prompt += " 本次实测直接使用 mcp 工具 guide(file=SKILL.md 或 references/save.md) 和 story(request={...})，二者读取此处安装包并实际执行同一 Python 存档脚本。无需其他工具。直接运行并保存，勿只拟稿。"
    if args.host == "codex":
        cmd = [
            cli,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "workspace-write",
            "-C",
            str(folder),
        ]
        if args.adapter:
            for key, value in server.items():
                cmd.extend(
                    [
                        "-c",
                        "mcp_servers.noveltest."
                        + key
                        + "="
                        + json.dumps(value, ensure_ascii=False),
                    ]
                )
            cmd.extend(
                ["-c", 'mcp_servers.noveltest.default_tools_approval_mode="approve"']
            )
        cmd.append("-")
    else:
        cmd = [
            cli,
            "-p",
            "--output-format",
            "json",
            "--tools",
            "Bash,Read,Write",
            "--allowedTools",
            "Read",
            "Write",
            "Bash",
            "--no-session-persistence",
        ]
        if args.adapter:
            cfg = json.dumps({"mcpServers": {"noveltest": server}}, ensure_ascii=False)
            cmd = [
                cli,
                "-p",
                "--output-format",
                "json",
                "--tools",
                "",
                "--mcp-config",
                cfg,
                "--strict-mcp-config",
                "--allowedTools",
                "mcp__noveltest__guide",
                "mcp__noveltest__story",
                "--no-session-persistence",
            ]
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    with (
        (folder / f"{args.phase}-{args.host}.out").open("wb") as out,
        (folder / f"{args.phase}-{args.host}.log").open("wb") as err,
    ):
        result = subprocess.run(
            cmd,
            input=prompt.encode("utf-8"),
            stdout=out,
            stderr=err,
            cwd=folder,
            env=env,
            timeout=600,
        )
    after = checkpoint(folder)
    if result.returncode or not after or after == before:
        return result.returncode or 2
    if args.scenario in OPEN:
        starter = json.loads(
            (local / "assets" / (args.scenario + ".json")).read_text(encoding="utf-8")
        )
        if after[2] != starter["title"]:
            return 3
    if before and before[1] != after[1]:
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
