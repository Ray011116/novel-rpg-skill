# 没有可用 shell 时，如何继续同一部作品

将一个本地 stdio MCP 服务注册到主持会话。命令是本机可用的 Python 可执行文件；两个参数依次是本 Skill 的 scripts/session_tools.py 绝对路径、这部作品目录的绝对路径。首次 init 会创建作品目录。例子中的绝对路径请按实际位置替换。此入口只绑定一部作品，直接使用同一 Python 实现，不另建存档或调用模型服务。

Codex 的 MCP 设置示例：

```toml
[mcp_servers.novel_rpg]
command = "C:/Python312/python.exe"
args = ["D:/Skills/novel-rpg/scripts/session_tools.py", "D:/Books/槐津案"]
```

Claude Code 的本地 MCP 配置示例：

```json
{"mcpServers":{"novel_rpg":{"command":"C:/Python312/python.exe","args":["D:/Skills/novel-rpg/scripts/session_tools.py","D:/Books/槐津案"]}}}
```

主持使用 guide 读取 SKILL.md 和 references 下的相关指引；story 接受 references/save.md 中的同一个 request 对象。setting 可读取作品设定。导出或备份的 to 传文件名（.md 或 .zip），生成的文件放在作品目录旁的“作品名-exports”目录。为避免覆盖，请使用新的文件名。服务只应授予主持；知情隔离的角色不拥有这两个工具。

MCP 路径解决的是宿主没有 shell 的问题。Python 或数据库本身不可用时，按可靠存档点暂停正式行动。
