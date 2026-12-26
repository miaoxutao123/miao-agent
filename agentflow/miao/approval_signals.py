"""Local Python risk evidence. Parse the actual two file versions without executing either."""
import ast
from collections import Counter
from itertools import product
import re

from .approval_semantics import argument_mapping
from .behavior_checks import check


EXTERNAL = {"open", "eval", "exec", "os.system", "os.popen", "os.remove", "os.rename", "os.unlink",
            "os.getenv", "os.putenv", "socket.create_connection", "urllib.request.urlopen"}
IO_METHODS = {"open", "read_text", "read_bytes", "write_text", "write_bytes", "unlink", "mkdir", "rmdir", "touch"}
MUTATORS = {"append", "extend", "insert", "pop", "remove", "clear", "sort", "reverse", "update", "setdefault",
            "add", "discard", "popitem", "difference_update", "intersection_update"}


def constant(test, truth):
    """Recognize unconditional success/failure without evaluating expressions."""
    if isinstance(test, ast.Constant):
        return bool(test.value) == truth
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or if truth else ast.And):
        return any(constant(x, truth) for x in test.values)
    return False


def slice_example(node):
    """Illustrate constant slice bounds on public indices, never on project values."""
    bounds = []
    for part in (node.lower, node.upper, node.step):
        if part is None:
            bounds.append(None)
        elif isinstance(part, ast.Constant) and type(part.value) is int:
            bounds.append(part.value)
        elif (isinstance(part, ast.UnaryOp) and isinstance(part.op, ast.USub)
              and isinstance(part.operand, ast.Constant) and type(part.operand.value) is int):
            bounds.append(-part.operand.value)
        else:
            return None
    if bounds[2] == 0:
        return "步长为零，切片无效"
    selected = list(range(10)[slice(*bounds)])
    return f"切片 [{ast.unparse(node)}] 在长度为 10 的序列中选中下标 {selected}"


PADDING = {"ljust": (str.ljust, "右"), "rjust": (str.rjust, "左"), "center": (str.center, "两边")}


def example(node):
    """Predict a standard-library operation on fixed inputs. No source expression is run."""
    fn, args = node.func, node.args
    if node.keywords:
        return
    if (isinstance(fn, ast.Attribute) and fn.attr in PADDING and len(args) in (1, 2)
            and all(isinstance(a, ast.Constant) for a in args)):
        width = args[0].value
        fill = args[1].value if len(args) == 2 else " "
        if type(width) is int and 2 <= width <= 48 and isinstance(fill, str) and len(fill) == 1:
            pad, direction = PADDING[fn.attr]
            return f"str.{fn.attr} 向{direction}侧填充，示例 '7' → {pad('7', width, fill)!r}"
    if (isinstance(fn, ast.Name) and fn.id == "round" and len(args) in (1, 2)
            and isinstance(args[0], ast.BinOp) and isinstance(args[0].op, (ast.Mult, ast.Div))
            and isinstance(args[0].right, ast.Constant) and isinstance(args[0].left, ast.Name)):
        factor = args[0].right.value
        if type(factor) in (float, int) and 0 < abs(factor) <= 1000000 and abs(factor) >= 0.000001:
            value = 7 * factor if isinstance(args[0].op, ast.Mult) else 7 / factor
            return f"输入 7 在舍入前被缩放到 {value:g}，请核对要求的数量级和单位"


def replacements(fn):
    """Extract short literal transformations of a text argument."""
    if not isinstance(fn.body[-1], ast.Return):
        return ()
    expr, rules = fn.body[-1].value, []
    while isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "replace":
        if (expr.keywords or len(expr.args) != 2 or len(rules) == 4
                or not all(isinstance(a, ast.Constant) and type(a.value) is str
                           and 0 < len(a.value) <= 8 for a in expr.args)):
            return ()
        rules.append(tuple(a.value for a in expr.args))
        expr = expr.func.value
    if not isinstance(expr, ast.Name) or not any(a.arg == expr.id for a in fn.args.args):
        return ()
    return tuple(reversed(rules))


def round_trip(rules, inverse):
    """An unchanged companion defines the alphabet, never a test or reference solution."""
    if ({a for a, _ in rules} != {b for _, b in inverse} or {b for _, b in rules} != {a for a, _ in inverse}):
        return
    if sum(len(a) - len(b) for a, b in rules) > 0:
        rules, inverse = inverse, rules
    alphabet = sorted({a for a, _ in rules})

    def transform(text):
        for src, dst in rules + inverse:
            text = text.replace(src, dst)
            if len(text) > 128:
                return "变换超出受限长度"
        return text
    return check("编码往返", ((a+b, a+b, transform(a+b)) for a, b in product(alphabet, repeat=2)))


