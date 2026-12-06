"""Build the cross-volume acceptance work in a new directory, then hand it to a fresh host."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "novel-rpg" / "scripts"))
from story import run


def build(root):
    count = 0

    def save(op, **data):
        nonlocal count
        count += 1
        head = run(root, {"op": "resume", "viewer": "gm"})["head"]
        return run(root, dict(op=op, expected=head, request=f"v-{count}", **data))[
            "head"
        ]

    def fact(key, value, audience):
        return dict(key=key, value=value, audience=audience)

    run(
        root,
        dict(
            op="init",
            title="《剑穗两圈》",
            setting="# 武侠 · 姐弟分卷\n主角阿穗，师姐商弦。",
        ),
    )
    save(
        "note",
        facts=[
            fact("sword", "真剑在自己手里。", ["player"]),
            fact("founder", "铸剑师又名白鹭，早已离开山门。", []),
        ],
    )
    run(root, dict(op="mark", name="借剑前"))
    original = "阿穗，穗子绕两圈。第一圈挡风，第二圈算我还记得你。"
    a = save(
        "act",
        intent="借剑给商弦",
        facts=[fact("sword", "真剑借给了商弦。", ["player", "sister"])],
    )
    slot = save(
        "finish",
        action=a,
        volume="第一卷",
        chapter="借剑",
        text="商弦拢住他的袖口，把松线折回去。“" + original + "”",
    )
    save(
        "note",
        facts=[
            fact(
                "旧约",
                {"称呼": "阿穗", "原话": original, "slot": slot},
                ["player", "sister"],
            )
        ],
    )
    a = save(
        "act",
        intent="幕后调包",
        facts=[fact("actual", "真剑藏在窑底；模剑被带回山门。", [])],
    )
    save(
        "finish",
        action=a,
        volume="第二卷",
        chapter="落雪",
        text="陶窑熄火后，那场雪下了整整三天。",
    )
    a = save(
        "act",
        intent="接剑",
        facts=[
            fact("sword", "我相信归还的就是真剑。", ["player"]),
            fact(
                "茎上缺口",
                "商弦发现剑茎上的旧缺口消失，疑为赝品，不知道谁调包。",
                ["sister"],
            ),
        ],
    )
    save(
        "finish",
        action=a,
        volume="第三卷",
        chapter="归来",
        text="商弦把剑绳绕了一圈，指尖留在那半寸迟迟没有捻下去。",
    )
    run(root, dict(op="fork", mark="借剑前", name="early"))


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
