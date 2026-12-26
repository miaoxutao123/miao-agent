"""Local owner controls. File pickers and binary previews stay in the desktop app."""
from uuid import uuid4

from rich.text import Text
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from .clients import CLOUD_IMAGE_MODELS
from .tui_views import Details, GOLD, GRAY, MINT, Picker, plain, status


async def capabilities(app):
    while data := await app.request("capabilities"):
        entries = [(f"{'已允许' if row['enabled'] else '已关闭'}  ·  {row['kind']}   {row['name']}", row)
                   for row in data["items"]]
        entries.append(("变量绑定  ·  固定服务与网络目标", "bindings"))
        item = await app.push_screen_wait(Picker("能力管理  ·  选择后核对本机自动发现权限", entries))
        if not item:
            return
        if item == "bindings":
            text = Text("仅项目变量可绑定，调用时仍需单次审批。请在桌面端修改。\n", GOLD)
            for row in data["services"]:
                text.append("\n" + plain(row["name"]), MINT).append("  ·  " + plain(row["origin"]))
            await app.push_screen_wait(Details("变量与服务", text))
            continue
        info = Text(plain(item["name"]) + "\n\n", MINT)
        info.append(plain(item.get("description", "")))
        if item.get("origin"):
            info.append("\n\n网络目标  " + plain(item["origin"]), GOLD)
        if item.get("tools"):
            info.append("\n工具  " + plain("、".join(item["tools"])), GRAY)
        info.append("\n\n本机普通会话可按需发现已允许的能力。每次操作仍遵循审批规则。", GOLD)
        label = "关闭自动发现" if item["enabled"] else "允许自动发现"
        if await app.push_screen_wait(Details("核对受信能力", info, confirm=label if item["trusted"] else None)):
            await app.request("capabilities", {"id":item["id"], "action":"disable" if item["enabled"] else "enable"})


class MediaBoard(Details):
    BINDINGS = [("g", "create", "云端出图"), ("j", "jobs", "任务详情"),
                ("r","refine","本机改写"), ("c","compare","双图择优"), ("l","limit","出图上限"),
                ("v","variants","双方案草稿")]

    DEFAULT_CSS = """
    MediaBoard .buttons Button {min-width: 8; padding: 0;}
    """

    def __init__(self, content, models, jobs):
        super().__init__("媒体工作台", content, confirm="刷新状态")
        self.models = models
        self.jobs = jobs

    def on_mount(self):
        super().on_mount()
        buttons = self.query_one(".buttons")
        if self.models:
            buttons.mount(Button("G 云端出图", id="draw", compact=True), before="#confirm")
        if self.jobs:
            buttons.mount(Button("J 任务详情", id="media-jobs", compact=True), before="#confirm")

    def select(self, key):
        if key in ("draw", "media-jobs"):
            self.dismiss(key)
        else:
            super().select(key)

    def action_create(self):
        if self.models:
            self.dismiss("draw")

    def action_refine(self):
        self.dismiss("refine_image")

    def action_variants(self):
        self.dismiss("prepare_variants")

    def action_compare(self):
        self.dismiss("compare_images")

    def action_limit(self):
        self.dismiss("image_limit")

    def action_jobs(self):
        if self.jobs:
            self.dismiss("media-jobs")


class ImagePrompt(ModalScreen):
    BINDINGS = [("escape", "back", "返回")]
    DEFAULT_CSS = "ImagePrompt .popup {max-height: 13;}"

    def __init__(self, model, *, local=False, draft=""):
        super().__init__()
        self.model, self.local, self.draft = model, local, draft

    def compose(self):
        with Vertical(classes="popup"):
            yield Static(("画面目标" if self.local else "图片提示词") + "  ·  " + self.model, classes="heading")
            yield Input(value=self.draft, placeholder="输入提示词，按 Enter 核对", id="image-prompt")
            yield Static("最多 512 字，仅在本机比较，不出图。" if self.local else
                         "最多 512 字。请勿输入密钥和私人资料。核对授权后才会发往 pie-xian。")

    def on_input_submitted(self, event):
        prompt = event.value.strip()
        if not 1 <= len(prompt) <= 512 or plain(prompt) != prompt:
            self.app.notify("请提供 1 至 512 字的普通文本。", severity="warning")
            return
        self.dismiss(prompt)

    def action_back(self):
        self.dismiss()


