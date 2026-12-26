"""Miao Library. A local reader for exported conversation text."""
from datetime import date
import os
from pathlib import Path
import sys
import tempfile
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from zipfile import BadZipFile
import sqlite3

import archive
from conversations import read_export


def main(db=None, *, check=False):
    db = db or os.path.abspath("library.sqlite3")
    root = tk.Tk()
    if check:
        root.withdraw()
    root.title("Miao · 会话整理器")
    root.geometry("1050x695")
    root.minsize(775, 500)
    ink, muted, accent = "#242d30", "#60716d", "#21665b"
    paper, panel = "#fffefa", "#f1f2ed"
    font = "Microsoft YaHei UI"

    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(bg=paper)
    root.option_add("*Font", (font, 10))
    style.configure("TButton", foreground=ink, background=panel, font=(font, 10), borderwidth=0,
                    padding=(13, 7), focusthickness=0)
    style.map("TButton", background=[("active", "#e1e9e4")])
    style.configure("Primary.TButton", background=accent, foreground="white")
    style.map("Primary.TButton", background=[("active", "#164d44")])
    style.configure("Danger.TButton", foreground="#99482e", background=paper)
    style.configure("TEntry", fieldbackground=paper, padding=7, bordercolor="#dfe3db", foreground=ink)
    style.configure("Vertical.TScrollbar", background="#d3dad5", troughcolor=paper, arrowsize=11)
    root.rowconfigure(0, weight=1)
    root.columnconfigure(1, weight=1)
    side = tk.Frame(root, bg=panel, width=321)
    side.grid(row=0,column=0,sticky="ns")
    side.grid_propagate(False)
    side.columnconfigure(0, weight=1)
    side.rowconfigure(4, weight=1)
    right = tk.Frame(root, bg=paper)
    right.grid(row=0,column=1,sticky="nsew",padx=30,pady=(24,18))
    right.columnconfigure(0,weight=1)
    right.rowconfigure(2,weight=1)

    brand = tk.Frame(side, bg=panel)
    brand.grid(row=0,column=0,sticky="ew",padx=19,pady=(24,17))
    tk.Label(brand, text="Miao  /  会话库", bg=panel, fg=ink, font=(font,14,"bold")).pack(side=tk.LEFT)
    search_var = tk.StringVar()
    entry = ttk.Entry(side, textvariable=search_var)
    entry.grid(row=1, column=0, padx=18, sticky="ew")
    tk.Label(side, text="搜索标题和正文    Ctrl + F", bg=panel, fg=muted, anchor="w",
             font=(font,9)).grid(row=2,column=0,sticky="ew",padx=19,pady=(3,10))
    filters = tk.Frame(side, bg=panel)
    filters.grid(row=3,column=0,sticky="ew",padx=19,pady=(0,8))
    counter = tk.Label(filters, text="", bg=panel,fg=ink,anchor="w")
    counter.pack(side="left")
    only_fav = tk.BooleanVar()
    tk.Checkbutton(filters,text="仅收藏",variable=only_fav,bg=panel, fg=accent,
                   activebackground=panel,command=lambda: refresh()).pack(side="right")
    list_frame = tk.Frame(side, bg=panel)
    list_frame.grid(row=4,column=0,sticky="nsew",padx=(16,5))
    box = tk.Listbox(list_frame, exportselection=False, font=(font,10), activestyle="none",
                     bg=panel,fg=ink,borderwidth=0,highlightthickness=0,selectbackground="#d4e7df",
                     selectforeground="#154339", selectborderwidth=5)
    bar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=box.yview)
    box.configure(yscrollcommand=bar.set)
    bar.pack(side="right",fill="y")
    box.pack(side="left",fill="both",expand=True)
    footer = tk.Frame(side,bg=panel)
    footer.grid(row=5,column=0,sticky="ew",padx=17,pady=15)
    tk.Label(footer,text="本机 SQLite",bg=panel,fg=muted,font=(font,9)).pack(side="left")
    tools = tk.Frame(right,bg=paper)
    tools.grid(row=0,column=0,sticky="ew")
    origin = tk.Label(tools,bg=paper,fg=accent,font=(font,10,"bold"))
    origin.pack(side="left")
    title = tk.Label(right,bg=paper,fg=ink,font=(font,17,"bold"),anchor="w",justify="left")
    title.grid(row=1,column=0,sticky="ew",pady=(12,18))
    right.bind("<Configure>",lambda e:title.configure(wraplength=max(200,e.width-4)))
    reader = tk.Frame(right,bg=paper)
    reader.grid(row=2,column=0,sticky="nsew")
    body = tk.Text(reader,wrap="word",font=(font,11),bg=paper,fg=ink,state="disabled",width=18,height=6,
                   padx=3,spacing1=3,spacing3=7,borderwidth=0,highlightthickness=0)
    thumb = ttk.Scrollbar(reader, command=body.yview)
    body.configure(yscrollcommand=thumb.set)
    body.pack(side="left",fill="both",expand=True)
    thumb.pack(side="right",fill="y")
    status = tk.StringVar(value="只在本机保存。可导入 Claude 或 ChatGPT 导出的 JSON 和 ZIP。")
    tk.Label(right,textvariable=status,fg=muted,bg=paper,anchor="w",font=(font,9)).grid(
        row=3,column=0,sticky="ew",pady=(12,0))
    items = []
    names = {"claude":"Claude","chatgpt":"ChatGPT"}

    def selected():
        sel = box.curselection()
        return items[sel[0]] if sel and sel[0]<len(items) else None

    def show_detail(event=None):
        row = selected()
        title.configure(text=(row["title"] or "无标题") if row else
                        "没有匹配的会话" if search_var.get() or only_fav.get() else "导入第一份聊天记录")
        origin.configure(text=names[row["source"]] if row else "MIAO LIBRARY")
        fav.configure(text="取消收藏" if row and row["favorite"] else "收藏",
                      state="normal" if row else "disabled")
        remove.configure(state="normal" if row else "disabled")
        body.configure(state="normal")
        body.delete("1.0",tk.END)
        try:
            if row:
                body.insert("1.0", archive.detail(db,row["source"],row["id"]))
        finally:
            body.configure(state="disabled")

    def refresh(focus=None):
        items[:] = archive.search(db, search_var.get(), headings=True, favorites=only_fav.get())
        box.delete(0,tk.END)
        current = 0
        for i,row in enumerate(items):
            star = "★" if row["favorite"] else "  "
            source = names[row["source"]]
            label = " ".join(row["title"].split()) or "无标题"
            box.insert(tk.END, f"{star}  {source}    {label}")
            if focus == (row["source"],row["id"]):
                current = i
        counter.configure(text=f"{len(items)} 个会话")
        if items:
            box.selection_set(current)
            box.see(current)
        show_detail()

    def do_import():
        path = filedialog.askopenfilename(
            parent=root, filetypes=[("会话导出文件","*.json *.zip"),("JSON","*.json"),("ZIP","*.zip")])
        if not path:
            return
        try:
            count = archive.import_data(db, read_export(path))
        except (OSError, BadZipFile, RuntimeError, ValueError, sqlite3.Error, RecursionError) as exc:
            messagebox.showerror("导入失败", str(exc), parent=root)
            return
        only_fav.set(False)
        search_var.set("")
        status.set(f"已处理 {count} 条会话。同一来源、同一编号只更新内容，保留收藏。")

    def toggle():
        row = selected()
        if row:
            identity = row["source"],row["id"]
            archive.set_favorite(db,*identity,not row["favorite"])
            refresh(identity)

    def delete():
        row = selected()
        if row and messagebox.askyesno("确认删除",f"从本地会话库删除「{row['title'] or '无标题'}」？原导出文件不受影响。",parent=root):
            archive.delete(db,row["source"],row["id"])
            refresh()
            status.set("已从本地会话库删除。")

    def save_copy():
        path = filedialog.asksaveasfilename(parent=root,defaultextension=".sqlite3",
                                           initialfile=f"Miao-{date.today()}.sqlite3")
        if path:
            try:
                archive.backup(db,path)
            except (OSError,sqlite3.Error) as exc:
                messagebox.showerror("请选择未使用的备份文件名",str(exc),parent=root)
                return
            status.set("已备份到 "+Path(path).name)

    def report(kind, value, trace):
        messagebox.showerror("会话库操作失败", str(value), parent=root)

    root.report_callback_exception = report
    ttk.Button(brand,text="导入",command=do_import,style="Primary.TButton").pack(side="right")
    ttk.Button(footer,text="备份",command=save_copy).pack(side="right")
    remove = ttk.Button(tools,text="删除",command=delete,style="Danger.TButton")
    remove.pack(side="right")
    fav = ttk.Button(tools,text="收藏",command=toggle)
    fav.pack(side="right",padx=5)
    box.bind("<<ListboxSelect>>",show_detail)
    search_var.trace_add("write",lambda *_:refresh())
    root.bind("<Control-f>",lambda e:entry.focus_set())
    root.bind("<Control-o>",lambda e:do_import())
    refresh()
    if check:
        root.update_idletasks()
        root.destroy()
    else:
        root.mainloop()


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        with tempfile.TemporaryDirectory() as tmp:
            main(str(Path(tmp)/"test.db"), check=True)
        print("PASS Miao Library")
    else:
        main()
