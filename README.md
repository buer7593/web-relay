# Web Relay · 网页模型接力

> 在 Codex、DSH 和 Antigravity 中，将工程任务交给网页端模型，再由本地助手审阅、实施和测试。

Web Relay 把指定源码和任务说明打包成可粘贴的提示词。你可以把它发给网页端 Gemini、Claude 或 ChatGPT，再把回复交回本地助手。内置的 `preview` 解析完整文件提案，便于对照原文件审阅。它也适用于把 Codex 的工作成果交给 Gemini 做独立审查。

## 安装

- 需要 Python 3.8 或更新版本。剪贴板支持 Windows 原生后端、macOS 自带工具及 Linux 的常见桌面剪贴板工具，也可以选装 `pyperclip`。
- 将 `skills/web-relay` 整个目录放到宿主可发现的技能目录，保留 `SKILL.md` 和 `scripts/` 的相对位置。
- Codex 可以用 `$web-relay`，Antigravity 可以用 `/web-relay`。在 DSH 中可以直接说「用网页 Gemini 接力」，并补充任务和允许打包的文件。

## 基本用法

**Gemini 独立评审**：直接告诉助手「用 Gemini 评审这两个文件」并给出文件及问题。助手在每个新轮次自动选择 4 Neon / xHigh。当前任务明确要求 Medium 时使用中档。助手回读网页实际选中值，核对完整原文，提交一次、收回意见并对照本地证据复核。本轮材料和回复保存在项目的 `.web-relay/reviews/<编号>/`。浏览器需要已登录并支持页面控制。详见[自动评审流程](skills/web-relay/SKILL.md#自动发送和回收)和 [Orca 浏览器适配](skills/web-relay/references/orca-review.md)。

**手动剪贴板接力**：

1. 在本地说明项目路径、任务和允许打包的文件。`pack` 会列出实际打包清单，把提示词写入剪贴板并尝试归档到目标项目的 `.web-relay/`。发送前检查正文和目录摘要，确认允许分享。
2. 优先在已登录的外部浏览器打开网页模型，粘贴并发送提示词，再复制完整回复。Codex 发起 Gemini 独立审查时，按本轮记录确认 Gemini 4 Neon 与目标思考等级。
3. 让本地助手使用 `preview` 查看回复，对照范围审阅文件提案，再按项目规则编辑和跑测试。`preview` 输出 JSON，包含文件提案、拒绝项、未闭合标签、状态及摘要。

从本仓库根目录运行以下命令，将路径、文件和任务替换为实际值。

```powershell
python -X utf8 skills/web-relay/scripts/gemini_relay.py pack --root '<项目根>' -f src/example.py -p '审查边界条件并给出修改建议'
python -X utf8 skills/web-relay/scripts/gemini_relay.py preview --root '<同一项目根>'
```

剪贴板不可用时，可从打包输出给出的归档位置读取提示词，或在打包时使用 `--out`。如果把回复保存为 UTF-8 文本，可在 `preview` 后追加 `--input '<回复文件>'`。

## 维护

- `skills/web-relay/SKILL.md` 定义三端的接力和审查规则。
- `skills/web-relay/scripts/gemini_relay.py` 负责打包、剪贴板、回复解析和自测。保留的 `catch` 会在确认后写文件，并可能执行回复中的 `<exec>` 命令。`relay` 是组合入口。技能流程使用 `pack` 和只读 `preview`。
- 改动脚本后运行剪贴板自测和轮次回归。加 `--browser` 会在 Orca 专属标签页上使用本机合成页面验证切档、提交与回收。提交前检查暂存清单，项目快照和接力归档应留在本地。

```powershell
python -X utf8 skills/web-relay/scripts/gemini_relay.py selftest
python -X utf8 tests/review_transport.py --browser
```

## 来源与许可

本仓库基于 [Big-mangoo/web-relay](https://github.com/Big-mangoo/web-relay) 的 [`8beb48d`](https://github.com/Big-mangoo/web-relay/tree/8beb48df70e98026e99dd4936321a231149a0c06) 提交维护。保留上游的接力标签和剪贴板能力，并记录本地增加的只读预览、文件范围过滤及 Gemini 审查规则。原版权声明和 MIT 许可见 [LICENSE](LICENSE)。