async def _cloud_image(app, models, draft=""):
    model = await app.push_screen_wait(Picker("选择图片模型  ·  pie-xian", [(m, m) for m in models]))
    if model not in models:
        return
    prompt = await app.push_screen_wait(ImagePrompt(model,draft=draft))
    if not prompt:
        return
    inspection = await app.request("variables/inspect", {"text": prompt})
    if not inspection or inspection.get("matches") != [] or "{{secret:" in prompt:
        app.notify("提示词未通过敏感信息检查，未提交。", severity="warning")
        return
    consent = Text("目标  api.pie-xian.com\n模型  " + model + "\n规格  1024 × 1024  ·  1 张\n\n", MINT)
    consent.append("将发送以下完整提示词，可能产生费用。此次授权仅用于生成这张图。\n\n", GOLD)
    consent.append(plain(prompt))
    if not await app.push_screen_wait(Details("核对云端出图", consent, confirm="允许本次出图")):
        return
    rid = uuid4().hex
    receipt = await app.request("media", dict(action="submit", adapter="pie-image.v1", model=model,
            request_id=rid, prompt=prompt, allow_cloud=True))
    if receipt and receipt.get("submitted_id") == rid:
        app.notify(f"任务 {rid[:8]} 已提交，可在任务详情查看。")
    else:
        await app.push_screen_wait(Details("出图回执未确认", Text(
            "请求 ID  " + rid + "\n\n请刷新任务并核对供应商记录。为避免重复计费，本次不会自动重发。", GOLD)))


async def _media_job(app, jobs, names):
    rows = [(f"{j['id'][:8]}  ·  {j.get('model') or names.get(j['adapter'], j['adapter'])}"
             f"  ·  {status(j['state'])}  {j['progress']}%", j) for j in jobs]
    job = await app.push_screen_wait(Picker("媒体任务  ·  选择后可查看详情和取消", rows))
    if not job:
        return
    detail = Text("任务  " + plain(job["id"]) + "\n", MINT)
    detail.append("状态  " + plain(status(job["state"])) + f"  {job['progress']}%\n")
    for key, label in (("model", "模型"), ("prompt", "提示词"), ("output", "资产 ID"), ("error", "错误")):
        if job.get(key):
            detail.append("\n" + label + "  ", MINT).append(plain(job[key]) + "\n")
    active = job["state"] in ("queued", "running")
    reviewable = job["adapter"] == "pie-image.v1" and job["state"] == "completed"
    if reviewable:
        if job.get("warning") == "size_mismatch":
            detail.append(f"\n尺寸不符  ·  实际 {job['width']} × {job['height']}，请求 1024 × 1024。\n", GOLD)
        detail.append("\n可让本机 Qwen4 只读核对提示词与原图。不会重新出图。", GRAY)
    elif job["adapter"] == "pie-image.v1":
        detail.append("\n已发往外部的请求可能仍会计费。请先核对任务和账单。", GOLD)
    action = "取消此任务" if active else "本机复核" if reviewable else None
    if not await app.push_screen_wait(Details("媒体任务详情", detail, confirm=action)):
        return
    if active:
        await app.request("media", dict(action="cancel", id=job["id"]))
    elif reviewable:
        report = await app.request("media", dict(action="review_image", id=job["id"]))
        if report:
            verdict = {"match":"符合描述", "mismatch":"内容不符", "uncertain":"暂时无法判断"}
            result = Text(verdict[report["verdict"]] + "  ·  本机 Qwen4\n\n", MINT)
            result.append(plain(report["note"]))
            result.append("\n\n仅供人工核对。未触发审批或生成。", GRAY)
            await app.push_screen_wait(Details("图片内容复核", result))


class ImageLimit(ModalScreen):
    BINDINGS=[("escape","dismiss","返回")]
    DEFAULT_CSS="ImageLimit .popup {max-height: 12;}"

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("滚动 24 小时云端出图上限",classes="heading")
            yield Input(placeholder="输入 0 至 10000 或 不限，按 Enter 核对",id="image-limit")
            yield Static("0 停止提交新任务。更改上限不会取消已提交的任务。")

    def on_input_submitted(self,event):
        value=event.value.strip()
        if value=="不限":
            limit=None
        elif value.isascii() and value.isdigit() and len(value)<=5 and int(value)<=10000:
            limit=int(value)
        else:
            self.notify("请输入 0 至 10000 的整数，或输入 不限。",severity="warning")
            return
        self.dismiss(dict(action="image_limit",limit=limit))


def _cap(limit):
    return "不限" if limit is None else f"{limit} 张" if limit else "停止提交"


