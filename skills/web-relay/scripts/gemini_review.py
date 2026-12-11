"""网页独立评审的单轮交接。浏览器通过宿主工具操作，回复只归档。"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import gemini_relay as relay


MODEL = "Gemini 4 Neon"
DEFAULT_REASONING = "xHigh"
LEVELS = (DEFAULT_REASONING, "Medium")
LABELS = {
    MODEL: {"gemini 4 neon", "4 neon"},
    "Medium": {"medium", "中", "中等", "中(medium)", "中 (medium)", "balanced", "均衡",
               "medium · balanced", "中 · 均衡", "中等 · 均衡"},
    "xHigh": {"xhigh", "x-high", "extra high", "超高", "极高", "最高"},
}
HIGH_LABELS = {"high", "高", "高等", "high · extra thorough"}
LOW_LABELS = {"low", "低", "minimal", "最低", "low · fast"}
HIGHEST_DESCRIPTIONS = {"xhigh", "extra high", "highest thinking level",
                        "highest reasoning level", "最高思考等级", "最高推理等级",
                        "extra thorough", "超级详尽"}


def normalize(label):
    return " ".join(label.strip().casefold().replace("（", "(").replace("）", ")").split())


def matches(expected, label, detail="", available=()):
    value = normalize(label)
    if value in LABELS[expected]:
        return True
    if expected != "xHigh" or value not in HIGH_LABELS:
        return False
    if normalize(detail) not in HIGHEST_DESCRIPTIONS and not (value == "high · extra thorough" and not detail):
        return False
    if not available:
        return True
    # 完整菜单里每个可用项都须可识别，且只能有一个 High，更高的可用项会阻止映射。
    labels = [normalize(item) for item in available]
    return (sum(item in HIGH_LABELS for item in labels) == 1
            and all(item in LOW_LABELS | LABELS["Medium"] | HIGH_LABELS for item in labels))


def intent(folder):
    path = folder / "intent.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["model"] != MODEL or data["reasoning"] not in LEVELS:
            raise ValueError("轮次的模型或档位意图无效")
        return data
    # 旧版未发轮次没有用户档位选择；已发轮次仅从 dispatch.json 回收。
    return {"model": MODEL, "reasoning": DEFAULT_REASONING}


def checked_url(url):
    parts = urlsplit(url)
    if (parts.scheme, parts.netloc) != ("https", "gemini.google.com") or not re.fullmatch(
            r"/(?:u/[0-9]+/)?app(?:/[A-Za-z0-9_-]+)?/?", parts.path):
        raise ValueError("需要 Gemini 聊天页的实际 HTTPS 地址")
    return url


def round_dir(root, rid):
    root = Path(root).resolve(strict=True)
    if not re.fullmatch("[0-9a-f]{32}", rid):
        raise ValueError("评审编号无效")
    folder = root / relay.ARCHIVE_DIR / "reviews" / rid
    if folder.resolve() != folder:
        raise ValueError("归档路径包含重定向")
    return folder


def prepare(args):
    root = Path(args.root).resolve(strict=True)
    names = []
    for raw in args.files:
        p = Path(raw)
        p = p if p.is_absolute() else root / p
        rel = p.relative_to(root)
        if any(part in relay.SKIP_DIRS for part in rel.parts):
            raise ValueError("不打包归档、依赖或版本库元数据")
        target, reason = relay.safe_target(root, rel.as_posix())
        if reason or not target.is_file() or relay._is_sensitive(p):
            raise ValueError(f"未打包 {raw}：{reason or '需要明确指定可分享的文件'}")
        if any(part in relay.SKIP_DIRS for part in target.relative_to(root).parts):
            raise ValueError("目标指向归档、依赖或版本库元数据")
        names.append(str(p))
    entries, notes = relay.collect_files(names, root, 200_000, 40, False)
    if notes or len(entries) != len(set(names)):
        raise ValueError("文件未完整打包：" + "；".join(notes))
    rid = uuid.uuid4().hex
    folder = round_dir(root, rid)
    blocks = [f"网页独立评审 {rid}", args.prompt.strip()]
    blocks.extend(f"文件 {e['rel']}\n{e['text']}" for e in entries)
    blocks.append("请给出评审意见、依据和建议。首行原样写「评审意见 " + rid
                  + "」，末行原样写「评审结束 " + rid + "」，两行均不带引号。")
    level = getattr(args, "reasoning", DEFAULT_REASONING)
    if level not in LEVELS:
        raise ValueError("无效的思考档位")
    wanted = {"model": MODEL, "reasoning": level}
    folder.mkdir(parents=True, exist_ok=False)
    relay._atomic_write(folder / "intent.json", json.dumps(wanted, ensure_ascii=False))
    relay._atomic_write(folder / "request.md", "\n\n".join(blocks))
    return {"round": rid, "request": str(folder / "request.md"), "intent": wanted,
            "files": [e["rel"] for e in entries]}


def reserve(folder, page, url, model_label, reasoning_label, reasoning_detail="", available=()):
    checked_url(url)
    wanted = intent(folder)
    if not matches(MODEL, model_label) or not matches(wanted["reasoning"], reasoning_label,
                                                       reasoning_detail, available):
        raise ValueError("网页实际选中的模型或思考档位与本轮意图不一致")
    request = (folder / "request.md").read_text(encoding="utf-8")
    record = {"page": page, "url": url, **wanted, "actual_model": model_label,
              "actual_reasoning": reasoning_label, "reasoning_detail": reasoning_detail,
              "available_reasoning_options": list(available),
              "sha256": hashlib.sha256(request.encode()).hexdigest()}
    # 在任何可能的提交前独占本轮。中断后必须检查原会话，不能再次点击。
    with (folder / "dispatch.json").open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False)
    return record


def match_reply(text, rid):
    lines = text.strip().splitlines()
    return (len(lines) >= 3 and lines[0].strip() == f"评审意见 {rid}"
            and lines[-1].strip() == f"评审结束 {rid}"
            and bool("\n".join(lines[1:-1]).strip()))


def receive(folder, page, text):
    record = json.loads((folder / "dispatch.json").read_text(encoding="utf-8"))
    if record["page"] != page or not match_reply(text, folder.name):
        raise ValueError("标签页或回复首尾编号不匹配；保留待回收状态")
    dest = folder / "reply.md"
    publish_once(dest, text)
    return {"reply": str(dest), "round": folder.name}


def publish_once(dest, text):
    # 同目录临时文件 + 排他发布：并发重收既不截断也不覆盖旧意见。
    tmp = dest.parent / (uuid.uuid4().hex + ".tmp")
    try:
        relay._atomic_write(tmp, text)
        try:
            os.link(tmp, dest)
        except FileExistsError:
            if dest.read_bytes() != tmp.read_bytes():
                raise ValueError("本轮已有不同回复，需核对原会话")
    finally:
        tmp.unlink(missing_ok=True)


def orca(page, url, *command, stdin=None):
    cli = os.environ.get("ORCA_CLI_COMMAND") or "orca"
    result = subprocess.run([cli, *command, "--page", page, "--expect-url", url, "--json"],
                            input=stdin, capture_output=True, encoding="utf-8", timeout=45)
    data = json.loads(result.stdout)
    if result.returncode or not data.get("ok"):
        raise ValueError(f"Orca {command[0]} 失败：{data.get('error', {}).get('code', result.returncode)}")
    return data["result"]


def evaluate(page, url, expr):
    value = orca(page, url, "eval", "--expression", expr)["result"]
    return json.loads(value) if isinstance(value, str) else value


CONTROL_JS = r"""
    const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
        !el.closest('[hidden],[inert],[aria-hidden="true"]');
    const nodesFor = selector => [...document.querySelectorAll(selector)].filter(visible);
    const control = selector => {
        const nodes = nodesFor(selector);
        if (nodes.length !== 1) return null;
        const el = nodes[0];
        if (el.disabled || el.closest('[aria-disabled="true"]')) return null;
        if (el.querySelector('[role="menuitemradio"],[role="radio"],[role="option"]')) return null;
        const lines = (el.innerText || '').trim().split(/\r?\n/).map(s => s.trim()).filter(Boolean);
        if (lines.length > 2) return null;
        const modelLast = lines.length === 2 && /^(?:Gemini )?4 Neon$/i.test(lines[1]);
        const label = lines[modelLast ? 1 : 0] || (el.getAttribute('aria-label') || '').trim();
        const detail = (el.getAttribute('aria-description') ||
            (el.getAttribute('aria-describedby') || '').split(/\s+/).map(id =>
                document.getElementById(id)?.textContent.trim() || '').join(' ').trim() ||
            (lines.length === 2 ? lines[modelLast ? 0 : 1] : '')).trim();
        const states = ['aria-selected','aria-checked','aria-pressed']
            .map(attr => el.getAttribute(attr)).filter(value => value !== null);
        const selected = states.length ? states.every(value => value === 'true') :
            el.checked === true || el.selected === true;
        // 菜单收起后，只接受可见且以当前值命名的菜单按钮。
        const current = selected || (!states.length && el.matches('button,[role="button"]') &&
            ['true','menu','listbox','dialog','tree','grid'].includes(el.getAttribute('aria-haspopup')));
        return {label, detail, selected, current};
    };