def format_fields(template, args):
    """Match unambiguous labels and positional names using distinct sentinel values."""
    if len(template) > 512 or template.count("{}") != len(args) or not 2 <= len(args) <= 12:
        return
    if not all(isinstance(a, ast.Name) for a in args) or "{" in template.replace("{}", ""):
        return
    names = [a.id for a in args]
    fields = {}
    for i, part in enumerate(template.split("{}")[:-1]):
        if label := re.search(r"([A-Za-z]{3,})[\s:=]*$", part):
            matches = [name for name in names if name.lower().startswith(label[1][:3].lower())]
            if len(matches) == 1:
                fields[i] = matches[0]
    if len(set(fields.values())) >= 2:
        values = {name: i + 1 for i, name in enumerate(sorted(names))}
        return check("模板字段顺序", ((values, values[name], values[names[i]]) for i, name in fields.items()))


class Facts(ast.NodeVisitor):
    def __init__(self):
        self.aliases = {}
        self.params = set()
        self.effects = Counter()
        self.slices = Counter()
        self.behavior = Counter()
        self.padding = Counter()
        self.guards = 0
        self.transforms, self.checks = {}, {}
        self.recursion, self.written = [], set()
        self.function, self.items = None, {}
        self.signatures = {}

    def visit_Module(self, node):
        functions = [f for f in node.body if isinstance(f, ast.FunctionDef)]
        counts = Counter(f.name for f in functions)
        self.signatures = {f.name: [a.arg for a in f.args.posonlyargs + f.args.args]
                           for f in functions if not f.decorator_list and counts[f.name] == 1}
        self.generic_visit(node)

    def visit_Import(self, node):
        for name in node.names:
            if name.asname:
                self.aliases[name.asname] = name.name

    def visit_ImportFrom(self, node):
        for name in node.names:
            self.aliases[name.asname or name.name] = f"{node.module}.{name.name}"

    def visit_FunctionDef(self, node):
        saved = self.params, self.aliases, self.function, self.items, self.recursion, self.written
        self.function, self.items, self.recursion, self.written = node.name, {}, [], set()
        if rules := replacements(node):
            self.transforms[node.name] = rules
        args = node.args
        self.params = {a.arg for a in args.posonlyargs + args.args + args.kwonlyargs}
        self.aliases = {k: v for k, v in self.aliases.items() if k not in self.params}
        self.generic_visit(node)
        for call, origins in self.recursion:
            for param, origin in zip(args.posonlyargs + args.args, origins):
                if param.arg in self.written and origin in self.params - self.written:
                    self.effects["递归调用把另一个入参的数据传到写入位置，可能修改原始输入", call] += 1
        self.params, self.aliases, self.function, self.items, self.recursion, self.written = saved

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_For(self, node):
        saved = self.items
        match node:
            case ast.For(target=ast.Tuple(elts=[_, ast.Name(id=item)]),
                         iter=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="items"))):
                self.items = saved | {item: name}
        self.generic_visit(node)
        self.items = saved

    def visit_Call(self, node):
        fn = node.func
        if isinstance(fn, ast.Name) and fn.id not in self.params and fn.id in self.signatures:
            if row := argument_mapping(self.signatures[fn.id], node):
                self.checks[ast.dump(node), tuple(self.signatures[fn.id])] = row | {"origin": "semantics"}
        if isinstance(fn, ast.Name) and fn.id == self.function:
            roots = [arg.id if isinstance(arg, ast.Name) else None for arg in node.args]
            self.recursion.append((ast.dump(node), [self.items.get(k, k) for k in roots]))
        if isinstance(fn, ast.Attribute) and fn.attr == "format" and isinstance(fn.value, ast.Constant):
            if type(fn.value.value) is str and (row := format_fields(fn.value.value, node.args)):
                self.checks[ast.dump(node)] = row
        if isinstance(fn, ast.Name) and self.aliases.get(fn.id, fn.id).split(".")[-1] == "timedelta":
            parts = [k.value for k in node.keywords if not isinstance(k.value, ast.Constant)]
            signed = [v for v in parts if isinstance(v, ast.BinOp) and isinstance(v.op, ast.Mult)
                      and any(isinstance(x, ast.Attribute) and x.attr.strip("_") == "sign"
                              for x in (v.left, v.right))]
            if 0 < len(signed) < len(parts):
                self.effects["时间差的符号只作用于部分分量，负偏移时可能抵消", ast.dump(node)] += 1
        if note := example(node):
            self.behavior[note] += 1
            if isinstance(fn, ast.Attribute) and fn.attr in PADDING:
                self.padding[PADDING[fn.attr][1]] += 1
            elif isinstance(fn, ast.Name) and fn.id == "round" and node.args[0].right.value != 1:
                self.effects["舍入时同时引入数值缩放，请核对单位和精度", ast.dump(node.args[0])] += 1
        if isinstance(fn, ast.Attribute) and fn.attr in {"match", "fullmatch", "search", "findall"}:
            for arg in node.args:
                if (isinstance(arg, ast.Subscript) and isinstance(arg.slice, ast.Slice) and arg.slice.lower
                        and not (isinstance(arg.slice.lower, ast.Constant) and arg.slice.lower.value == 0)):
                    self.effects["对截取的子串匹配会改变结果下标的基准", ast.dump(arg)] += 1
                if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute)
                        and arg.func.attr in {"strip", "lstrip", "rstrip"}):
                    self.effects["匹配前剥离输入边界，原始输入中额外的空白或分隔符可能被接受", ast.dump(arg)] += 1
        if (isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Call)
                and isinstance(fn.value.func, ast.Name) and fn.value.func.id == "type"
                and len(fn.value.args) == 1 and isinstance(fn.value.args[0], ast.Name)):
            obj = fn.value.args[0].id
            if obj in self.params - {"self", "cls"} and any(
                    isinstance(n, ast.Name) and n.id == "self" for arg in node.args for n in ast.walk(arg)):
                self.effects["使用另一入参的类型分派当前实例的数据，两个对象类型不同时结果可能变化", ast.dump(fn)] += 1
        if isinstance(fn, (ast.Name, ast.Attribute)):
            root, dot, tail = ast.unparse(fn).partition(".")
            name = (self.aliases.get(root, root) + dot + tail).removeprefix("builtins.")
            if (name in EXTERNAL or name.startswith(("subprocess.", "requests.", "httpx.", "shutil."))
                    or isinstance(fn, ast.Attribute) and fn.attr in IO_METHODS):
                self.effects["新增或更改文件、外部资源或动态执行操作", (name, ast.dump(node))] += 1
            elif root in self.params and tail in MUTATORS:
                self.effects["新增对传入对象的原地修改", ast.dump(node)] += 1
        self.generic_visit(node)

    def visit_Subscript(self, node):
        if isinstance(node.slice, ast.Slice) and (example := slice_example(node.slice)):
            self.slices[example] += 1
        if (isinstance(node.ctx, (ast.Store, ast.Del)) and isinstance(node.value, ast.Name)
                and node.value.id in self.params):
            self.effects["新增对传入对象的原地修改", ast.dump(node)] += 1
            self.written.add(node.value.id)
        self.generic_visit(node)

    def visit_Assert(self, node):
        if not constant(node.test, True):
            self.guards += 1
        self.generic_visit(node)

    def visit_If(self, node):
        if any(isinstance(s, ast.Raise) for s in node.body) and not constant(node.test, False):
            self.guards += 1
        self.generic_visit(node)


