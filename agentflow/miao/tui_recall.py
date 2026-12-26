"""Owner-only project memory and citation inspector."""
import json

from rich.text import Text
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Static, TextArea

from .recall_b8 import candidate, safe
from .tui_views import Details, GOLD, GRAY, MINT, Picker, plain


ORIGIN={"transfer":"跨项目迁入","workflow_recovery":"跨应用修复","workflow_verified":"跨应用核验",
        "owner":"手动提议","chat":"用户原话","plugin":"插件建议","merge":"用户合并",
        "success":"成功经验","correction":"用户纠正","verified":"全量测试回执","recovery":"修复后验证",
        "plugin_success":"插件经验","plugin_correction":"插件纠正"}
OPTIONS={"enabled":"在本机单人问答中使用已确认记忆",
         "knowledge":"同时查找本机知识库的文字片段",
         "suggest":"从明确的用户偏好和记忆要求生成待核对建议"}


def citation(row):
    title=row["key"]
    if row.get("label"):
        title="["+row["label"]+"]  "+title
    if row.get("revision"):
        title+=f"  ·  v{row['revision']}"
    if row.get("page"):
        title+=f"  ·  第 {row['page']} 页"
    if row.get("index"):
        title+=f"  ·  第 {row['index']} 段"
    if row.get("session"):
        title+="  ·  会话 "+row["session"]
    return plain(title)


def source_note(receipt):
    if receipt.get("sources"):
        refs="\n".join(citation(r) for r in receipt["sources"])
        return Text("\n依据  ·  Ctrl+P → 项目记忆 → 本轮依据\n"+refs+"\n", GRAY)
    if receipt.get("reason")=="candidate":
        return Text("\n记忆建议需核对  ·  Ctrl+P → 项目记忆\n",GOLD)
    return Text("\n上下文预算不足，本轮未附记忆摘录。\n",GRAY)


def details(item):
    text=Text(citation(item)+"\n",MINT)
    text.append(ORIGIN.get(item.get("origin"),"知识库片段")+"  ·  "+plain(item["sha256"][:16])+"\n",GRAY)
    if "uses" in item:
        text.append(f"已引用 {item['uses']} 次  ·  有用 {item['helpful']}  ·  有误 {item['wrong']}  ·  "
                    f"反馈评分 {item['confidence']:.2f}  ·  {'已置顶' if item['pinned'] else '未置顶'}\n", GRAY)
        if item["wrong"]:
            text.append("有错误反馈，已暂停召回。可在原引用处撤回反馈或确认更正。\n",GOLD)
    if item.get("restored_from"):
        text.append(f"恢复自版本 {item['restored_from']}\n", GRAY)
    if item.get("run_id"):
        text.append("来源运行  "+plain(item["run_id"])+"\n",GRAY)
    if item.get("source_id"):
        text.append(plain(item["source_id"]+"  ·  "+item["model"]+" / "+item["version"])+"\n",GRAY)
    if item.get("aliases"):
        text.append("同义名称  "+plain("、".join(item["aliases"]))+"\n",GRAY)
    if item.get("transfer_sha256"):
        text.append("迁移包  "+plain(item["transfer_sha256"])+"\n",GRAY)
    if proof:=item.get("evidence"):
        text.append(plain(f"工作流  {proof['id']}  ·  {proof['tool']}  ·  {proof['code'] or '首次成功'}"
                          f"  →  {proof['verify']}\n回执  {proof['sha256']}\n"),GRAY)
    if item.get("conflict"):
        text.append("\n有同名记忆，采用后会替换当前版本\n",GOLD)
        text.append(plain(item["previous_text"])+"\n").append("\n待核对内容\n",MINT)
    text.append("\n"+plain(item["text"])+"\n")
    return text


class Settings(ModalScreen):
    BINDINGS=[("escape","dismiss","返回"),("ctrl+s","save","保存")]

    def __init__(self,data):
        super().__init__()
        self.data=data

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("项目记忆  ·  本机设置",classes="heading")
            for key,title in OPTIONS.items():
                yield Checkbox(title,self.data[key],id="recall-"+key)
            yield Static("关闭主开关后停止自动使用和生成建议。原资料保留，可手动试查。命中引用时不使用工具。")
            yield Button("Ctrl+S  保存设置",id="recall-save",classes="accent",compact=True)

    def action_save(self):
        self.dismiss(dict(action="configure",**{k:self.query_one("#recall-"+k,Checkbox).value for k in OPTIONS}))

    def on_button_pressed(self,event):
        event.stop()
        self.action_save()


