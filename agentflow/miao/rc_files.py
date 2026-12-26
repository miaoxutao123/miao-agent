"""Named local work products. Models do not supply paths or commands."""
from pathlib import Path
import hashlib
import json
import re
import unicodedata

from .variables import detect

INPUT_TYPES={".txt",".md",".json",".csv",".html",".htm"}
OUTPUT_TYPES=INPUT_TYPES|{".vsdx",".blend",".svg",".png",".stl"}


def filename(value,types=OUTPUT_TYPES):
    if (not isinstance(value,str) or not 1<=len(value)<=120 or unicodedata.normalize("NFC",value)!=value
            or value.startswith(("."," ")) or not re.fullmatch(r"[\w\- .()]+",value)
            or Path(value).suffix.lower() not in types or
            re.fullmatch(r"CON|PRN|AUX|NUL|(?:LPT|COM)[1-9]",value.partition(".")[0],re.I)):
        raise ValueError("expected plain artifact name with supported extension")
    return value


def safe_file(folder,name,types=OUTPUT_TYPES):
    p=folder/filename(name,types)
    if p.is_symlink() or p.is_junction() or p.resolve().parent!=folder.resolve():
        raise ValueError("invalid file location")
    return p


def stage(folder,inputs):
    if not isinstance(inputs,dict) or len(inputs)>12:
        raise ValueError("expected at most 12 named UTF-8 inputs")
    total=0
    for n,body in inputs.items():
        dest=safe_file(folder,n,INPUT_TYPES)
        if detect(n) or not isinstance(body,str) or "\x00" in body or detect(body) or "{{secret:" in body:
            raise ValueError("sensitive or invalid input")
        total+=len(body.encode())
        if total>256*1024:raise ValueError("input limit is 256 KiB")
        with dest.open("x",encoding="utf8",newline="\n") as f:f.write(body)


def sha(p):
    with p.open("rb") as fp:
        return hashlib.file_digest(fp,"sha256").hexdigest()


def atomic_json(path,record):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(record,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf8")
    temp.replace(path)
