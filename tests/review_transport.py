"""离线回归。加 --browser 用 Orca 的真实标签页在本机回环页面往返一次。"""
import argparse
import concurrent.futures
import functools
import html
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/web-relay/scripts"))
import gemini_review as review


def must_fail(fn, *args):
    try:
        fn(*args)
    except (ValueError, OSError):
        return
    raise AssertionError("操作应被拒绝")


def make_round(root, **options):
    return review.prepare(SimpleNamespace(root=root, files=["public.txt"], prompt="评审示例函数", **options))


def offline(root):
    result = make_round(root)
    folder = Path(result["request"]).parent
    page = "test:1"
    url = "https://gemini.google.com/app"
    rid = result["round"]
    request = (folder / "request.md").read_text(encoding="utf-8")
    assert "public.txt" in request and "private.txt" not in request
    assert result["intent"]["reasoning"] == "xHigh"
    assert review.intent(folder) == result["intent"]
    must_fail(review.reserve, folder, page, url, "4 Neon", "Medium")
    must_fail(review.reserve, folder, page, url, "4 Neon", "High")
    must_fail(review.reserve, folder, page, url, "Neon", "xHigh")
    assert not (folder / "dispatch.json").exists()
    assert review.matches("xHigh", "High", "Extra thorough")
    assert review.matches("xHigh", "High · Extra thorough")
    assert not review.matches("xHigh", "高", "未知说明", ["低", "中", "高"])
    must_fail(review.prepare, SimpleNamespace(root=root, files=[".env"], prompt="test"))
    must_fail(review.checked_url, "https://gemini.google.com.example/app")
    must_fail(review.round_dir, root, "../bad")
    def reserve_once(_):
        try:
            review.reserve(folder, page, url, "4 Neon", "High", "Highest thinking level")
            return True
        except FileExistsError:
            return False
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        assert list(pool.map(reserve_once, range(2))).count(True) == 1
    record = json.loads((folder / "dispatch.json").read_text(encoding="utf-8"))
    assert record["reasoning"] == "xHigh" and record["actual_reasoning"] == "High"
    bound = Path(make_round(root)["request"]).parent
    review.reserve(bound, page, url + "/first-chat", "4 Neon", "xHigh")
    with patch.object(review, "evaluate", side_effect=AssertionError("错会话不应读取网页")):
        must_fail(review.orca_collect, bound, SimpleNamespace(page=page, url=url + "/other-chat"))
        must_fail(review.orca_collect, folder, SimpleNamespace(page=page, url="https://gemini.google.com/u/2/app/first-chat"))
    answer = f"评审意见 {rid}\n约定空列表行为。\n评审结束 {rid}"
    for bad in (request, answer[:-1], answer.replace(rid, "old"), "由于程序代码的局限，我没法办到。", ""):
        must_fail(review.receive, folder, page, bad)
    must_fail(review.receive, folder, "wrong-page", answer)
    receipt = review.receive(folder, page, answer)
    assert review.receive(folder, page, answer) == receipt
    must_fail(review.receive, folder, page, answer.replace("约定", "其他"))
    assert Path(receipt["reply"]).read_text(encoding="utf-8") == answer
    medium = Path(make_round(root, reasoning="Medium")["request"]).parent
    must_fail(review.reserve, medium, page, url, "4 Neon", "xHigh")
    assert review.reserve(medium, page, url, "4 Neon", "中")["reasoning"] == "Medium"
    legacy = Path(make_round(root)["request"]).parent
    (legacy / "intent.json").unlink()
    assert review.intent(legacy)["reasoning"] == "xHigh"
    (legacy / "dispatch.json").write_text(json.dumps({"page": page, "url": url,
        "model": "Gemini 4 Neon", "reasoning": "Medium", "sha256": "old"}), encoding="utf-8")
    assert review.receive(legacy, page, answer.replace(rid, legacy.name))["round"] == legacy.name
    must_fail(review.reserve, legacy, page, url, "4 Neon", "xHigh")
    print("PASS: 默认意图、显式中档、宿主实际标签校验、旧版已发 Medium 回收、旧版未发默认 xHigh")