async def _image_limit(app,budget):
    request=await app.push_screen_wait(ImageLimit())
    if not request:
        return
    info=Text(f"本项目滚动 24 小时内已提交 {budget['used']} 张。所有已提交的云端图片任务都计入上限。\n",GRAY)
    info.append(f"\n原上限  {_cap(budget['limit'])}\n新上限  {_cap(request['limit'])}\n",GOLD)
    info.append("\n上限按任务数统计，实际费用以供应商账单为准。")
    if await app.push_screen_wait(Details("核对出图上限",info,confirm="保存上限")):
        result=await app.request("media",request)
        if result:
            app.notify("当前出图上限  "+_cap(result["image_budget"]["limit"]))


async def _image_assist(app,action,assets):
    compare=action=="compare_images"
    images={a["id"]:a for a in assets if a["mime"] in ("image/png","image/jpeg") and a.get("size",0)<=8*1024*1024}
    labels="AB" if compare else "A"
    if len(images)<len(labels):
        app.notify(f"需要 {len(labels)} 张不同的本机 PNG 或 JPEG，单张最多 8 MiB。",severity="warning")
        return
    ids=[]
    for label in labels:
        rows=[(f"{a.get('label') or a['mime']}  ·  {a['id'][6:22]}",key) for key,a in images.items() if key not in ids]
        key=await app.push_screen_wait(Picker("选择图片 "+label+"  ·  本机 Qwen4",rows))
        if not key:
            return
        ids.append(key)
    if sum(images[key].get("size",0) for key in ids)>8*1024*1024:
        app.notify("两张图合计不得超过 8 MiB。",severity="warning")
        return
    goal=await app.push_screen_wait(ImagePrompt("本机 Qwen4",local=True))
    if not goal:
        return
    inspection=await app.request("variables/inspect",{"text":goal})
    if not inspection or inspection.get("matches")!=[] or "{{secret:" in goal:
        app.notify("画面目标未通过敏感信息检查，未提交。",severity="warning")
        return
    info=Text("只把本次所选图片和目标交给本机 Qwen4，不发往云端。\n",GRAY)
    for label,key in zip(labels,ids):
        info.append(plain(f"\n{label}  ·  {images[key].get('label','')}\n{key}\n"),MINT)
    info.append("\n画面目标\n",GOLD).append(plain(goal))
    task="双图择优" if compare else "双方案草稿" if action=="prepare_variants" else "本机改写"
    if not await app.push_screen_wait(Details("核对本机素材",info,confirm=task)):
        return
    result=await app.request("media",dict(action=action,goal=goal,ids=ids))
    if not result or result.get("model")!="qwen4" or result.get("ids")!=ids:
        app.notify("未取得匹配的本机复核结果。",severity="warning")
        return
    if action=="prepare_variants":
        choices=[(f"{i}  ·  {plain(d['label'])}\n  {plain(d['prompt'])[:70]}",d)
                 for i,d in enumerate(result["variants"],1)]
        draft=await app.push_screen_wait(Picker("选择本机草稿  ·  云端剩余 "+_cap(result["remaining"]),choices))
        if not draft:
            return
        prompt=" ".join(plain(draft["prompt"]).splitlines()).strip()
        info=Text(plain(result["note"])+"\n\n",GRAY).append(prompt)
        info.append("\n\n不会自动生成或扣减次数，后续提交需单独确认。",GOLD)
        if await app.push_screen_wait(Details("核对提示词",info,confirm="采用为草稿")):
            return prompt
    elif compare:
        choice=result["choice"]
        text=Text("均不采用或暂时无法判断" if choice=="none" else "建议图片 "+choice,MINT)
        for label,key in zip(labels,ids):
            text.append(plain(f"\n{label}  ·  {images[key].get('label') or key}"),GRAY)
        text.append("\n\n"+plain(result["note"]))
        await app.push_screen_wait(Details("双图择优  ·  本机建议",text))
    else:
        draft=" ".join(plain(result["prompt"]).splitlines()).strip()
        text=Text(plain(result["note"])+"\n\n",GRAY).append(draft)
        text.append("\n\n仅暂存为本面板的草稿。按 G 核对并明确授权后才能出图。",GOLD)
        if await app.push_screen_wait(Details("本机改写  ·  提示词建议",text,confirm="采用为草稿")):
            return draft


