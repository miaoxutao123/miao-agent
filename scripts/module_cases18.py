"""Blind local repairs on full Go module snapshots. Each has one known mutation."""
import io
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath
from zipfile import ZipFile

from engineering_cases import Fault, Project
from repository_cases import SNAPSHOTS


def module(repo):
    prefix, digest, filename, license_path = next(
        line.split() for line in (SNAPSHOTS/"MODULES18.txt").read_text().splitlines()
        if line.startswith("github.com/" + repo + "@"))
    data = (SNAPSHOTS/filename).read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("unexpected module digest")
    files = {}
    with ZipFile(io.BytesIO(data)) as zip_file:
        for entry in zip_file.infolist():
            path = entry.filename.removeprefix(prefix + "/")
            if (path == entry.filename or PurePosixPath(path).is_absolute() or ".." in path.split("/")
                    or "\\" in path or ":" in path or path in files):
                raise ValueError("unexpected archive path")
            files[path] = zip_file.read(entry).decode("utf8", "surrogateescape")
    if not files[license_path]:
        raise ValueError("missing license")
    if repo == "fatih/camelcase":  # Pre-module project. No dependency or test change.
        files["go.mod"] = "module github.com/fatih/camelcase\n\ngo 1.18\n"
    return files, (prefix, digest, license_path)


@dataclass
class Trial(Project):
    engineering: bool = True

    def probe(self, tree):
        path = PurePosixPath(next(iter(self.faults))).with_name("zz_miao_test.go").as_posix()
        return tree | {path: self.private_test}


def trial(key, repo, path, prompt, old, new, test, imports="", variants=()):
    tree, source = module(repo)
    package = next(
        line.split()[1] for line in tree[path].splitlines() if line.startswith("package "))
    if key == "secondary":
        # Run the same oracle after external tests so its failure marker survives bounded logs.
        package += "_test"
        imports += '\nimport "github.com/ncruces/go-strftime"'
        test = test.replace("Format(", "strftime.Format(")
    tag = key.upper()
    code = (f'package {package}\nimport "testing"\n{imports}\n'
            f'func TestZZMiao(t *testing.T) {{\n{test} {{ t.Fatal("PROBE_{tag}") }}\n}}\n')
    fault = Fault(tag, old, (new, *variants))
    case = Trial(key, "go", prompt, source, tree, {path: fault}, code)
    assert case.seed()[path].count(old) == 1
    return case


def suite():
    return [
        trial("noon", "ncruces/go-strftime", "strftime.go",
              "用 %I 和 %l 输出 12 小时制时间时正午被显示为零。正午和午夜都应是十二，下午一点仍是一。",
              "h >= 12", "h > 12",
              'mid := time.Date(2024, 5, 6, 12, 0, 0, 0, time.UTC)\n'
              'if Format("%I", mid) != "12" || Format("%I", mid.Add(time.Hour)) != "01" || Format("%I", mid.Add(-12*time.Hour)) != "12"',
              'import "time"', ("h >= 13",)),
        trial("initials", "fatih/camelcase", "camelcase.go",
              "按驼峰拆词丢失独立的单字符单词和单个数字，特别是 A7B。保留所有非空片段，但不要产生空片段。",
              "if len(s) > 1 {", "if len(s) > 0 {",
              'a := Split("A7B")\nif len(a)!=3 || a[0]!="A" || a[1]!="7" || a[2]!="B" || len(Split("Go"))!=1',
              variants=("if len(s) != 0 {", "if len(s) >= 1 {")),
        trial("options", "fatih/structtag", "tags.go",
              "为已解析的标签追加选项时，缺失的选项没有被加入，已有选项却被重复加入。保留原顺序，只追加一次。",
              "if tag.HasOption(opt) {", "if !tag.HasOption(opt) {",
              'tags, _ := Parse(`json:"x,omitempty"`)\ntags.AddOptions("json", "omitempty", "string", "string")\n'
              'v,_ := tags.Get("json")\nif v.Value()!="x,omitempty,string"'),
        trial("hexcase", "yosida95/uritemplate/v3", "escape.go",
              "解析百分号编码的字节时，小写 a 到 f 结果比同一个大写数字小一。大小写必须等价，保留纯数字行为。",
              "return c - 'a' + 9", "return c - 'a' + 10",
              'if pctDecode("%6a%6F%2f")!="jo/" || unhex(\'f\')!=15'),
        trial("eviction", "hashicorp/golang-lru/v2", "simplelru/lru.go",
              "创建容量 2 的最近最少使用缓存时，插入第二个不同键就提前淘汰了第一个。正好装满时应保留全部条目，超过容量才淘汰。",
              "evict := c.evictList.Length() >= c.size", "evict := c.evictList.Length() > c.size",
              'c,_:=NewLRU[int,int](2,nil)\nc.Add(1,3)\na:=c.Add(2,5)\nb:=c.Add(3,7)\nif a || !b || c.Len()!=2 || c.Contains(1)'),
        trial("undecoded", "BurntSushi/toml", "meta.go",
              "解码含多余字段的文档后，元数据返回了已经消费的键。需要按输入顺序只列出未映射到目标结构体的键。",
              "md.decoded[key.String()]; ok {", "md.decoded[key.String()]; !ok {",
              'var dest struct{ A int }\nmd,err:=Decode("A=1\\nb=2\\nc=3", &dest)\nu:=md.Undecoded()\n'
              'if err!=nil || len(u)!=2 || u[0].String()!="b" || u[1].String()!="c"'),
        trial("secondary", "ncruces/go-strftime", "strftime.go",
              "格式化时间时 %S 错误地输出了分钟。时、分、秒都应按各自数值输出，并保留两位补零。",
              "dst = appendInt2(dst, t.Minute()+0, flag)", "dst = appendInt2(dst, t.Second(), flag)",
              'v:=time.Date(2020,2,4,6,34,7,0,time.UTC)\nif Format("%H:%M:%S",v)!="06:34:07"', 'import "time"'),
        trial("order", "fatih/structtag", "tags.go",
              "标准库 sort.Sort 对解析出来的标签按键名逆序排列。需要恢复按键名的字典升序，不改动标签的值。",
              "t.tags[i].Key > t.tags[j].Key", "t.tags[i].Key < t.tags[j].Key",
              'tags,_:=Parse(`z:"1" a:"2"`)\nsort.Sort(tags)\nif tags.String()!=`a:"2" z:"1"`', 'import "sort"',
              ("t.tags[j].Key > t.tags[i].Key",)),
    ]