FIXTURE = """<!doctype html><meta charset=utf-8><link rel=icon href="data:,">
<button id=modelCurrent aria-haspopup=menu>Other</button>
<button id=model aria-pressed=false hidden>4 Neon</button>
<button id=levelCurrent aria-haspopup=menu>中</button>
<div id=levels hidden>
<button id=medium role=radio aria-checked=true>中</button>
<button id=xhigh role=radio aria-checked=false>xHigh</button>
<button id=high role=radio aria-checked=false>High</button>
</div>
<textarea id=editor></textarea><button id=send>发送</button><section></section>
<article></article><button id=done hidden>复制回答</button><button id=busy hidden>停止生成</button>
<script>
let calls=0;
const el = id => document.getElementById(id);
el('modelCurrent').onclick = () => el('model').hidden=false;
el('model').onclick = () => {
  el('modelCurrent').textContent='4 Neon'; el('model').setAttribute('aria-pressed','true');
  el('model').hidden=true;
};
el('levelCurrent').onclick = () => el('levels').hidden=false;
for (const option of el('levels').children) option.onclick = () => {
  for (const item of el('levels').children) item.setAttribute('aria-checked', String(item===option));
  el('levelCurrent').textContent=option.textContent; el('levels').hidden=true;
};
document.querySelector('#send').onclick=()=>{
  const id=document.querySelector('#editor').value.split('\u005cn')[0].split(' ').pop();
  document.querySelector('section').textContent='网页独立评审 '+id;
  document.querySelector('article').textContent='评审意见 '+id+'\\n'+(++calls)+' 次提交。\\n评审结束 '+id;
  document.querySelector('article').style.whiteSpace='pre-wrap';
  document.querySelector('#busy').hidden=false;
};
</script>"""


NESTED = """<!doctype html><meta charset=utf-8><link rel=icon href="data:,">
<button id=mode>Gemini Neon</button><div id=menu hidden>
<button id=neon role=menuitemradio aria-checked=true>更深入的分析<br>4 Neon</button>
<button id=sub>思考等级</button><div id=levels hidden>
<button role=menuitemradio aria-checked=true>低<br>快速、高效</button>
<button role=menuitemradio aria-checked=false>中<br>深度适中</button>
<button role=menuitemradio aria-checked=false>高<br>超级详尽</button>
</div></div>
<div id=editor class=ql-editor contenteditable=true><p><br></p></div>
<button id=send>发送</button><section></section><article style="white-space:pre-wrap"></article>
<button id=done hidden>复制回答</button><button id=busy hidden>停止生成</button>
<script>
const el = id => document.getElementById(id);
let selections=0, calls=0;
el('mode').onclick=()=>{el('menu').hidden=!el('menu').hidden; el('levels').hidden=true;};
el('sub').onclick=()=>{el('levels').hidden=!el('levels').hidden;};
for (const item of el('levels').children) item.onclick=()=>{
  selections++;
  for (const other of el('levels').children) other.setAttribute('aria-checked', String(other===item));
  el('mode').textContent='Neon '+item.innerText.split('\\n')[0];
  el('mode').click();
};
function stage(text) {
  el('editor').replaceChildren(...text.split('\\n').map(line=>{
    const p=document.createElement('p'); p.append(line || document.createElement('br')); return p;
  }));
}
el('send').onclick=()=>{
  const rid=el('editor').firstChild.textContent.split(' ').pop();
  if (!el('menu').hidden) throw Error('menu still open');
  calls++;
  document.querySelector('section').textContent='网页独立评审 '+rid;
  document.querySelector('article').textContent='评审意见 '+rid+'\\n中文夹具回答\\n评审结束 '+rid;
  el('done').hidden=false;
};
</script>"""