class Proposal(ModalScreen):
    BINDINGS=[("escape","dismiss","返回"),("ctrl+s","save","提议")]
    DEFAULT_CSS="Proposal TextArea { height: 1fr; }"

    def __init__(self,item=None,*,heading="新增待核对建议",fixed=False):
        super().__init__()
        self.item=item or {}
        self.heading=heading
        self.fixed=fixed

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(self.heading+"  ·  不要填写凭据",classes="heading")
            yield Input(value=self.item.get("key",""),placeholder="名称，最多 100 字符",id="recall-key",
                        disabled=self.fixed)
            yield TextArea(self.item.get("text",""),placeholder="正文，最多 2048 字节",id="recall-text")
            yield Button("Ctrl+S  核对" if self.fixed else "Ctrl+S  加入候选",id="recall-save",classes="accent",compact=True)

    def action_save(self):
        try:
            key,body=candidate(self.query_one("#recall-key",Input).value,self.query_one("#recall-text",TextArea).text)
        except ValueError:
            self.notify("请检查名称和正文长度，并移除敏感内容。",severity="warning")
            return
        self.dismiss(dict(action="propose",key=key,text=body))

    def on_button_pressed(self,event):
        event.stop()
        self.action_save()


class Preview(ModalScreen):
    BINDINGS=[("escape","dismiss","返回")]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("试查项目记忆  ·  不写入对话",classes="heading")
            yield Input(placeholder="输入一个问题并按 Enter，不要填写凭据。",id="recall-query")

    def on_input_submitted(self,event):
        query=event.value.strip()
        if not query or len(query)>4096 or not safe(query):
            self.notify("请填写不含凭据的问题，最多 4096 字符。",severity="warning")
            return
        self.dismiss(query)


class TransferText(ModalScreen):
    BINDINGS=[("escape","dismiss","返回"),("ctrl+s","save","核对")]
    DEFAULT_CSS="TransferText TextArea {height:1fr;}"

    def __init__(self,title,value="",*,readonly=False):
        super().__init__()
        self.title_text=title
        self.value=value
        self.readonly=readonly

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(self.title_text,classes="heading")
            yield TextArea(self.value,read_only=self.readonly,id="rc-transfer-value")
            yield Button("返回" if self.readonly else "Ctrl+S  核对",classes="accent",compact=True)

    def action_save(self):
        self.dismiss(None if self.readonly else self.query_one(TextArea).text)

    def on_button_pressed(self,event):
        event.stop()
        self.action_save()


async def _transfer(app,status):
    entries=[("导出已确认主题","export"),("预览并选择迁入主题","import")]
    entries.extend((f"撤回包 {g['sha256'][:12]} · {g['pending']} 条待审 · {g['active']} 条生效",g)
                   for g in status.get("imports",[]))
    action=await app.push_screen_wait(Picker("本机跨项目迁移",entries))
    if isinstance(action,dict):
        msg=Text("来源  "+action["source"]+"\n摘要  "+action["sha256"]+"\n\n",MINT)
        msg.append("移除本包的全部候选和版本，原有本机内容恢复为新版本，后续独立修订会保留。",GOLD)
        if await app.push_screen_wait(Details("核对撤回范围",msg,confirm="撤回迁移包")):
            return dict(action="revoke_import",sha256=action["sha256"])
    if action=="export":
        options=[(citation(item),item) for item in status["items"] if not item.get("wrong")]
        if not options:
            app.notify("未找到可导出的有效版本。")
            return
        item=await app.push_screen_wait(Picker("选择一个主题导出",options))
        if item and await app.push_screen_wait(Details("核对明文内容",details(item),confirm="生成迁移包")):
            d=await app.request("recall",dict(action="export_selected",picks=[
                dict(key=item["key"],revision=item["revision"])]))
            if d:
                await app.push_screen_wait(TransferText("迁移包为明文  ·  选中复制后请妥善保管",
                    json.dumps(d["bundle"],ensure_ascii=False,separators=(",",":")),readonly=True))
    if action=="import":
        raw=await app.push_screen_wait(TransferText("粘贴另一个项目的迁移包  ·  不直接写入"))
        if not raw:
            return
        try:
            bundle=json.loads(raw)
        except ValueError:
            app.notify("无法解析迁移包。",severity="warning")
            return
        d=await app.request("recall",dict(action="preview_import",bundle=bundle))
        if not d:
            return
        item=await app.push_screen_wait(Picker("选择一个主题核对",[(citation(i),i) for i in d["items"]]))
        if item:
            info=Text("来源  "+d["source"]+"\n摘要  "+d["sha256"]+"\n\n",GRAY)
            info.append(citation(item)+"\n"+plain(item["text"]),MINT)
            if item.get("conflict"):
                info.append("\n\n当前同名记忆\n"+plain(item["previous_text"]),GOLD)
            if await app.push_screen_wait(Details("核对所选主题",info,confirm="仅加入候选")):
                return dict(action="import_selected",bundle=bundle,sha256=d["sha256"],keys=[item["key"]])