async def media(app):
    draft=""
    while data := await app.request("media"):
        gpu = data["gpu"]
        names = {a["id"]: a["label"] for a in data["adapters"]}
        models = [m for a in data["adapters"] if a["id"] == "pie-image.v1" and a["available"]
                  for m in a.get("models", []) if m in CLOUD_IMAGE_MODELS]
        info = Text("本机 GPU   ", MINT)
        info.append(plain(f"{gpu['name']}  ·  可用 {gpu['free_mib']} / {gpu['total_mib']} MiB\n")
                    if gpu["available"] else "显存状态不可用\n")
        budget=data.get("image_budget")
        if budget:
            info.append(f"\n滚动 24 小时云端出图  ·  已用 {budget['used']} 张  ·  上限 {_cap(budget['limit'])}\n",GOLD)
            if budget["limit"] is not None and budget["used"]>=budget["limit"]:
                models=[]
        info.append("V 双方案草稿   R 本机改写   C 双图择优"+("   L 出图上限" if budget else "")+"\n",MINT)
        if draft:
            info.append("已暂存改写草稿，按 G 核对。退出面板后清除。\n",GOLD)
        info.append("\n生成方式\n", MINT)
        for row in data["adapters"]:
            info.append(plain(row["label"] + "  ·  " + ("可用" if row["available"] else row.get("reason") or "不可用")) + "\n")
        info.append(f"\n本机素材 {len(data['assets'])} 项   ·   任务 {len(data['jobs'])} 项\n", MINT)
        for job in data["jobs"][:24]:
            label = job.get("model") or names.get(job["adapter"], job["adapter"])
            info.append(plain(f"{job['id'][:8]}  {label}  ·  {status(job['state'])}  {job['progress']}%"))
            if job.get("warning") == "size_mismatch":
                info.append("  ·  尺寸不符", GOLD)
            info.append("\n")
        info.append("\n导入、预览和导出可在桌面端的「媒体工作台」完成。", GRAY)
        choice = await app.push_screen_wait(MediaBoard(info, models, data["jobs"]))
        if not choice:
            return
        if choice == "draw":
            await _cloud_image(app, models, draft)
            draft=""
        elif choice=="image_limit" and budget:
            await _image_limit(app,budget)
        elif choice in ("refine_image","compare_images","prepare_variants"):
            draft=await _image_assist(app,choice,data["assets"]) or draft
        elif choice == "media-jobs":
            await _media_job(app, data["jobs"], names)


class LibrarySearch(ModalScreen):
    BINDINGS = [("escape", "back", "返回")]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("会话知识库  ·  本机关键词检索", classes="heading")
            yield Input(placeholder="输入关键词并按 Enter，留空查看最近会话", id="library-query")
            yield Static("搜索涵盖已导入的历史分支。请在桌面端导入 ZIP 或 JSON，并引用片段续聊。")

    def on_input_submitted(self, event):
        self.dismiss(event.value.strip())

    def action_back(self):
        self.dismiss()


async def library(app):
    q = await app.push_screen_wait(LibrarySearch())
    if q is None:
        return
    if q:
        report = await app.request("variables/inspect", {"text":q})
        if not report or report.get("matches") != []:
            app.notify("检索词未通过敏感信息检查，未搜索。", severity="warning")
            return
    offset = 0
    while result := await app.request("library", {"action":"search", "q":q, "offset":offset}):
        rows = [(f"{v['title']}  ·  {v['source']}  ·  {v['branches']} 个分支\n  {v['snippet'][:90]}", v)
                for v in result["items"]]
        if not rows:
            app.notify("暂无匹配的历史会话。请先在桌面端导入。")
            return
        if offset:
            rows.append(("上一页", -20))
        if offset + 20 < result["total"]:
            rows.append(("下一页", 20))
        row = await app.push_screen_wait(Picker(f"会话知识库  ·  {result['total']} 条结果", rows))
        if not row:
            return
        if isinstance(row, int):
            offset += row
            continue
        start = 0
        while detail := await app.request("library", {"action":"read", "id":row["id"],
                                                      "branch":row["branch"], "offset":start, "limit":20}):
            text = Text("命中分支  ·  " + row["branch"] + "\n", GOLD)
            for s in detail["excerpts"]:
                text.append(f"\n#{s['index']}  ·  {plain(s['role'])}\n", MINT).append(plain(s["text"]) + "\n")
            more = start + 20 < detail["total"]
            if not await app.push_screen_wait(Details(row["title"], text, confirm="下一页" if more else None)):
                break
            start += 20