"""


def control_state(args, selector):
    expr = "(() => {" + CONTROL_JS + "return control(" + json.dumps(selector) + ");})()"
    return evaluate(args.page, checked_url(args.url), expr)


def reveal(args, target, openers):
    """从外到内展开缺少的菜单。可见的错误选中态交给调用方拒绝。"""
    if not openers:
        return
    selectors = [*openers, target]
    expr = "(() => {" + CONTROL_JS + "return " + json.dumps(selectors) + ".map(s => nodesFor(s).length);})()"
    for _ in openers:
        counts = evaluate(args.page, checked_url(args.url), expr)
        if any(n > 1 for n in counts):
            raise ValueError("菜单控件不唯一")
        if counts[-1]:
            return
        index = next((i for i in reversed(range(len(openers))) if counts[i]), None)
        if index is None:
            raise ValueError("未找到可展开的菜单按钮")
        orca(args.page, args.url, "click", "--selector", openers[index])
        # 一个真实点击只负责展开一层。若页面未响应，不通过再次点击切换状态。
        if not evaluate(args.page, args.url, expr)[index + 1]:
            raise ValueError("点击后未出现指定的下一级菜单控件")


def begin_observation(folder, setting):
    if (folder / "dispatch.json").exists():
        raise ValueError("本轮已有发送记录，只能回收")
    (folder / (setting + ".json")).unlink(missing_ok=True)


def verify_orca(folder, args, *, current=None, option=None):
    setting = args.setting
    begin_observation(folder, setting)
    expected = intent(folder)[setting]
    selector = current or args.selected
    openers = getattr(args, "open_menu", None) or []
    reveal(args, selector, openers)
    state = control_state(args, selector)
    if not state or not state["current" if current else "selected"]:
        raise ValueError("未读到唯一可见的当前选项或已选状态")
    detail = state["detail"]
    if option and state["label"] == option["label"] and not detail:
        detail = option["detail"]
    if not matches(expected, state["label"], detail):
        raise ValueError("网页选中标签与轮次意图不符")
    evidence = {"page": args.page, "url": args.url, "expected": expected, "selector": selector,
                "label": state["label"], "detail": detail, "current_detail": state["detail"],
                "open_menu": openers, "time": time.time()}
    relay._atomic_write(folder / (setting + ".json"), json.dumps(evidence, ensure_ascii=False))
    return evidence


def select_orca(folder, args):
    begin_observation(folder, args.setting)
    url = checked_url(args.url)
    reveal(args, args.selected, getattr(args, "open_menu", None) or [])
    option = control_state(args, args.selected)
    if not option or not matches(intent(folder)[args.setting], option["label"], option["detail"]):
        raise ValueError("目标选项缺失、名称不符或缺少最高档证据")
    if not option["selected"]:
        orca(args.page, url, "click", "--selector", args.selected)
    return verify_orca(folder, args, current=args.current, option=option)


def orca_send(folder, args):
    url = checked_url(args.url)
    if (folder / "dispatch.json").exists():
        raise ValueError("本轮已有发送记录，只能回收")
    wanted = intent(folder)
    settings = {}
    for setting in ("model", "reasoning"):
        evidence = json.loads((folder / (setting + ".json")).read_text(encoding="utf-8"))
        if (evidence["page"] != args.page or evidence["url"] != url
                or evidence.get("expected") != wanted[setting]
                or not matches(wanted[setting], evidence["label"], evidence.get("detail", ""))
                or not 0 <= time.time() - evidence["time"] <= 300):
            raise ValueError("请在此页重新读取模型和思考档位")
        settings[setting] = evidence
    def reveal_settings():
        for item in settings.values():
            reveal(args, item["selector"], item.get("open_menu", []))

    reveal_settings()
    guard = CONTROL_JS + """
        const settingsMatch = () => observed.every(e => {
            const s = control(e.selector);
            return s && s.current && s.label === e.label && s.detail === e.current_detail;
        });
    """ + "const observed = " + json.dumps(list(settings.values())) + ";"
    editor, button = map(json.dumps, (args.editor, args.send_button))
    read = r"""
        const read = el => {
            // Quill 的空段是 <p><br></p>，innerText 会把段落间的显示间距也读成换行。
            if (!el.matches('.ql-editor[contenteditable=true]'))
                return (el.value ?? el.innerText).replace(/\r\n?/g,'\n');
            const lines = [];
            for (const p of el.childNodes) {
                if (p.nodeName !== 'P') return null;
                if (p.childNodes.length === 1 && p.firstChild.nodeName === 'BR') lines.push('');
                else if ([...p.childNodes].every(n => n.nodeType === Node.TEXT_NODE)) lines.push(p.textContent);
                else return null;
            }
            return lines.join('\n');
        };
    """
    request = (folder / "request.md").read_text(encoding="utf-8")
    expected_hash = hashlib.sha256(request.encode()).hexdigest()
    digest = """const digest = async text => Array.from(new Uint8Array(await crypto.subtle.digest(
        'SHA-256', new TextEncoder().encode(text))), n => n.toString(16).padStart(2,'0')).join('');"""
    preflight = f"""(async () => {{
        {read}
        {guard}
        {digest}
        const editors = nodesFor({editor});
        if (!settingsMatch() || editors.length !== 1) return {{ready:false}};
        const draft = read(editors[0]);
        return {{empty:draft === '', ready:draft !== null &&
            (draft === '' || await digest(draft) === '{expected_hash}')}};
    }})()"""
    state = evaluate(args.page, url, preflight)
    if not state["ready"]:
        raise ValueError("当前档位已变化、输入框不唯一或有草稿")
    dismiss = getattr(args, "dismiss_menu", None)
    if dismiss and state["empty"]:
        orca(args.page, url, "click", "--selector", dismiss)
    record = reserve(folder, args.page, url, settings["model"]["label"],
                     settings["reasoning"]["label"], settings["reasoning"]["detail"])
    if state["empty"]:
        orca(args.page, url, "fill", "--selector", args.editor, "--value-stdin", stdin=request)
    reveal_settings()
    # 散列核对完整草稿，随后在同一页任务内再核对节点、内容并只点击一次。
    submit = f"""(async () => {{
        {read}
        {guard}
        {digest}
        const editors = nodesFor({editor});
        const buttons = nodesFor({button});
        if (editors.length !== 1 || buttons.length !== 1) return {{clicked:false}};
        const el = editors[0], send = buttons[0], draft = read(el);
        if (draft === null || await digest(draft) !== '{record["sha256"]}' || !settingsMatch())
            return {{clicked:false}};
        // 选中态与草稿在同一个任务内核验。收起菜单只点击本页显式指定的触发器。
        const dismiss = {json.dumps(dismiss)};
        if (dismiss) {{
            const targets = nodesFor(dismiss);
            if (targets.length !== 1 || targets[0] === send) return {{clicked:false}};
            const trigger = targets[0];
            const caption = t => JSON.stringify([t.innerText, t.getAttribute('aria-label')]);
            const before = caption(trigger);
            trigger.click();
            const after = nodesFor(dismiss);
            if (after.length !== 1 || caption(after[0]) !== before) return {{clicked:false}};
        }}
        if (read(el) !== draft || !visible(el) || !el.isConnected || !send.isConnected ||
            !visible(send) || send.disabled || send.getAttribute('aria-disabled') === 'true' ||
            location.href !== {json.dumps(url)}) return {{clicked:false}};
        send.click(); return {{clicked:true}};
    }})()"""
    if not evaluate(args.page, url, submit)["clicked"]:
        raise ValueError("草稿或发送按钮未通过核验，请检查原页")
    return {"round": folder.name, "status": "等待网页回复"}


def orca_collect(folder, args):
    record = json.loads((folder / "dispatch.json").read_text(encoding="utf-8"))
    if args.page != record["page"]:
        raise ValueError("请使用发起本轮的标签页")
    url = checked_url(args.url)
    start = urlsplit(checked_url(record["url"]))
    current = urlsplit(url)
    # 首次发送可从空白 app 进入该账户的具体聊天。已绑定的聊天不能切换。
    if current != start and not (
        start.path.rstrip("/").endswith("/app")
        and current.path.rstrip("/").rsplit("/", 1)[0] == start.path.rstrip("/")
        and (current.query, current.fragment) == (start.query, start.fragment)
    ):
        raise ValueError("当前地址与已发送的会话不符")
    request = (folder / "request.md").read_text(encoding="utf-8")
    if hashlib.sha256(request.encode()).hexdigest() != record["sha256"]:
        raise ValueError("归档请求与发送时的散列不符")
    normalized = re.sub(r"[ \t\r\n]+", " ", request).strip(" ")
    request_hash = hashlib.sha256(normalized.encode()).hexdigest()
    raw_path = folder / "raw-reply.json"
    if raw_path.exists() and json.loads(raw_path.read_text(encoding="utf-8"))["url"] != url:
        raise ValueError("当前地址与原文回收记录不符")
    expr = rf"""(async () => {{
        const visible = sel => Array.from(document.querySelectorAll(sel)).filter(el =>
            el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
            !el.closest('[hidden],[inert],[aria-hidden="true"]'));
        const follows = (a,b) => !!(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
        const users = visible({json.dumps(args.user_message)});
        const header = '网页独立评审 {folder.name}';
        const matched = [];
        for (const el of users) {{
            const lines = el.querySelectorAll('.query-text-line');
            const body = lines.length ? Array.from(lines, p => p.innerText).join('\n') : el.innerText;
            const normalized = body.replace(/[ \t\r\n]+/g, ' ').replace(/^ +| +$/g, '');
            if (normalized === header || normalized.startsWith(header + ' ')) matched.push([el, normalized]);
        }}
        if (matched.length > 1) return {{error:'本轮用户消息不唯一'}};
        if (!matched.length) return {{pending:'未找到本轮用户消息'}};
        const [user, body] = matched[0], next = users[users.indexOf(user)+1];
        if (visible({json.dumps(args.busy)}).length) return {{pending:'网页仍在生成'}};
        const inTurn = el => !user.contains(el) && follows(user,el) && (!next || follows(el,next));
        const answers = visible({json.dumps(args.answer)}).filter(inTurn);
        if (answers.length > 1) return {{error:'本轮存在多条可见回答'}};
        if (!answers.length) return next ? {{error:'本轮已结束且没有可见回答'}} : {{pending:'等待回答'}};
        const answer = answers[0];
        const owner = answer.closest('model-response');
        const done = visible({json.dumps(args.done)}).some(el => inTurn(el) && follows(answer,el)
            && el.closest('model-response') === owner);
        if (!done) return {{pending:'未见本轮回答的完成控件'}};
        const text = answer.innerText;
        if (!text.trim()) return {{error:'本轮已结束但回答为空'}};
        const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(body));
        const hash = Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('');
        return {{text, hash, headerOnly:body === header}};
    }})()"""
    deadline = time.monotonic() + args.timeout
    while True:
        state = evaluate(args.page, url, expr)
        if "error" in state:
            raise ValueError(state["error"])
        if "text" in state:
            break
        if time.monotonic() >= deadline:
            raise ValueError(state["pending"] + "；可重新 collect，无须重发")
        time.sleep(2)
    text = state["text"]
    marked = match_reply(text, folder.name)
    if state["hash"] != request_hash and not (marked and state["headerOnly"]):
        raise ValueError("网页用户消息与本轮发送原文不匹配")
    marker_lines = [line for line in text.splitlines()
                    if re.match(r"^\s*(?:评审意见|评审结束)(?:\s+[0-9a-fA-F]|\s*$)", line)]
    if marked:
        if len(marker_lines) != 2:
            raise ValueError("回复内包含额外轮次标记，请复核原页")
        return {**receive(folder, args.page, text.strip()), "status": "已回收带标记回复／内容待复核"}
    if marker_lines:
        raise ValueError("已结束的回复含不完整或非本轮标记，请复核原页")
    raw = {"status": "已回收原文／待复核", "formal_review": False, "round": folder.name,
           "source": "orca-collect", "page": args.page, "url": url,
           "request_sha256": record["sha256"], "matched_normalized_sha256": state["hash"],
           "generation_stopped": True, "done_control_visible": True, "text": text}
    publish_once(raw_path, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
    return {"status": raw["status"], "formal_review": False, "round": folder.name,
            "raw_reply": str(raw_path)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    for mode in ("prepare", "reserve", "receive", "orca-select", "orca-verify", "orca-send", "orca-collect"):
        p = modes.add_parser(mode)
        p.add_argument("--root", required=True)
        if mode == "prepare":
            p.add_argument("--reasoning", choices=LEVELS, default=DEFAULT_REASONING,
                           help="本轮默认 xHigh，仅当前任务明确指定时使用 Medium")
            p.add_argument("-f", "--files", nargs="*", default=[])
            p.add_argument("-p", "--prompt", required=True)
            continue
        p.add_argument("--round", required=True)
        p.add_argument("--page", required=True)
        if mode != "receive":
            p.add_argument("--url", required=True)
        if mode in ("orca-select", "orca-verify"):
            p.add_argument("--setting", choices=("model", "reasoning"), required=True)
            p.add_argument("--selected", required=True)
            p.add_argument("--open-menu", action="append", help="选项隐藏时依次展开的菜单按钮 CSS，可重复")
        if mode == "orca-select":
            p.add_argument("--current", help="选择后显示当前值的菜单按钮或已选控件 CSS")
        if mode == "reserve":
            p.add_argument("--model", required=True, help="宿主回读的实际模型标签")
            p.add_argument("--reasoning", required=True, help="宿主回读的实际档位标签")
            p.add_argument("--reasoning-detail", default="", help="该选项本身的最高档说明原文")
        if mode == "orca-send":
            p.add_argument("--editor", required=True)
            p.add_argument("--send-button", required=True)
            p.add_argument("--dismiss-menu", help="嵌套菜单复核完毕后用于收起菜单的按钮 CSS")
        if mode == "orca-collect":
            p.add_argument("--answer", required=True)
            p.add_argument("--user-message", required=True)
            p.add_argument("--done", required=True, help="该轮回答完成后才出现的操作控件 CSS")
            p.add_argument("--busy", required=True, help="生成中或停止生成控件 CSS")
            p.add_argument("--timeout", type=int, default=90)
        if mode == "receive":
            p.add_argument("--input", help="完整回复的 UTF-8 文件；省略时读标准输入")
    args = cli.parse_args()
    if args.mode == "prepare":
        return prepare(args)
    folder = round_dir(args.root, args.round)
    if args.mode == "reserve":
        return reserve(folder, args.page, args.url, args.model, args.reasoning, args.reasoning_detail)
    if args.mode == "orca-select":
        return select_orca(folder, args)
    if args.mode == "orca-verify":
        return verify_orca(folder, args)
    if args.mode == "orca-send":
        return orca_send(folder, args)
    if args.mode == "orca-collect":
        return orca_collect(folder, args)
    text = Path(args.input).read_text(encoding="utf-8-sig") if args.input else sys.stdin.read()
    return receive(folder, args.page, text)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit("网页评审：" + str(exc))