async def _history(app,row):
    versions=await app.request("recall",dict(action="history",key=row["key"]))
    if not versions:
        return
    current=versions["versions"][0]
    old=await app.push_screen_wait(Picker("版本记录  ·  选择版本回看",[
        (("当前  " if v["current"] else "")+citation(v)+"\n  "+" ".join(v["text"].split())[:90],v)
        for v in versions["versions"]]))
    if not old:
        return
    info=details(old)
    if not old["current"]:
        info.append(f"\n即将替换当前 v{current['revision']}\n",GOLD).append(plain(current["text"]))
        info.append("\n恢复将创建新版本，不继承旧反馈。",GOLD)
    if await app.push_screen_wait(Details("版本来源",info,confirm=None if old["current"] else "恢复此版本")):
        return dict(action="restore",key=current["key"],revision=old["revision"],current_revision=current["revision"])


async def _merge(app,row):
    other=row.get("overlap") or dict(key=row["key"],text=row["previous_text"],revision=row["previous_revision"])
    draft=await app.push_screen_wait(Proposal(dict(key=other["key"],text=other["text"]+"\n"+row["text"]),
                                             heading="编辑合并后的完整正文",fixed=True))
    if not draft:
        return
    info=Text(citation(other)+"\n",MINT).append(plain(other["text"]))
    info.append("\n\n合并后\n",GOLD).append(plain(draft["text"]))
    if await app.push_screen_wait(Details("核对目标与合并内容",info,confirm="确认合并")):
        return dict(action="merge",id=row["id"],key=other["key"],revision=other["revision"],text=draft["text"])


async def _feedback(app,rid,source):
    choices=[("有用  ·  提升同等相关内容的排序","helpful"),("有误  ·  暂停召回原版本","wrong"),
             ("更正  ·  暂停召回并提出新值","correct"),("撤销本轮反馈","neutral")]
    vote=await app.push_screen_wait(Picker("评价这条记忆",choices))
    if not vote:
        return
    request=dict(action="feedback",run_id=rid,label=source["label"],vote=vote)
    if vote=="correct":
        draft=await app.push_screen_wait(Proposal(source,heading="编辑更正内容",fixed=True))
        if not draft:
            return
        info=details(source).append("\n建议更正为\n",GOLD).append(plain(draft["text"]))
        if not await app.push_screen_wait(Details("核对更正",info,confirm="提交更正建议")):
            return
        request.update(vote="wrong",correction=draft["text"])
    return request


async def _manage(app,items,pending):
    if not items:
        app.notify("这里暂时没有记录。")
        return
    rows=[(("同名冲突  ·  " if r.get("conflict") else "")+citation(r)+"\n  "+" ".join(r["text"].split())[:90],r)
          for r in items]
    row=await app.push_screen_wait(Picker("待核对建议" if pending else "已确认记忆",rows))
    if not row:
        return
    if pending:
        choices=[("核对并采用","accept"),("忽略这条建议","dismiss")]
    else:
        choices=[("查看原文与来源","read"),("提议更新","update"),("遗忘这条记忆","forget")]
    if pending and (row.get("overlap") or row.get("previous_revision")):
        choices.append(("合并到已有记忆并核对正文","merge"))
    elif not pending and row.get("revision"):
        choices.extend([("版本记录与恢复","history"),("取消置顶" if row["pinned"] else "置顶相关记忆","pin")])
        choices.append(("编辑同义名称","aliases"))
    action=await app.push_screen_wait(Picker("管理项目记忆",choices))
    if action=="history":
        return await _history(app,row)
    if action=="merge":
        return await _merge(app,row)
    if action=="pin":
        return dict(action=action,key=row["key"],revision=row["revision"],pinned=not row["pinned"])
    if action=="aliases":
        raw=await app.push_screen_wait(TransferText("每行一个名称，最多八个。留空可移除。","\n".join(row.get("aliases",[]))))
        if raw is not None:
            labels=[s.strip() for s in raw.splitlines() if s.strip()]
            info=Text(citation(row)+"\n\n"+plain("、".join(labels) or "清空所有别名"),MINT)
            if await app.push_screen_wait(Details("核对版本与同义名称",info,confirm="更新别名")):
                return dict(action=action,key=row["key"],revision=row["revision"],aliases=labels)
        return
    if action=="update":
        return await app.push_screen_wait(Proposal(row))
    if not action:
        return
    info=details(row)
    if action=="forget":
        info.append("\n同时移除历史版本、反馈和同名建议。原对话和知识库保留。",GOLD)
    label={"accept":"确认替换" if row.get("conflict") else "确认采用","dismiss":"确认忽略","forget":"确认遗忘"}
    if not await app.push_screen_wait(Details("核对内容与来源",info,confirm=label.get(action))):
        return
    if action=="accept":
        return dict(action=action,id=row["id"],previous_sha256=row["previous_sha256"],
                    **({"previous_revision":row["previous_revision"]} if "previous_revision" in row else {}))
    if action=="dismiss":
        return dict(action=action,id=row["id"])
    if action=="forget":
        return dict(action=action,key=row["key"],sha256=row["sha256"],
                    **({"revision":row["revision"]} if "revision" in row else {}))


