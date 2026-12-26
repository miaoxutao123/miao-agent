"""Project knowledge, viewed and indexed explicitly by its owner."""
from uuid import uuid4

from rich.text import Text
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, SelectionList, Static, TextArea

from .clients import CLOUD_EMBED_MODEL,CLOUD_EMBED_HOSTS
from .knowledge_b7 import document_items
from .tui_views import Details, GOLD, GRAY, MINT, Picker, dump, plain
from .variables import detect
from .vector_input import MAX_MEDIA

KINDS = {"image":"图片", "text":"文本", "audio":"音频", "video":"视频"}
SCOPE = ("model", "version", "space", "dimensions")


class Document(ModalScreen):
    BINDINGS = [("escape","dismiss","返回"), ("ctrl+s","review","核对")]
    DEFAULT_CSS = "Document TextArea { height: 1fr; }"

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("添加长文  ·  相同 ID 会更新所选模型空间中的来源", classes="heading")
            yield Input(placeholder="标题，仅保存在本机", id="kb-title")
            yield Input(value="note-" + uuid4().hex[:12], id="kb-id")
            yield TextArea(id="kb-body", placeholder="粘贴正文，最多 256K 字符。请勿包含密钥。")
            yield Button("Ctrl+S  核对范围", compact=True, id="kb-next", classes="accent")

    def on_button_pressed(self, event):
        event.stop()
        self.action_review()

    def action_review(self):
        data = {"action":"index_document", "id":self.query_one("#kb-id", Input).value.strip(),
                "title":self.query_one("#kb-title", Input).value.strip(),
                "text":self.query_one("#kb-body", TextArea).text}
        try:
            count = len(document_items(data))
        except ValueError:
            self.notify("请检查标题、ID、篇幅和正文。ID 请使用英文字母、数字或 . _ : -。", severity="warning")
            return
        if detect(data["text"]) or detect(data["title"]):
            self.notify("发现疑似凭据，请先移除。", severity="warning")
            return
        self.dismiss((data, count))


class Query(ModalScreen):
    BINDINGS = [("escape","dismiss","返回")]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("跨模态检索  ·  请勿输入密钥", classes="heading")
            yield Input(placeholder="描述想找的内容并按 Enter", id="kb-query")

    def on_input_submitted(self, event):
        text = event.value.strip()
        if not text or len(text)>8192 or detect(text) or "{{secret:" in text:
            self.notify("请填写不含凭据的检索词，最多 8192 个字符。", severity="warning")
            return
        self.dismiss(text)


def _asset_label(row):
    return f"{row['mime']}  ·  {row['size']:,} 字节  ·  {row['id'][6:22]}"


class Assets(ModalScreen):
    BINDINGS = [("escape","dismiss","返回"), ("ctrl+s","review","核对")]
    DEFAULT_CSS = "Assets SelectionList { height: 1fr; }"

    def __init__(self, rows):
        super().__init__()
        self.rows = rows

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("索引素材  ·  空格选择 1 至 8 项，合计最多 8 MiB", classes="heading")
            yield SelectionList(*[(Text(plain(_asset_label(a))),a["id"]) for a in self.rows], id="kb-assets")
            yield Button("Ctrl+S  核对范围", compact=True, id="kb-next", classes="accent")

    def on_button_pressed(self, event):
        event.stop()
        self.action_review()

    def action_review(self):
        ids = self.query_one(SelectionList).selected
        chosen = [a for a in self.rows if a["id"] in ids]
        if not 1 <= len(chosen) <= 8 or sum(a["size"] for a in chosen)>MAX_MEDIA:
            self.notify("请选择 1 至 8 项素材，合计最多 8 MiB。", severity="warning")
            return
        self.dismiss(chosen)


def _excerpt(item):
    source = item["source"]
    text = Text(plain(item["source_id"]), MINT)
    if source["kind"] == "document":
        text.append(plain(f"  ·  {source['title']}  ·  第 {source['page']} 页  ·  第 {source['index']} 段"), MINT)
    if source.get("asset_id"):
        text.append("\n" + plain(source["asset_id"]), GRAY)
    if source.get("branch"):
        text.append(plain(f"\n会话 {source['doc']}  ·  分支 {source['branch']}  ·  #{source['index']}"), GRAY)
    if item["metadata"]:
        text.append("\n" + dump(item["metadata"]), GRAY)
    if "score" in item:
        text.append(f"\n相似度 {item['cosine']:.4f}  ·  综合 {item['score']:.4f}", GOLD)
        if "rerank_score" in item:
            text.append(f"  ·  重排 {item['rerank_score']:.4f}", GOLD)
    return text.append("\n" + plain(item["text"] or "无文字说明") + "\n\n")


async def _read(app, scope, offset=0):
    while page := await app.request("vectors",dict(action="read_source", offset=offset,limit=8,**scope)):
        if not page["items"]:
            app.notify("来源已变更，请刷新列表。")
            return
        body = Text()
        for item in page["items"]:
            body.append_text(_excerpt(item))
        more = offset + 8 < page["total"]
        if not await app.push_screen_wait(Details(f"本地片段  ·  共 {page['total']} 条", body,
                                                  confirm="下一页" if more else None)):
            return
        offset += 8


