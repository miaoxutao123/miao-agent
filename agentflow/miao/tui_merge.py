"""Review conflict sources and draft one complete UTF-8 file at a time."""
import re

from rich.text import Text
from textual import work
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static, TextArea

from .tui_views import Details, GOLD, GRAY, MINT, Picker, RED, diff_text, plain


def baseline_lines(variants):
    """Reconstruct just the context and removed lines available in unified diffs."""
    lines = {}
    for variant in variants:
        n = 0
        for value in variant["diff"].splitlines():
            if match := re.match(r"@@ -(\d+)", value):
                n = int(match[1])
            elif n and value.startswith((" ", "-")):
                lines[n] = value[1:]
                n += 1
    return "\n".join(f"{n:5}  {text}" for n, text in sorted(lines.items()))


def line_info(body):
    style = "CRLF" if "\r\n" in body else "LF"
    ending = "末尾换行" if body.endswith("\n") else "末尾无换行"
    return f"{len(body.encode())} B · {style} · {ending}"


def source_text(body):
    return plain(body.replace("\r\n", "\n")) if body else "（空文件）"


def merge_text(data, selected):
    text = Text()
    for row in data["files"]:
        path = row["path"]
        text.append(plain(path + "   ·   " + ", ".join(row["agents"]) + "\n"), "bold " + MINT)
        if row["conflict"]:
            choice = selected.get(path, row.get("resolution"))
            if isinstance(choice, dict):
                text.append("手动合并  ·  " + line_info(choice["text"]) + "\n", GOLD)
                text.append(source_text(choice["text"]) + "\n")
            elif choice:
                text.append("整份文件采用 " + plain(choice) + "\n", GOLD)
            elif not row["diff"]:
                note = "或手动合并" if "base_text" in row else ""
                text.append("冲突  ·  请选择一位成员的整份文件" + note + "\n", RED)
            else:
                text.append("已选择的整合差异\n", GOLD)
            if excerpt := baseline_lines(row["variants"]):
                text.append("共同基线  ·  相关行\n", GRAY)
                text.append(plain(excerpt) + "\n", GRAY)
        text.append(diff_text(row["diff"].splitlines()))
        for variant in row["variants"]:
            text.append("版本  " + plain(variant["agent"]) + "\n", GOLD)
            text.append(diff_text(variant["diff"].splitlines()) if variant["diff"] else Text("与基线相同\n", GRAY))
        text.append("\n")
    return text


