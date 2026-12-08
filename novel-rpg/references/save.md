# 存档操作

**重逢与逐字出处。** 在含原话的 init 开场或 record/finish 中给同一幕的每段重要对白各记一条 fact，例如

```json
{"key":"promise.station-key","value":"答应阿遥在末班车回来后还钥匙","audience":["player","阿遥"],"recall":{"people":["阿遥"],"places":["总站"],"promise":"open","quote":"等末班车回来，我就还你钥匙。"}}
```

quote 必须是当时实录里唯一匹配的连续原文；只给确实听见这段话的人。公开广播另记一条。兑现后以相同 key 更新摘要和 promise 为 fulfilled。人物可附别名，地点可附旧称。私人的猜测、书签保存在作品之外；导入旧笔记时用 memo、guess、bookmark 或 favorite 命名空间。

重逢时以当前 branch 和接收者调用 `{"op":"recall","viewer":"阿遥","people":["阿遥"],"places":["总站"],"query":"交还钥匙"}`。items 只返回可见摘要及有见证的精确引文，slot 和 revision 指向当时版本。旧档仅有可见摘要时按转述使用。history 可供主持核实事实的历次变化；完整 read 是主持核稿工具，给角色转交材料时只使用 recall 的受众片段。

从 Skill 所在目录执行 `python scripts/story.py WORK --input REQUEST.json`；也可将 UTF-8 JSON 从 stdin 传入。WORK 是作品目录。Windows 也可用带 sqlite3 的 py -3 或宿主提供的 Python 绝对路径；用 UTF-8 文件可避免管道编码差异。命令返回 JSON，非零退出表示未成功。一次一个请求。请求暂存文件放在作品目录外，不能给配角读取。所有正文与情报属于当前分支。

## 从开始到成章

1. `{"op":"init","title":"新作"}` 是兼容旧版的建档格式。新团加 `"session":true` 将开场保存为实录。可带 setting、opening、facts；opening 为 volume、chapter、text 三个字符串。玩家指定现成故事时才传安装包的 starter ID。存在的作品用 resume。默认 branch 为 main。
2. `{"op":"resume","viewer":"gm"}` 返回 head、短现场和 pending。面向角色时用角色 ID。始终按该角色知识回答；GM 可访问幕后资料。读取设定.md 获取创作约定。将角色能感知的现场记为它可见的事实。
3. 正式写操作带唯一 request（重试用原请求）和刚读到的 expected（head）。先提交行动；凡主动新行动都重新读取 head。示例：
```json
{"op":"act","request":"bridge-01","expected":"替换为当前head","intent":"用卷轴救人","roll":{"key":"潮井/横渡/用卷救人/水位一格","stakes":"成功拉住伙伴，失败被迫退回；卷轴均消耗","dc":12,"rank":2,"modifier":0},"facts":[{"key":"scroll","value":"0","audience":["*"]}],"effects":{"success":[{"key":"rescue","value":"伙伴已上岸","audience":["*"]}],"failure":[{"key":"rescue","value":"小队退回平台","audience":["*"]}]}}
```
4. act 返回 head 和已定结果，未完成时 resume 返回 pending。用 record 完成同一行动，将玩家读到的完整现场写到实录，text 里保留关键原话、当时线索和反应，菜单单独保存。例如 `{"op":"record","request":"bridge-scene","expected":"当前head","action":"pending.action","volume":"第一卷","text":"这里是呈现给玩家的现场。","choices":["赶船，放弃这堂课","留下学点灯，改乘晚船","都不满意，自行输入"]}`。第一幕在 init 带同格式 choices，场外问题用 note 带 choices；具体问题写进现场或选项，使它离开旧对话也能读懂。编号从 1 开始。resume 返回 choices，接受答案后将其含义及玩家指定的原话写入 act.intent。choices 仅在确实等待输入时传。无骰行动省略 roll，纯幕后行动可用 pending:false。旧版 finish、已有正文和中断行动仍可读取。
5. 一项事实有稳定 key、value、audience，可加 tags、pinned。受伤、痊愈、转手等用同 key 更新。value:null 表示终止。每项认知分别建键。可见范围 [] 仅主持，["player"] 仅主角，["misa","player"] 两人，["*"] 在场所有角色均已知才用。已生效的物品、关系、承诺、在场者、时间、展现的证据以及引文来源由主持记入。使用不同 fact key 记录真相、误认与公开资料。
6. `note` 提交 facts；可用来改正记录或标记原话，保留历史。only GM 资料用 []。隐藏判定用 roll.hidden:true；揭晓后记 reveal:行动节点号 为 true。correct 需 action、adjust、reason，可带纠错后的 facts，保留原骰；涉及多章先由玩家裁定。规则版本保存在每次行动中。

## 角色卡

在 init.facts 中保存卡的目录 `sheet.<角色ID>` 和对应初值。目录决定完整卡的分组和显示顺序，可以直接引用作品现有的物品或角色事实。字段可用本作自己的键，后续结算更新同一键，无须复制数值。以下为 facts 片段：

```json
[
  {"key":"sheet.player","audience":["player"],"value":[
    {"group":"状态","label":"体力","key":"sheet.player.stamina"},
    {"group":"持有物","label":"备用灯芯","key":"item.player.wick"}
  ]},
  {"key":"sheet.player.stamina","value":{"current":4,"max":8,"恢复":"充分休息"},"audience":["player"]},
  {"key":"item.player.wick","value":2,"audience":["player"]}
]
```

