"""A checkpoint is a cursor for one run, never permission to repeat a tool."""
from datetime import datetime

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from .tui_views import Details, GOLD, GRAY, MINT, plain, status


ACTIONS = {"resume": "继续任务", "approval": "前往审批", "restore": "核验并恢复",
           "reconcile": "前往核对", "active": "查看进度", "inspect": "查看运行"}
LABELS = {"plan": "生成计划", "edit": "编辑完成", "test": "测试回执", "milestone": "阶段完成",
          "review_vote": "复核意见", "paused": "暂停", "approval": "审批记录", "restored": "断点恢复",
          "interrupted": "执行中断", "finished": "已结束"}


def stamp(item):
    return datetime.fromtimestamp(item["at"]).strftime("%m-%d %H:%M")


def checkpoint_line(item):
    title = item.get("title") or item["session"]
    tag = item.get("task") or item["run_id"][:10]
    return (f"{ACTIONS[item['action']]}   {item['completed']}/{item['total']}   {tag}   {title}\n"
            f"  {stamp(item)}   {item['reason']}   {item['session']}")


def checkpoint_text(data):
    point = data["current"]
    name = point.get("title") or point["session"]
    done, total = point["completed"], point["total"]
    result = Text(plain(f"{name} · {status(point['state'])}\n"), MINT)
    result.append(plain(f"{point['reason']}   {point['session']}   #{point['seq']}\n"), GRAY)
    result.append(f"完成 {done}/{total} 阶段   {point['files']} 个文件   {point['steps']} 次推理\n\n", GOLD)
    result.append("断点历史 · 最新在前\n", MINT)
    for mark in data["history"]:
        label = LABELS.get(mark["kind"], mark["kind"])
        result.append(stamp(mark) + "   ", GRAY)
        result.append(label + "   ", MINT)
        title = mark.get("title") or mark.get("step_id") or "准备任务"
        result.append(plain(f"{title}   {mark['completed']}/{mark['total']}   #{mark['seq']}\n"))
    return result


class Checkpoint(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("f5", "reload", "刷新")]

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.busy = False

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("任务断点  /  F5 刷新", classes="heading")
            with VerticalScroll(id="checkpoint-scroll"):
                yield Static(checkpoint_text(self.data), id="checkpoint-info", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("打开原运行", id="open-run", compact=True)
                yield Button("继续任务", id="checkpoint-action", compact=True, classes="accent")

    def on_mount(self):
        self.draw()
        self.query_one("#checkpoint-scroll").focus()

    def draw(self):
        self.item = self.data["current"]
        self.query_one("#checkpoint-info").update(checkpoint_text(self.data))
        self.query_one("#checkpoint-action").label = ACTIONS[self.item["action"]]
        self.query_one("#open-run").display = self.item["action"] in ("resume", "restore")

    def action_dismiss(self):
        if not self.busy:
            self.dismiss()

    @work(group="reload", exclusive=True)
    async def action_reload(self):
        if not self.busy:
            result = await self.app.request("runs/" + self.item["run_id"] + "/checkpoints")
            if result:
                self.data = result
                self.draw()

    @work(group="resume")
    async def submit(self, current, verify):
        if self.busy:
            return
        self.busy = True
        for button in self.query("Button"):
            button.disabled = True
        payload = {"checkpoint_seq": current["seq"]}
        if verify:
            payload["verify_receipt"] = True
        result = await self.app.request("runs/" + current["run_id"] + "/resume?async=1", payload)
        if result:
            self.dismiss(result)
        else:
            self.busy = False
            for button in self.query("Button"):
                button.disabled = False
            self.action_reload()

    def on_button_pressed(self, event):
        event.stop()
        current = self.item
        action = current["action"]
        if event.button.id == "back":
            self.action_dismiss()
        elif event.button.id == "open-run" or action not in ("resume", "restore"):
            self.dismiss({"session": current["session"], "id": current["run_id"]})
        elif action == "resume":
            self.submit(current, False)
        else:
            prompt = (f"断点 #{current['seq']} · {current['run_id']}\n\n"
                      "核对已完成的本机工具回执和整个隔离工作树。通过后将继续执行后续步骤。"
                      "核验失败时保留现场，不会重放中断的操作。")
            self.app.push_screen(Details("核验并恢复", plain(prompt), confirm="确认核验并恢复"),
                                 lambda yes: self.submit(current, True) if yes else None)