async def recall(app):
    while status:=await app.request("recall",{"action":"status"}):
        enabled="已开启" if status["enabled"] else "已关闭"
        entries=[(f"本机设置  ·  {enabled}","settings"),
                 (f"待核对建议  ·  {status['pending_total']} 条","pending"),
                 (f"已确认记忆  ·  {status['total']} 条","items"),("新增建议","propose"),
                 ("试查记忆与资料","preview"),("清空本项目的记忆和建议","clear")]
        rid=app.run_view.get("id")
        if rid and app.run_view.get("state") in ("completed","blocked"):
            entries.append(("提炼本轮经验  ·  仅接受本机 Qwen4 运行","lesson"))
        refs=(app.run_view.get("recall") or {}).get("sources",[])
        if refs:
            entries.insert(0,("本轮依据  ·  回看已引用的来源","resolve"))
        entries.append(("跨项目迁移  ·  选择、核对与撤回","transfer"))
        choice=await app.push_screen_wait(Picker("项目记忆  ·  核对、检索和遗忘",entries))
        if not choice:
            return
        request=None
        if choice=="transfer":
            request=await _transfer(app,status)
        elif choice=="settings":
            request=await app.push_screen_wait(Settings(status))
        elif choice=="propose":
            request=await app.push_screen_wait(Proposal())
        elif choice=="lesson":
            outcome=await app.push_screen_wait(Picker("经验类型",[("成功经验","success"),("错误与纠正","correction")]))
            if outcome:
                draft=await app.push_screen_wait(Proposal(heading=ORIGIN[outcome]+" · "+rid[:8]))
                if draft:
                    request=draft|dict(action="lesson",run_id=rid,outcome=outcome)
        elif choice in ("pending","items"):
            request=await _manage(app,status[choice],choice=="pending")
        elif choice=="clear":
            body=Text(f"将遗忘 {status['total']} 条已确认记忆和 {status['pending_total']} 条建议。"
                      "原对话、独立的项目笔记和知识库索引保留。",GOLD)
            if await app.push_screen_wait(Details("核对清空范围",body,confirm="确认清空")):
                request=dict(action="clear",confirm=True)
        elif choice=="resolve":
            selected=await app.push_screen_wait(Picker("本轮依据",[(citation(r),r["label"]) for r in refs]))
            if selected:
                result=await app.request("recall",dict(action="resolve",run_id=rid,label=selected))
                if result:
                    source=result["source"]
                    review=source.get("kind")=="memory" and source.get("revision")
                    if await app.push_screen_wait(Details("原文与来源",details(source),
                                                          confirm="反馈或更正" if review else None)):
                        request=await _feedback(app,rid,source)
                else:
                    app.notify("无法核对来源，资料可能已变更。",severity="warning")
        elif choice=="preview":
            query=await app.push_screen_wait(Preview())
            if query and (result:=await app.request("recall",dict(action="preview",query=query))):
                body=Text()
                for item in result["sources"]:
                    body.append_text(details(item)).append("\n")
                await app.push_screen_wait(Details("本机试查",body or Text("没有匹配的资料。")))
        if request:
            saved=await app.request("recall",request)
            if saved:
                app.notify("已保存。新增内容需在建议列表中核对。" if request["action"] in ("propose","lesson") or "correction" in request else "已更新项目记忆。")