async def _sources(app):
    offset = 0
    while page := await app.request("vectors",dict(action="sources",offset=offset,limit=20)):
        rows = [(f"{r['title']}  ·  {r['entries']} 条  ·  {r['model']} / {r['version']}\n  {r['source_id']}", r)
                for r in page["sources"]]
        if not rows and not offset:
            app.notify("本项目还没有向量来源。")
            return
        if offset:
            rows.append(("上一页", -20))
        if offset+20 < page["total"]:
            rows.append(("下一页", 20))
        row = await app.push_screen_wait(Picker(f"本地来源  ·  {page['total']} 项", rows))
        if not row:
            return
        if isinstance(row,int):
            offset += row
            continue
        scope = {k:row[k] for k in (*SCOPE, "source_id")}
        choice = await app.push_screen_wait(Picker("管理来源", [("回看已索引片段","read"),("移除此空间的索引","delete")]))
        if choice == "read":
            await _read(app,scope)
        if choice == "delete":
            body = Text(plain(row["title"]) + "\n" + dump(scope) + "\n", GOLD)
            body.append(f"将移除 {row['entries']} 条索引，保留原文件和已导入会话。")
            if await app.push_screen_wait(Details("核对移除范围",body,confirm="移除索引")):
                result = await app.request("vectors",dict(action="delete_source",**scope))
                if result:
                    app.notify(f"已移除 {result['deleted']} 条索引。")


async def _model(app, kinds):
    info = await app.request("model-capabilities")
    if not info:
        return
    ops = info["operations"]
    models = ops["embedding"]["models"]
    labels = {"embed-local":"本机嵌入", "embed-google":"云端嵌入  ·  Google 官方  ·  需逐次确认", CLOUD_EMBED_MODEL:"云端嵌入  ·  pie-xian  ·  需逐次确认"}
    rows = [(f"{label}  /  {key}",key) for key,label in labels.items() if kinds <= set(models.get(key,[]))]
    if not rows:
        app.notify("没有支持该输入的嵌入模型，请检查向量服务配置。",severity="warning")
        return
    selected = await app.push_screen_wait(Picker("选择本次嵌入模型",rows))
    if selected:
        return selected, "rerank-local" in ops["rerank"]["models"]


async def _operate(app, task):
    search = task.startswith("search")
    if task == "document":
        picked = await app.push_screen_wait(Document())
        if not picked:
            return
        data,count = picked
        kinds = {"text"}
        summary = (f"文档 {data['title']}  ·  {data['id']}\n共 {len(data['text']):,} 字符，拆为 {count} 段。"
                   "\n同空间相同 ID 的旧索引将被替换。")
    elif task == "search":
        query = await app.push_screen_wait(Query())
        if not query:
            return
        data,kinds,summary = dict(action="search",query=query), {"text"}, "查询词\n" + query
    else:
        media = await app.request("media")
        if not media:
            return
        assets = [a for a in media["assets"] if a["mime"] in {"image/png","image/jpeg","video/mp4","audio/wav"}]
        if not assets:
            app.notify("请先在媒体工作台添加图片、音频或视频。")
            return
        if search:
            row = await app.push_screen_wait(Picker("选择一项查询素材",[(_asset_label(r),r) for r in assets]))
            if not row:
                return
            chosen = [row]
            data = dict(action="search",query={"asset_id":row["id"]})
        else:
            chosen = await app.push_screen_wait(Assets(assets))
            if not chosen:
                return
            data = dict(action="index_assets",asset_ids=[a["id"] for a in chosen])
        kinds = {a["mime"].split("/")[0] for a in chosen}
        summary = "\n".join(f"{a['mime']}  ·  {a['size']:,} 字节\n{a['id']}" for a in chosen)
    selected = await _model(app,kinds)
    if not selected:
        return
    model, can_rank = selected
    data["model"] = model
    if search:
        options = [("全部来源  ·  混合检索","all")]
        if can_rank and kinds == {"text"}:
            options.append(("全部来源  ·  本机重排文字结果","rank"))
        options += [(label+"结果", k) for k,label in KINDS.items()]
        kind = await app.push_screen_wait(Picker("筛选结果",options))
        if not kind:
            return
        if kind in KINDS:
            data["modalities"] = [kind]
        if kind == "rank":
            data["rerank"] = True
    cloud = model in CLOUD_EMBED_HOSTS
    if cloud or not search:
        scope = Text(f"外发至 {CLOUD_EMBED_HOSTS[model]}  ·  gemini-embedding-2  ·  可能计费\n" if cloud
                     else "仅在本机建立索引\n", GOLD if cloud else MINT)
        if cloud:
            scope.append("本次会发送所选正文或查询内容。媒体按原文件提交，请核对隐私。\n\n")
        scope.append(plain(summary))
        if not await app.push_screen_wait(Details("核对本次范围",scope,confirm="仅允许本次外发" if cloud else "建立索引")):
            return
        if cloud:
            data["allow_cloud"] = True
    result = await app.request("vectors",data)
    if not result:
        return
    if not search:
        app.notify(f"已索引 {result['indexed']} 条  ·  新计算 {result['embedded']}  ·  复用 {result['reused']}")
        return
    if not result["hits"]:
        app.notify("此模型空间没有匹配结果。")
        return
    rows = [(f"{hit['score']:.3f}  ·  {hit['source'].get('title') or hit['source_id']}\n  "
             + (hit["text"][:100] or "、".join(KINDS[k] for k in hit["modalities"])),hit) for hit in result["hits"]]
    while hit := await app.push_screen_wait(Picker("检索结果  ·  选择查看来源",rows)):
        if await app.push_screen_wait(Details("来源和匹配依据", _excerpt(hit),confirm="从头回看")):
            await _read(app, {k:result[k] for k in SCOPE} | {"source_id":hit["source_id"]})


async def knowledge(app):
    choices = [("浏览来源  ·  本地回看和移除","sources"),("文本检索","search"),
               ("以图片、音频或视频检索","search_asset"), ("添加长文  ·  自动分段","document"),
               ("索引媒体工作台素材","assets")]
    while task := await app.push_screen_wait(Picker("多模态知识库  ·  资料与检索",choices)):
        if task == "sources":
            await _sources(app)
        else:
            await _operate(app,task)