def nested_test(root, page, url):
    args = SimpleNamespace(page=page, url=url, editor="#editor", send_button="#send",
                           dismiss_menu="#mode", current=None, answer="article", user_message="section",
                           done="#done", busy="#busy", timeout=0)
    def js(code):
        return review.evaluate(page, url, code)
    for count, level, index, label, detail in ((1, "xHigh", 3, "高", "超级详尽"),
                                               (2, "Medium", 2, "中", "深度适中")):
        options = {} if level == "xHigh" else {"reasoning": level}
        folder = Path(make_round(root, **options)["request"]).parent
        args.setting, args.selected, args.open_menu = "model", "#neon", ["#mode"]
        model = review.select_orca(folder, args)
        assert (model["label"], model["detail"]) == ("4 Neon", "更深入的分析")
        args.setting, args.selected = "reasoning", f"#levels > :nth-child({index})"
        args.open_menu = ["#mode", "#sub"]
        actual = review.select_orca(folder, args)
        assert (actual["label"], actual["detail"]) == (label, detail)
        assert js("selections") == count
        # 重开或确认时不能再切换一次。退回收起态，验证预填草稿逐段还原。
        review.select_orca(folder, args)
        assert js("selections") == count
        js("el('mode').click(); true")
        request = (folder / "request.md").read_text(encoding="utf-8")
        js("stage(" + json.dumps(request + " ") + "); true")
        must_fail(review.orca_send, folder, args)
        assert not (folder / "dispatch.json").exists()
        js("stage(" + json.dumps(request) + "); true")
        review.orca_send(folder, args)
        must_fail(review.orca_send, folder, args)
        assert js("calls") == count and js("selections") == count
        reply = review.orca_collect(folder, args)
        assert "中文夹具回答" in Path(reply["reply"]).read_text(encoding="utf-8")
        print(f"PASS: 中文嵌套菜单 {level} = {label} / {detail}，切换一次、重开核验、精确段落、同轮收回")


def collector_cases(root, webroot):
    sections, cases = [], []
    for name in ("raw", "marked", "header_only", "foreign", "partial", "mixed", "busy",
                 "no_done", "other_done", "next_user", "two_users", "two_answers", "wrong_request"):
        folder = Path(make_round(root)["request"]).parent
        rid = folder.name
        body = (folder / "request.md").read_text(encoding="utf-8")
        if name == "wrong_request":
            body = body.replace("评审示例函数", "另一个问题")
        if name == "header_only":
            body = body.splitlines()[0]
        user = "<user-query><h5>你说…</h5>" + "".join(
            f"<p class='query-text-line'>{html.escape(line)}</p>" for line in body.splitlines()
        ) + "</user-query>"
        text = "由于程序代码的局限，我没法办到。"
        if name in ("marked", "foreign", "partial", "mixed"):
            tag = "a" * 32 if name == "foreign" else rid
            text = f"评审意见 {tag}\n具体意见。"
            if name == "mixed":
                text += "\n评审结束 " + "a" * 32
            if name != "partial":
                text += f"\n评审结束 {tag}"
        answer = f"<article>{html.escape(text)}</article>"
        done = "<button class=done>复制</button>"
        section = user + (user if name == "two_users" else "")
        section += "<user-query>下一轮</user-query>" if name == "next_user" else ""
        section += "<model-response>" + answer + (answer if name == "two_answers" else "")
        section += done if name not in ("no_done", "other_done") else ""
        section += "</model-response>"
        if name == "busy":
            section += "<button class=busy>停止回答</button>"
        if name == "other_done":
            section += "<model-response>" + done + "</model-response>"
        if name == "raw":
            section += "<user-query>后续问题</user-query><model-response><article>后续答案</article>" + done + "</model-response>"
            sections.append(f"<section id=changed>{user}<model-response><article>变化</article>{done}</model-response></section>")
        sections.append(f"<section id={name}>{section}</section>")
        cases.append((name, folder, text))
    (webroot / "collect.html").write_text(
        "<!doctype html><meta charset=utf-8><link rel=icon href='data:,'><style>user-query,model-response{display:block}article{white-space:pre-wrap}</style>"
        + "".join(sections), encoding="utf-8")
    return cases