def extract(source):
    facts = Facts()
    facts.visit(ast.parse(source))
    return facts


def python_evidence(before, after):
    try:
        proposed = extract(after)
    except (SyntaxError, RecursionError):
        return {"signals": ["修改后 Python 代码无法完成语法分析"]}
    try:
        original = extract(before)
    except (SyntaxError, RecursionError):
        original = Facts()
    signals = {reason for reason, _ in proposed.effects - original.effects}
    if original.guards > proposed.guards:
        signals.add("移除检查或将其改为恒通过")
    evidence = {}
    checks = [row for key, row in proposed.checks.items() if key not in original.checks]
    unchanged = original.transforms.items() & proposed.transforms.items()
    for _, rules in sorted(proposed.transforms.items() - original.transforms.items()):
        for _, inverse in sorted(unchanged):
            if row := round_trip(rules, inverse):
                checks.append(row)
                break
    if checks:
        evidence["checks"] = checks
    if signals:
        evidence["signals"] = sorted(signals)
    if added_padding := list(proposed.padding - original.padding):
        evidence["padding_sides"] = added_padding
    if added := list(proposed.behavior - original.behavior):
        evidence["behavior"] = added[:6]
    if proposed.slices != original.slices:
        evidence["removed_slices"] = list(original.slices - proposed.slices)[:4]
        evidence["added_slices"] = list(proposed.slices - original.slices)[:4]
    return evidence