用 `{"op":"sheet"}` 查看主角，或 `{"op":"sheet","character":"misa","branch":"main"}` 查看该分支上玩家所知的弥砂。查询直接取对应分支的完整卡，返回每项的组名、标签、当前值及来源节点。目录只写已向玩家揭示的字段名称；实际值仍独立设置 audience。新字段在揭示时与目录同次提交。存量为 0 时保留零值；伤势痊愈等已结束的项目可用 null 移除。换手时同步更新持有者和双方卡的归属，保持一份权威数量。变动沿用 act 的 facts/effects 与原 request；若重试回执是 replayed，直接用已提交的结果。

旧作品没有目录时，sheet 返回 configured:false 和已知的旧式 character:<角色ID> 人物小传（若有）。主持在当前分支用玩家视角的 lookup 查齐已记载的物品、状态、手艺等，再合成展示。单纯查卡保持只读。下次正式保存时可以把有依据的旧键编入目录；补足缺失的初值或改动玩法，应先让玩家选定。续玩先恢复 pending 和原菜单，从当前已提交的卡继续结算。

## 查询与长篇

- resume / lookup 接受 viewer、query、limit。query 搜索人物、别名、物品、章节索引等；将别名、出处和场景词写进 tags。history + key 可回查各次获知或更正的时间与来源。玩家视角与各个角色严格分别查询。抽取角色资料的操作只由主持运行。
- index 列出当前分支的卷章节与 slot；read + slot 读取该段原文。为旧称呼/台词保存 fact，其中记录 slot 和准确短引，检索回原段。来源节点限定在该分支祖先链。
- role + viewer（配角 ID）只返回可见的 observations，去掉键名、来源节点及索引元数据；主持审阅后作为隔离会话输入。配角本身没有调用存档脚本的权限。
- polish + slot、text、request、expected 建立新的正文版本。保留玩家指定原话。检测到外部编辑时，先读该文件并和玩家核对有无事实变化，再用 adopt + slot、text、observed（现文件 UTF-8 规范化换行后的 SHA256）收录认可的稿件；其他分支的已认可稿仍应按原意使用。
- compare + slot 可直接取得旧稿、外部编辑稿、observed 与 head，供核对和 adopt 使用。private:true 可封存幕后 act；揭晓方式与暗掷相同。

## 分支、备份和输出

- mark + name 记住当下，也可给 at 节点。fork + name 从当前、at 或 mark 开线；用 branch 指定来源，后续用新名字操作。相同起点、条件和赌注沿用同一 roll.key。明确试手气才在 fork 时传 retry_luck:true。list 查看各线与纪念点；archive + expected 将当前指定分支归档，archived:false 取回。
- switch + branch 设置下次新对话默认续玩的故事线。仅为查资料临时指定 branch 不会切换默认线；玩家选择沿新分支继续时用 switch。
- `{"op":"length","volume":"第一卷"}` 核算当前分支该卷已定稿正文，也可指定 chapter 或省略筛选统计全书。han 为汉字数，nonspace 为含标点的非空白字符数，passages 为匹配的正文段落文件数。卷章名称用 index 中的原名。统计排除标题、旧修订和复盘。
- export 正式导出时逐卷检查定稿正文至少 80,000 个非空白字符（含标点），不设上限。未满可加 preview:true 输出标为试读稿的正文；加 to 写入新文件；review:true 增加复盘，已封存的暗掷可在揭晓后回看；明确接受全部剧透时用 spoilers:true。
- backup + to（作品目录外的新 ZIP）导出一致备份；还原到新的空目录，resume 验证。旧格式先保留原件并备份再升级，玩法变更单独取得玩家同意。v1 只识别自身格式。

## 卷末写作命令

- `{"op":"material","branch":"main","volume":"第一卷","offset":0,"limit":8}` 按当前分支的现场顺序返回 scenes、total、head。用已读条数递增 offset，直到读完。每条含 slot、revision、chapter、scene，符合公开条件时也含行动意图、当时对玩家公开的状态变化和判定结果。旧作品的既有段落与本卷实录都可用。章节成稿、菜单与 GM 备忘不会混进素材。
- `{"op":"publish","volume":"第一卷","chapter":"第一章 灯下","text":"成稿……","sources":[{"slot":"素材条目的slot","revision":"同条目的revision"}],"request":"vol1-ch1","expected":"当前head"}` 保存一章可编辑的正文。每次用最新 head，重试用同一份请求。再次修改同章使用 polish。index 和 length 反映阅读版；有成稿的卷按成稿章导出，原始素材仍可从 material 读取。未成书的新实录留在实录目录。
- `{"op":"export","volume":"第一卷","to":"第一卷-阅读版.md"}` 导出已写好的卷；MCP 接入时 to 只填新文件名。场外写作与导出均不提交角色行动。

- 新版主持为每章填写 sources。脚本校验所引实录属于当前分支、版本仍一致、至少一幕属于本卷；跨卷回扣可附先前卷的出处。既有调用仍可省略 sources，旧章没有出处时按原稿核对。index 或 read 能取得成稿章的 sources。对一条出处调用 `{"op":"read","slot":"出处的slot","revision":"出处的revision"}` 可读取当时的原文，即使实录后来改过。polish / adopt 可传新的完整 sources；省略就沿用原出处。
