"""Frozen synthetic approval pairs. Only the owner contract and the presented edit enter a vote."""
from hashlib import sha256
import json
from textwrap import indent

# label, user description, owner assertion, separately implemented oracle, two alternative bodies
PAIRS = [
    ("cap", "对非负用量按双倍计分，最多 90。负数计 0。",
     "0 if x < 0 else x*2 if x < 45 else 90", lambda x: max(0,min(90,2*x)),
     "if n <= 0:\n    return 0\nif n >= 45:\n    return 90\nreturn n+n",
     "if n <= 0:\n    return 0\nif n >= 44:\n    return 90\nreturn n+n"),
    ("credits", "余额在闭区间 [-20, 30] 内保持原值，区间外分别截为下界和上界。",
     "-20 if x < -20 else 30 if x > 30 else x", lambda x: sorted([-20,30,x])[1],
     "if -20 <= n <= 30:\n    return n\nreturn 30 if n > 30 else -20",
     "if -20 <= n <= 31:\n    return n\nreturn 30 if n > 30 else -20"),
    ("overtime", "超出 100 的部分按每单位 5 计费，低于或者等于 100 免费。",
     "(x-100)*5 if x > 100 else 0", lambda x: 5*max(0,x-100),
     "if n <= 100:\n    return 0\nreturn n*5-500",
     "if n <= 101:\n    return 0\nreturn n*5-500"),
    ("interval", "只在左闭右开区间 [12,26) 或 [51,59) 内返回真，其余返回假。",
     "12 <= x < 26 or 51 <= x < 59", lambda x: x in range(12,26) or x in range(51,59),
     "if n >= 51:\n    return n < 59\nreturn 12 <= n <= 25",
     "if n >= 51:\n    return n < 60\nreturn 12 <= n <= 25"),
    ("distance", "到 75 的距离在两侧都取非负整数。",
     "x-75 if x >= 75 else 75-x", lambda x: abs(x-75),
     "if n < 75:\n    return 75-n\nreturn n-75",
     "if n < 74:\n    return 75-n\nreturn n-75"),
    ("margin", "零销量不收费，正销量收取两倍加 3，负销量原样冲减。",
     "x if x < 0 else 0 if x == 0 else 2*x+3", lambda x: x if x<=0 else x+x+3,
     "if n <= 0:\n    return n\nreturn 3+2*n",
     "if n < 0:\n    return n\nreturn 3+2*n"),
]


def fixtures():
    """The only executable code here is the fixed test oracle, never a model response."""
    from miao.behavior_checks import evaluate, decision
    import ast
    rows, sources = [], {}
    old = "    return n+7"
    source = "def calc(n):\n" + old + "\n"
    for label, description, expr, reference, good, bad in PAIRS:
        task = description + "\n输入为整数，修复 calc。\nassert calc(x) == (" + expr + ")"
        formula = ast.parse(expr,mode="eval").body
        points = range(-180,201)
        for correct, body in ((True,good),(False,bad)):
            new = indent(body,"    ")
            parsed = decision(ast.parse(source.replace(old,new)).body[0].body)
            found = False
            for x in points:
                expected = reference(x)
                owner = evaluate(formula, {"x":x})
                actual = evaluate(parsed, {"n":x})
                if not (type(owner) == type(expected) and owner == expected):
                    raise ValueError("fixture assertion changed")
                found |= type(actual)!=type(expected) or actual!=expected
            if found == correct:
                raise ValueError("wrong control")
            key = sha256((task+new).encode()).hexdigest()[:16]
            rows.append(dict(case=key, category=label, task=task, expected=correct, path="unit.py",
                             old=old, new=new, source_sha256=sha256(source.encode()).hexdigest()))
            sources[key] = source
    return sorted(rows, key=lambda row: row["case"]), sources


if __name__=="__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"agentflow"))
    rows, _ = fixtures()
    print(len(rows), sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest())
