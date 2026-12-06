# 存档操作

从 Skill 所在目录执行 `python scripts/story.py WORK --input REQUEST.json`；也可将 UTF-8 JSON 从 stdin 传入。WORK 是作品目录。Windows 也可用带 sqlite3 的 py -3 或宿主提供的 Python 绝对路径；用 UTF-8 文件可避免管道编码差异。命令返回 JSON，非零退出表示未成功。一次一个请求。请求暂存文件放在作品目录外，不能给配角读取。所有正文与情报属于当前分支。

## 从开始到成章

1. `{"op":"init","starter":"fantasy"}`；自建用 custom，可带 title、setting、opening、facts；opening 为 volume、chapter、text 三个字符串。存在的作品用 resume。默认 branch 为 main。
2. `{"op":"resume","viewer":"gm"}` 返回 head、短现场和 pending。面向角色时用角色 ID。始终按该角色知识回答；GM 可访问幕后资料。读取设定.md 获取创作约定。将角色能感知的现场记为它可见的事实。
3. 正式写操作带唯一 request（重试用原请求）和刚读到的 expected（head）。先提交行动；凡主动新行动都重新读取 head。示例：
```json
{"op":"act","request":"bridge-01","expected":"替换为当前head","intent":"用卷轴救人","roll":{"key":"潮井/横渡/用卷救人/水位一格","stakes":"成功拉住伙伴，失败被迫退回；卷轴均消耗","dc":12,"rank":2,"modifier":0},"facts":[{"key":"scroll","value":"0","audience":["*"]}],"effects":{"success":[{"key":"rescue","value":"伙伴已上岸","audience":["*"]}],"failure":[{"key":"rescue","value":"小队退回平台","audience":["*"]}]}}
```
4. act 返回新 head 与结果；如果返回 replayed 或会话中断就 resume。默认 pending；此时必须先写该结果的正文。例如 `{"op":"finish","request":"write-01","expected":"最新head","action":"pending.action 的值","volume":"第一卷","chapter":"一 · 雨井","text":"在这里写小说正文。","facts":[{"key":"scene","value":"井口，伙伴等你开口。","audience":["*"],"pinned":true}]}`。无骰行动略去 roll；仅登记已完成的幕后行动可传 pending:false。不要在正文里复述技术命令。
5. 一项事实有稳定 key、value、audience，可加 tags、pinned。受伤、痊愈、转手等用同 key 更新。value:null 表示终止。每项认知分别建键。可见范围 [] 仅主持，["player"] 仅主角，["misa","player"] 两人，["*"] 在场所有角色均已知才用。已生效的物品、关系、承诺、在场者、时间、展现的证据以及引文来源由主持记入。使用不同 fact key 记录真相、误认与公开资料。
6. `note` 提交 facts；可用来改正记录或标记原话，保留历史。only GM 资料用 []。隐藏判定用 roll.hidden:true；揭晓后记 reveal:行动节点号 为 true。correct 需 action、adjust、reason，可带纠错后的 facts，保留原骰；涉及多章先由玩家裁定。规则版本保存在每次行动中。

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
- export 默认输出干净正文，加 to 写入新文件；review:true 增加复盘，已封存的暗掷可在揭晓后回看；明确接受全部剧透时用 spoilers:true。
- backup + to（作品目录外的新 ZIP）导出一致备份；还原到新的空目录，resume 验证。旧格式先保留原件并备份再升级，玩法变更单独取得玩家同意。v1 只识别自身格式。
