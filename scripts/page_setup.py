"""Desktop page manager. Neither imports plugin programs nor accepts file paths from page data."""
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"agentflow"))
from miao.plugin_pages import manage

if __name__=="__main__":
    try:
        if len(sys.argv)!=3 or sys.argv[1]!="--file":
            raise ValueError("缺少页面配置目录")
        data=json.loads(sys.stdin.buffer.read(512*1024))
        result=manage(Path(sys.argv[2]),data)
    except (OSError,KeyError,TypeError,json.JSONDecodeError,RecursionError):
        result=dict(ok=False,message="无法读取页面，请检查 JSON 和目录权限")
    except ValueError as exc:
        result=dict(ok=False,message=str(exc))
    print(json.dumps(result,ensure_ascii=True))
