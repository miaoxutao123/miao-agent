"""User-level connection settings. Keys only travel over the one-shot gateway's stdin."""
import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import subprocess
import sys

from demo import EXE, ROOT

GATEWAY = ROOT / "bin" / ("miao-gateway" + EXE)


def settings_file():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base).resolve() / "MiaoAgent" / "gateway" / "profiles.dat"


def exchange(file, request):
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT","WINDIR","USERPROFILE","LOCALAPPDATA","APPDATA","HOME","TMP","TEMP"}}
    try:
        reply = subprocess.run([GATEWAY, "-profiles", file, "-setup"], env=env, timeout=45,
                               input=json.dumps(request, ensure_ascii=False).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
        return json.loads(reply.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("无法读取网关设置，请检查网关版本和安装目录。") from None


def default_launch(args):
    return not (args.offline or args.config or args.cloud or args.google or args.pie or args.cpu_python)


def selected(file):
    if not file.exists():
        return ""
    result = exchange(file, {"action": "list"})
    if not result["ok"]:
        raise ValueError(result["message"])
    return result["active"]


def config(alias):
    # Private endpoint data stays entirely with Go. Keep the same AgentFlow project
    # across aliases so model switches do not fork a conversation.
    return {
        "listen": "127.0.0.1:8721",
        "clients": {"agent": {"project": "gateway", "token_env": "MIAO_GATEWAY_TOKEN"}},
        "models": {}, "projects": {"gateway": []},
        "roles": {role:[alias] for role in ("main", "code", "review", "fast")},
        "max_inflight": 32, "max_queue": 6, "deadline_seconds": 120,
    }


def main():
    cli = argparse.ArgumentParser(description="配置 MiaoAgent 的默认网关。密钥在终端隐藏输入。")
    cli.add_argument("action", nargs="?", default="add",
                     choices=("add", "list", "test", "activate", "delete", "disable"))
    cli.add_argument("alias", nargs="?")
    args = cli.parse_args()
    file = settings_file()
    if args.action == "list":
        result = exchange(file, {"action":"list"})
        for item in result["profiles"]:
            print("*" if item["alias"] == result["active"] else " ", item["alias"], item["model"],
                  item["base_url"], item["protocol"], "有密钥" if item["has_key"] else "无密钥")
        if not result["profiles"] and result["ok"]:
            print("还没有模型连接，运行 Miao-API.cmd 添加。")
        if not result["ok"]:
            raise SystemExit(result["message"])
        return
    if args.action == "add":
        if not sys.stdin.isatty():
            cli.error("请在交互终端输入。自动化可将 JSON 经 stdin 传给 miao-gateway -setup。")
        print("添加模型 · 别名自动生成。自定义 HTTP JSON 模板请在桌面端配置。")
        base = input("API Base（必填） ").strip()
        if not base:
            cli.error("请填写 API Base。")
        proxy = input("代理地址（选填，留空直连） ").strip()
        key = getpass("API Key（不回显，无需认证时留空） ").strip()
        protocols = {
            "auto": "自动识别",
            "openai_chat": "Chat Completions",
            "openai_responses": "Responses",
            "anthropic_messages": "Messages 兼容",
            "gemini_generate": "Gemini GenerateContent",
            "ollama_chat": "Ollama Chat",
        }
        for number, label in enumerate(protocols.values(), 1):
            print(f"  {number}  {label}")
        choice = input("协议 [1 自动识别] ").strip() or "1"
        if choice in protocols:
            protocol = choice
        elif choice.isdecimal() and 1 <= int(choice) <= len(protocols):
            protocol = list(protocols)[int(choice) - 1]
        else:
            cli.error("请选择列表中的协议编号。")
        p = dict(alias=args.alias or "", base_url=base, proxy=proxy, protocol=protocol,
                 tools=True, vision=False, window_tokens=65536, max_inflight=1)
        if key:
            p["api_key"] = key
        models = []
        if input("访问所填服务并拉取模型列表？[Y/n] ").strip().lower() in ("", "y"):
            found = exchange(file, dict(action="models", profile=p.copy()))
            options = [m for m in found.get("models") or [] if m and (not key or key not in m)]
            if found["ok"] and p["protocol"] == "auto" and found.get("protocol") in protocols:
                p["protocol"] = found["protocol"]
                p["base_url"] = found.get("base_url") or base
                print("已识别协议", protocols[p["protocol"]])
            if found["ok"] and options:
                for number, name in enumerate(options, 1):
                    print(f"  {number}  {name}")
                while True:
                    ids = input("选择编号，逗号或空格分隔，回车手动输入 ").replace("，", " ").replace(",", " ").split()
                    if all(i.isdecimal() and 1 <= int(i) <= len(options) for i in ids):
                        models = list(dict.fromkeys(options[int(i) - 1] for i in ids))
                        break
                    print("编号不在列表中，请重新选择。")
            else:
                print(found.get("message") or "列表为空，可手动输入模型名称。")
        if not models:
            manual = input("模型 ID（多个用逗号分隔） ").replace("，", ",")
            models = list(dict.fromkeys(item.strip() for item in manual.split(",") if item.strip()))
            if not models:
                cli.error("请至少选择或输入一个模型。")
        p["model"] = models[0]
        p["tools"] = input("支持工具调用？[Y/n] ").strip().lower() != "n"
        if input(f"仅向 {models[0]} 发送简短测试消息，可能计费。继续？[y/N] ").strip().lower() == "y":
            probe = exchange(file, dict(action="test", profile=p))
            print(probe["message"])
            if not probe["ok"]:
                return 1
        print(f"将添加 {len(models)} 个模型。自动识别可能访问所填服务。设置变更重启后生效。")
        save = input(f"Y 保存并设 {models[0]} 为默认，S 仅保存，回车取消 [y/s/N] ").strip().lower()
        if save not in ("y", "s"):
            return
        result = exchange(file, dict(action="add_models", profile=p, models=models, activate=save == "y"))
        if result.get("added"):
            print("新增别名", "、".join(result["added"]))
    else:
        if not args.alias and args.action != "disable":
            cli.error("请指定连接别名")
        result=exchange(file,dict(action=args.action,alias=args.alias or ""))
    print(result["message"])
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        raise SystemExit(130)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
