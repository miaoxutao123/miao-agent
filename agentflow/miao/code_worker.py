"""Check a small data-only Python function dialect in a disposable isolated interpreter."""
import ast
import json
import py_compile
from pathlib import Path
import sys
import tempfile
from unicodedata import category

FUNCTIONS = dict(len=len, all=all, any=any, enumerate=enumerate, ord=ord, bool=bool, category=category)
METHODS = set("startswith endswith strip rstrip lstrip removeprefix removesuffix split splitlines join find "
              "partition isascii isalpha isdecimal isdigit isupper islower isspace append extend".split())
NODES = (ast.Return, ast.If, ast.IfExp, ast.Assign, ast.AugAssign, ast.For, ast.Break, ast.Continue, ast.Expr,
         ast.Call, ast.Attribute, ast.Load, ast.Store, ast.Name, ast.Tuple, ast.Set, ast.List, ast.Subscript,
         ast.Slice, ast.ListComp, ast.GeneratorExp, ast.comprehension, ast.Compare, ast.cmpop, ast.BoolOp,
         ast.boolop, ast.BinOp, ast.Add, ast.Sub, ast.UnaryOp, ast.Not, ast.USub, ast.Constant)


def header(deps, body):
    lines = [f"from .{key} import {key}" for key in deps]
    if "category(" in body:
        lines.append("from unicodedata import category")
    return "".join(line+"\n" for line in lines) + ("\n\n" if lines else "")


def check(name, body, deps):
    module = ast.parse(body)
    if len(module.body)!=1 or not isinstance(module.body[0],ast.FunctionDef):
        raise ValueError("provide exactly one function")
    fn = module.body[0]
    args = fn.args
    if (fn.name!=name or len(args.args)!=1 or args.defaults or args.kwonlyargs or args.posonlyargs or
            args.vararg or args.kwarg or fn.decorator_list or fn.returns or args.args[0].annotation or
            getattr(fn,"type_params",None)):
        raise ValueError("use requested function name with one unannotated parameter")
    calls = set(FUNCTIONS) | set(deps)
    used = set()
    for stmt in fn.body:
        for node in ast.walk(stmt):
            if isinstance(node,ast.While):
                raise ValueError("While is forbidden. Iterate the original string with for i, ch in enumerate(text), "
                                 "break when the stop condition is met, then slice. Do not use while or range.")
            if not isinstance(node,NODES):
                raise ValueError(f"unsupported operation {type(node).__name__}")
            if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Store) and node.id in calls:
                raise ValueError("reserved helper name")
            if isinstance(node,ast.Attribute) and (node.attr not in METHODS or not isinstance(node.ctx,ast.Load)):
                raise ValueError("unsupported attribute "+node.attr)
            if isinstance(node,ast.Call) and not isinstance(node.func,ast.Attribute):
                if not isinstance(node.func,ast.Name) or node.func.id not in calls:
                    raise ValueError("call only the provided helpers or allowed builtins")
                used.add(node.func.id)
    if missing:=set(deps)-used:
        raise ValueError("call dependencies: "+", ".join(sorted(missing)))
    return compile(module,"<candidate>","exec",dont_inherit=True)


def run(request):
    root=Path(request["root"])
    functions={}
    with tempfile.TemporaryDirectory() as tmp:
        for name,deps in request["plan"].items():
            path=root/(name+".py")
            source=path.read_text("utf8")
            body=source.removeprefix(header(deps, source))
            obj=check(name,body,deps)
            py_compile.compile(str(path),str(Path(tmp)/(name+".pyc")),doraise=True)
            scope={"__builtins__":{},**FUNCTIONS,**{key:functions[key] for key in deps}}
            exec(obj,scope)
            functions[name]=scope[name]
    done=bad=0
    first=""
    for name,rows in request["cases"].items():
        for value,expect in rows:
            done+=1
            try:
                actual=functions[name](value)
                if type(actual) is type(expect) and actual==expect:
                    continue
                reason=f"got {repr(actual)[:110]}"
            except (ValueError,TypeError,NameError,IndexError,AttributeError,KeyError) as exc:
                reason=type(exc).__name__+": "+str(exc)[:100]
            bad+=1
            if not first:
                first=f"{name}({repr(value)[:120]}) {reason}, wanted {repr(expect)[:110]}"
    return dict(checks=done,differences=bad,diagnostic=first,compiled=True)


if __name__=="__main__":
    try:
        result=run(json.load(sys.stdin))
    except (ValueError,TypeError,SyntaxError,py_compile.PyCompileError) as exc:
        result=dict(checks=0,differences=0,diagnostic=str(exc)[:240],compiled=False)
    print(json.dumps(result,ensure_ascii=True))