class BlockMerge(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回"), ("left", "move_block(-1)", "上一块"),
                ("right", "move_block(1)", "下一块")]

    def __init__(self, blocks):
        super().__init__()
        self.blocks = blocks
        self.conflicts = [i for i, row in enumerate(blocks) if row["conflict"]]
        self.index = 0
        self.choices = {}

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("", classes="heading", id="block-title", markup=False)
            with VerticalScroll(id="block-scroll"):
                yield Static("", id="block-versions", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("上一个", id="previous", compact=True, disabled=True)
                yield Button("选择版本", id="select-version", compact=True)
                yield Button("生成合并草稿", id="generate", compact=True, disabled=True, classes="accent")

    def on_mount(self):
        self.draw()

    def draw(self):
        key = self.conflicts[self.index]
        row = self.blocks[key]
        self.sources = {"共同基线": row["base"], **row["variants"]}
        label = f"按块选用  ·  冲突 {self.index + 1}/{len(self.conflicts)}  ·  ← → 切换，数字选用"
        self.query_one("#block-title").update(label)
        content = Text()
        for i, (name, body) in enumerate(self.sources.items()):
            selected = self.choices.get(key) == name
            content.append(f"{i}  " + ("✓ " if selected else "") + name + "   " + line_info(body) + "\n", MINT if selected else GOLD)
            content.append(source_text(body) + "\n\n")
        self.query_one("#block-versions").update(content)
        self.query_one("#previous").disabled = self.index == 0
        self.query_one("#generate").disabled = len(self.choices) != len(self.conflicts)
        self.query_one("#block-scroll").scroll_home(animate=False)
        self.query_one("#select-version").focus()

    def action_dismiss(self):
        self.dismiss()

    def action_move_block(self, delta):
        self.index = max(0, min(self.index + delta, len(self.conflicts) - 1))
        self.draw()

    def on_key(self, event):
        if event.character in tuple("0123456") and int(event.character) < len(self.sources):
            event.stop()
            self.choose(list(self.sources)[int(event.character)])

    def choose(self, name):
        if name is not None:
            self.choices[self.conflicts[self.index]] = name
            self.index = min(self.index + 1, len(self.conflicts) - 1)
            self.draw()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
        elif event.button.id == "previous":
            self.index -= 1
            self.draw()
        elif event.button.id == "select-version":
            self.app.push_screen(Picker("采用该段的版本", [(name, name) for name in self.sources]), self.choose)
        elif event.button.id == "generate":
            parts = []
            for index, row in enumerate(self.blocks):
                if row["conflict"]:
                    name = self.choices[index]
                    parts.append(row["base"] if name == "共同基线" else row["variants"][name])
                else:
                    parts.append(row["merged"])
            self.dismiss("".join(parts))


class ManualMerge(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]
    DEFAULT_CSS = """
    ManualMerge #merge-edit {height:1fr; background:#12221f;}
    ManualMerge #draft-status {height:1; color:#a7e6c4;}
    """

    def __init__(self, row, choice):
        super().__init__()
        self.row = row
        self.sources = {"共同基线": row["base_text"], **{v["agent"]: v["text"] for v in row["variants"]}}
        self.initial = (choice["text"] if isinstance(choice, dict)
                        else self.sources[choice or row["variants"][0]["agent"]])

    def compose(self):
        full = Text()
        for name, body in self.sources.items():
            note = "新增文件" if name == "共同基线" and self.row["base_sha256"] == "new" else line_info(body)
            full.append(plain(f"{name}   ·   {note}\n"), GOLD)
            full.append(source_text(body) + "\n\n")
        with Vertical(classes="popup"):
            yield Static("手动合并  /  " + plain(self.row["path"]), classes="heading", markup=False)
            with VerticalScroll(id="merge-inputs"):
                yield Static(full, id="merge-originals", markup=False)
            yield Static("合并结果  ·  " + line_info(self.initial), id="draft-status")
            yield TextArea(self.initial, id="merge-edit", tab_behavior="focus", show_line_numbers=True, soft_wrap=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                yield Button("选择起草版本", id="seed", compact=True)
                if any(b["conflict"] for b in self.row.get("blocks", [])):
                    yield Button("按块选用", id="blocks", compact=True)
                yield Button("采用手动结果", id="save-resolution", classes="accent", compact=True)

    def on_mount(self):
        self.query_one("#merge-edit").focus()

    def action_dismiss(self):
        self.dismiss()

    def on_text_area_changed(self, event):
        body = event.text_area.text
        large = len(body.encode()) > 65536
        self.query_one("#draft-status").update(("超过单批上限" if large else "合并结果") + "  ·  " + line_info(body))
        self.query_one("#save-resolution").disabled = large

    def from_blocks(self, text):
        if text is not None:
            self.sources["分块结果"] = text
            self.load("分块结果")

    def load(self, name):
        if name is not None:
            editor = self.query_one("#merge-edit")

            def replace(yes):
                if yes:
                    self.initial = editor.text = self.sources[name]
                    editor.focus()

            if editor.text != self.initial:
                self.app.push_screen(Details("替换草稿", f"用 {name} 的完整版本覆盖当前编辑？", confirm="替换草稿"),
                                     replace)
            else:
                replace(True)

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "back":
            self.dismiss()
        elif event.button.id == "blocks":
            self.app.push_screen(BlockMerge(self.row["blocks"]), self.from_blocks)
        elif event.button.id == "seed":
            self.app.push_screen(Picker("选择起草版本", [(name, name) for name in self.sources]), self.load)
        elif event.button.id == "save-resolution":
            choice = {"text": self.query_one("#merge-edit").text, "base_sha256": self.row["base_sha256"],
                      "variants_sha256": {v["agent"]: v["sha256"] for v in self.row["variants"]}}
            self.dismiss((self.row["path"], choice))


class MergePreview(ModalScreen):
    BINDINGS = [("escape", "dismiss", "返回")]

    def __init__(self, data, ready, path):
        super().__init__()
        self.data, self.ready, self.endpoint = data, ready, path
        self.selected = {}
        self.editable = [row for row in data["files"] if row["conflict"] and "base_text" in row]

    def compose(self):
        with Vertical(classes="popup"):
            yield Static("合并差异  /  创建整合运行后仍需 F7 审批" if self.ready else "合并差异  /  只读记录",
                         classes="heading")
            with VerticalScroll(id="merge-scroll"):
                yield Static(merge_text(self.data, self.selected), id="merge-diff", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Esc 返回", id="back", compact=True)
                if self.ready:
                    if self.data["conflicts"]:
                        yield Button("选择冲突版本", id="resolve", compact=True)
                    if self.editable:
                        yield Button("手动合并", id="manual-merge", compact=True)
                    yield Button("创建整合审批", id="integrate", compact=True, classes="accent",
                                 disabled=bool(self.data["conflicts"]))

    def on_mount(self):
        self.query_one("#merge-scroll").focus()

    def action_dismiss(self):
        self.dismiss()

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "resolve":
            choices = [(f"{r['path']}   ←   {v['agent']}  整份文件", (r["path"], v["agent"]))
                       for r in self.data["files"] if r["conflict"] for v in r["variants"]]
            self.app.push_screen(Picker("选择一个版本  ·  可重新选择", choices), self.choose)
        elif event.button.id == "manual-merge":
            if len(self.editable) == 1:
                self.edit(self.editable[0])
            else:
                self.app.push_screen(Picker("选择冲突文件", [(r["path"], r) for r in self.editable]), self.edit)
        elif event.button.id == "integrate":
            self.integrate()
        else:
            self.dismiss()

    def edit(self, row):
        if row:
            self.app.push_screen(ManualMerge(row, self.selected.get(row["path"])), self.choose)

    def choose(self, choice):
        if choice:
            self.selected[choice[0]] = choice[1]
            self.query_one("#merge-diff").update(merge_text(self.data, self.selected))
            self.query_one("#integrate").disabled = len(self.selected) != len(self.data["conflicts"])
            self.notify(f"已选 {len(self.selected)}/{len(self.data['conflicts'])} 份文件")

    @work(group="integrate")
    async def integrate(self):
        for button in self.query("Button"):
            button.disabled = True
        result = await self.app.request(self.endpoint + "/integrate", {"resolutions": self.selected})
        if result:
            self.dismiss(result["integration"])
        else:
            for button in self.query("Button"):
                button.disabled = False
