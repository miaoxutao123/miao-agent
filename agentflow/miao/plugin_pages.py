"""Declarative plugin pages. No plugin code, network access or host commands."""
import json
import re
import os
import tempfile
from pathlib import Path

FORMAT = "miao.page.v1"
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
EXAMPLE = {
    "schema": FORMAT, "id": "review-brief", "title": "审查清单",
    "description": "填入任务信息，生成一段可以修改的审查要求。",
    "blocks": [
        {"type":"input", "key":"subject","label":"审查对象","placeholder":"例如：最近一次提交"},
        {"type":"text","title":"检查范围","text":"定位行为变化，列出依据、风险和建议的验证方法。"},
        {"type":"template","label":"填入对话","text":"只读审查 {{subject}}。请按影响程度列出行为变化、证据和复现方法，不要修改文件。"}
    ]
}


def plain(value, limit=4096):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("页面文本缺失或过长")
    return value


def validate(page):
    if not isinstance(page, dict) or page.get("schema") != FORMAT:
        raise ValueError("页面需要 miao.page.v1 声明")
    if set(page) - {"schema", "id", "title", "description", "blocks"}:
        raise ValueError("不支持的页面字段")
    if not ID.fullmatch(plain(page.get("id"),64)):
        raise ValueError("页面 ID 无效")
    plain(page.get("title"),48)
    if "description" in page:
        plain(page["description"],512)
    blocks = page.get("blocks")
    if not isinstance(blocks,list) or not 1 <= len(blocks) <= 40:
        raise ValueError("页面应包含 1 至 40 个内容块")
    fields = set()
    templates = []
    for block in blocks:
        opts = {
            "text": {"text"}, "input": {"label","key","placeholder"},
            "template": {"label","text"}, "table": {"columns","rows"},
            "metrics": {"items"},
        }
        kind = block.get("type") if isinstance(block,dict) else None
        if not isinstance(kind,str) or kind not in opts or set(block) - {"type","title"} - opts[kind]:
            raise ValueError("不支持的页面组件或字段")
        if "title" in block:
            plain(block["title"],96)
        if kind in ("input","template"):
            plain(block.get("label"),80)
        if kind in ("template","text"):
            plain(block.get("text"))
        if kind=="template":
            templates.append(block["text"])
        if kind=="input":
            key = plain(block.get("key"),64)
            if not ID.fullmatch(key) or key in fields:
                raise ValueError("表单字段 ID 无效或重复")
            if "placeholder" in block:
                plain(block["placeholder"],200)
            fields.add(key)
        if kind=="table":
            columns,rows=block.get("columns"),block.get("rows")
            if not isinstance(columns,list) or not 1<=len(columns)<=10 or not isinstance(rows,list) or len(rows)>200:
                raise ValueError("表格列数或行数超限")
            for column in columns:
                plain(column,80)
            for row in rows:
                if not isinstance(row,list) or len(row)!=len(columns):
                    raise ValueError("表格行与列数不一致")
                for cell in row:
                    plain(cell,512)
        if kind=="metrics":
            items=block.get("items")
            if not isinstance(items,list) or not 1<=len(items)<=12:
                raise ValueError("指标项数量无效")
            for item in items:
                if not isinstance(item,dict) or set(item)!={"label","value"}:
                    raise ValueError("指标需要 label 和 value")
                plain(item["label"],64)
                plain(item["value"],128)
    if any(name not in fields for text in templates for name in re.findall(r"\{\{([^{}]*)\}\}",text)):
        raise ValueError("模板引用了未定义字段")
    return page


def pages(manifest):
    if isinstance(manifest,dict) and manifest.get("schema")=="miao.plugin.v1":
        items = manifest.get("pages",[])
    else:
        items = [manifest]
    if not isinstance(items,list) or not 1<=len(items)<=12:
        raise ValueError("请提供页面声明或有 pages 的插件清单")
    result=[validate(p) for p in items]
    if len({p["id"] for p in result})!=len(result):
        raise ValueError("清单中的页面 ID 不能重复")
    return result


def manage(file, req):
    state = json.loads(file.read_bytes()) if file.is_file() else {}
    action=req["action"]
    if action in ("preview","save"):
        selected=pages(json.loads(req["json"]))
        if action=="preview":
            return {"ok":True,"preview":selected}
        if any(p["id"] in state for p in selected) and not req.get("replace"):
            raise ValueError("页面 ID 已存在，确认替换后再安装")
        for p in selected:
            state[p["id"]]={"page":p,"enabled":True}
    elif action in ("toggle","delete","get"):
        entry=state.get(req["name"])
        if not entry:
            raise ValueError("页面不存在")
        if action=="get":
            if not entry["enabled"]:
                raise ValueError("该页面已停用")
            return {"ok":True,"page":validate(entry["page"])}
        if action=="delete":
            del state[req["name"]]
        else:
            entry["enabled"]=req.get("enabled") is True
    elif action!="list":
        raise ValueError("不支持的页面操作")
    if action!="list":
        file.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=file.parent,mode="w",encoding="utf8",delete=False) as temp:
            json.dump(state,temp,ensure_ascii=False)
        os.replace(temp.name,file)
    return {"ok":True,"pages":[{"id":key,"title":v["page"]["title"],"enabled":v["enabled"]} for key,v in state.items()]}