def test_collector(cases, page, url):
    for name, folder, text in cases:
        def args(scope):
            return SimpleNamespace(page=page, url=url, user_message=f"#{scope} user-query",
                answer=f"#{scope} article", busy=f"#{scope} .busy", done=f"#{scope} .done", timeout=0)
        review.reserve(folder, page, url, "4 Neon", "xHigh")
        case = args(name)
        # 已确定结果即使有剩余时间也应立即返回。未完成的场景用零超时验证。
        if name not in ("busy", "no_done", "other_done"):
            case.timeout = 90
        with patch.object(review.time, "sleep", side_effect=AssertionError("多余的轮询")):
            if name not in ("raw", "marked"):
                must_fail(review.orca_collect, folder, case)
                assert not (folder / "reply.md").exists() and not (folder / "raw-reply.json").exists()
            else:
                receipt = review.orca_collect(folder, case)
                assert review.orca_collect(folder, case) == receipt
                if name == "marked":
                    assert Path(receipt["reply"]).read_text(encoding="utf-8") == text
                    assert not (folder / "raw-reply.json").exists()
                else:
                    evidence = Path(receipt["raw_reply"])
                    before = evidence.read_bytes()
                    raw = json.loads(before)
                    assert raw["text"] == text and raw["round"] == folder.name and raw["page"] == page
                    assert raw["url"] == url and raw["generation_stopped"] and raw["done_control_visible"]
                    assert raw["formal_review"] is False and not (folder / "reply.md").exists()
                    must_fail(review.orca_collect, folder, args("changed"))
                    case.page = "another-page"
                    must_fail(review.orca_collect, folder, case)
                    assert evidence.read_bytes() == before
        print("PASS: collector", name)


