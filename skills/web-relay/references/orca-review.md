# 在 Orca 浏览器收发 Gemini 评审

运行 `orca skills get orca-cli --reference browser` 读取当前宿主文档。助手用本轮页面快照确定可见控件，所有操作固定同一 `--page <browserPageId>`。以下评审命令都由 `python -X utf8 scripts/gemini_review.py` 执行；除 prepare 外，Orca 子命令均传 `--root <项目根> --round <编号> --page <ID> --url <当前完整URL>`。

1. 从 prepare 回执读本轮意图。新轮默认 4 Neon / xHigh，当前任务明确 Medium 时在 prepare 传 `--reasoning Medium`。
2. 助手通过 `orca click --page <ID> --expect-url <URL> --selector "<模型菜单按钮>"` 展开菜单。运行 `orca-select --setting model --selected "<4 Neon选项CSS>" --current "<显示当前模型值的控件CSS>"`。打开思考菜单并按本轮目标执行 `orca-select --setting reasoning --selected "<目标档位选项CSS>" --current "<显示当前档位值的控件CSS>"`。如菜单层级不同，依照当前快照逐层展开。参数是助手从实际页面取到的 CSS。
3. 中文嵌套菜单可省略 `--current`。模型命令传 `--open-menu "<模式按钮CSS>"`，思考命令依次传 `--open-menu "<模式按钮CSS>" --open-menu "<思考等级按钮CSS>"`。两个命令的 `--selected` 均指向目标选项本身。工具按需展开，核对名称后仅切换未选项；切换收起菜单时重新展开，读取 `aria-checked`。模型项可能显示「更深入的分析」和「4 Neon」两行。已选项也可用相同的菜单路径执行 `orca-verify`。
4. xHigh 可匹配 xHigh、Extra High、超高、极高或最高。对于 High / 高，适配器读取同一项的第二行或辅助说明，接受已知的 `Extra thorough`、`超级详尽` 或明确的最高等级说明。显式中档可显示「中 / 深度适中」。回执保留实际标签和说明；菜单顺序不能证明档位。
5. 检查目标会话、待发附件和输入框。执行 `orca-send --editor "<编辑框CSS>" --send-button "<发送按钮CSS>"`，嵌套菜单额外传 `--dismiss-menu "<收起菜单的模式按钮CSS>"`。工具要求五分钟内同页双项观察，先核验空草稿或与本轮逐字一致的草稿，再排他占用轮次。填入原文后按需重开菜单核对选中态，在收起菜单时复查按钮回显、草稿和页面。Quill 纯文本按段落还原空行，无法还原的嵌入内容会阻止提交。发送尝试中断后检查原页。
6. 在同一标签页确认本轮用户消息。新会话提交后 URL 可能变化，取当前完整地址执行 `orca-collect --user-message "<用户消息CSS>" --answer "<回答正文CSS>" --busy "<生成中控件CSS>" --done "<回复完成后操作CSS>" --timeout 90`。只收该用户消息之后、下一条用户消息之前的一条完整回答。超时继续对同一轮 collect。旧版 Medium 已发轮次可以直接 collect 或 receive。

在 Gemini 中文页，用户选择器可用 `user-query`，回答正文可用 `model-response message-content`。从原页确认停止按钮和该条回答的复制按钮选择器。两端轮次标记齐全的回答按原契约写入 `reply.md`。没有标记时，collector 对照 `dispatch.json` 校验请求散列，再匹配页面上的归一化用户全文；停止控件消失、对应回答的完成控件出现后，把正文、来源 URL、标签页、轮次和完成态保存在同轮 `raw-reply.json`。命令返回「已回收原文／待复核」及文件位置。应向用户报告实际内容，拒答时报告有效评审为零。已结束且标记有误或候选不唯一时当次返回原因；只有仍在生成或尚未出现完成证据时才需继续在原页读取。