def browser_test(root, collect_only=False):
    # 服务根目录只暴露合成的测试页面，不包含项目或评审归档。
    webroot = root / "site"
    webroot.mkdir()
    (webroot / "index.html").write_text(FIXTURE, encoding="utf-8")
    (webroot / "nested.html").write_text(NESTED, encoding="utf-8")
    if collect_only:
        cases = collector_cases(root, webroot)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(webroot))
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}/index.html"
        cli = os.environ.get("ORCA_CLI_COMMAND") or "orca"
        def tab(*cmd):
            completed = subprocess.run([cli, "tab", *cmd, "--json"], capture_output=True,
                                       encoding="utf-8", check=True, timeout=60)
            data = json.loads(completed.stdout)
            assert data["ok"], data.get("error")
            return data["result"]
        page = None
        try:
            if collect_only:
                url = url.replace("/index.html", "/collect.html")
            page = tab("create", "--url", url)["browserPageId"]
            def local_only(address):
                if address != url:
                    raise ValueError("测试仅允许当前回环页面")
                return url
            with patch.object(review, "checked_url", local_only):
                if collect_only:
                    test_collector(cases, page, url)
                    return
                args = SimpleNamespace(page=page, url=url, editor="#editor", send_button="#send",
                                       user_message="section", answer="article", busy="#busy",
                                       done="#done", timeout=0)
                def js(expr):
                    return review.evaluate(page, url, expr)
                def open_menu(selector):
                    review.orca(page, url, "click", "--selector", selector)
                def choose(setting, selector, current):
                    args.setting, args.selected, args.current = setting, selector, current
                    return review.select_orca(folder, args)
                for level, selector, expected in (("xHigh", "#xhigh", "xHigh"), ("Medium", "#medium", "中")):
                    options = {} if level == "xHigh" else {"reasoning": level}
                    folder = Path(make_round(root, **options)["request"]).parent
                    assert js("({label:el('levelCurrent').textContent})")["label"] != expected
                    must_fail(review.orca_send, folder, args)
                    open_menu("#modelCurrent")
                    choose("model", "#model", "#modelCurrent")
                    open_menu("#levelCurrent")
                    must_fail(choose, "reasoning", "#high", "#levelCurrent")
                    if level == "xHigh":
                        args.setting, args.selected = "reasoning", "#medium"
                        must_fail(review.verify_orca, folder, args)
                        js("el('xhigh').onclickOriginal=el('xhigh').onclick; el('xhigh').onclick=()=>{}; true")
                        must_fail(choose, "reasoning", selector, "#levelCurrent")
                        assert js("calls") == 0 and not (folder/"dispatch.json").exists()
                        js("el('xhigh').onclick=el('xhigh').onclickOriginal; true")
                    observed = choose("reasoning", selector, "#levelCurrent")
                    assert observed["label"] == expected and observed["expected"] == level
                    if level == "xHigh":
                        open_menu("#levelCurrent")
                        must_fail(choose, "reasoning", "#high", "#levelCurrent")
                        must_fail(review.orca_send, folder, args)
                        assert not (folder / "reasoning.json").exists()
                        choose("reasoning", selector, "#levelCurrent")
                        js("el('levelCurrent').textContent='Medium'; true")
                        must_fail(review.orca_send, folder, args)
                        assert not (folder/"dispatch.json").exists()
                        js("el('levelCurrent').textContent='xHigh'; true")
                    initial = js("calls")
                    review.orca_send(folder, args)
                    must_fail(review.orca_send, folder, args)
                    assert js("calls") == initial + 1
                    must_fail(review.orca_collect, folder, args)
                    js("el('busy').hidden=true")
                    must_fail(review.orca_collect, folder, args)
                    js("setTimeout(()=>el('done').hidden=false, 1000); true")
                    args.timeout = 8
                    result = review.orca_collect(folder, args)
                    args.timeout = 0
                    assert str(initial + 1) + " 次提交" in Path(result["reply"]).read_text(encoding="utf-8")
                    assert review.orca_collect(folder, args) == result
                    print(f"PASS: {level}, UI={expected}, page={page}, calls={initial + 1}, 回收同轮完整回复")
                    js("el('editor').value=''; el('done').hidden=true; true")
                folder = Path(make_round(root)["request"]).parent
                args.setting, args.selected, args.current = "model", "#model", "#modelCurrent"
                open_menu("#modelCurrent")
                review.select_orca(folder, args)
                open_menu("#levelCurrent")
                js("el('high').setAttribute('aria-description','Highest thinking level'); true")
                assert choose("reasoning", "#high", "#levelCurrent")["detail"] == "Highest thinking level"
                # 填入草稿后模拟网页自行降档，最终点击必须失败，重试仍只能回收。
                js("el('editor').oninput=()=>el('levelCurrent').textContent='中'; true")
                must_fail(review.orca_send, folder, args)
                assert js("calls") == 2
                assert (folder / "dispatch.json").is_file()
                must_fail(review.orca_send, folder, args)
                print("PASS: 最高档别名需选项证据，填入后降档时零新增提交，发送锁保留")
                folder = Path(make_round(root)["request"]).parent
                js("el('editor').value=''; el('editor').oninput=()=>el('editor').value+=' '; true")
                open_menu("#modelCurrent")
                choose("model", "#model", "#modelCurrent")
                open_menu("#levelCurrent")
                choose("reasoning", "#xhigh", "#levelCurrent")
                must_fail(review.orca_send, folder, args)
                assert (folder / "dispatch.json").is_file() and js("calls") == 2
                print("PASS: 网页多出一个空格，草稿全文核验阻止提交")
                url = url.replace("/index.html", "/nested.html")
                tab("close", "--page", page)
                page = None
                page = tab("create", "--url", url)["browserPageId"]
                nested_test(root, page, url)
        finally:
            try:
                if page:
                    tab("close", "--page", page)
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--browser", action="store_true")
    ap.add_argument("--collector-browser", action="store_true", help="只读本机静态合成对话，不发送")
    options = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ("public.txt", "private.txt", ".env"):
            (root / name).write_text("fixture", encoding="utf-8")
        offline(root)
        print("PASS: 范围、去重、错轮、缺尾、重收与冲突")
        if options.browser:
            browser_test(root)
            print("PASS: Orca 实际浏览器回环发送、回收与重复提交保护")
        if options.collector_browser:
            browser_test(root, collect_only=True)
