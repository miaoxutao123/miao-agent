# Blood 0.0.23 本机验证

1.0 Beta 的 [Go、Rust 与 Blood 多文件原生验证](NATIVE_BETA.md)在下述函数基础上加入裁剪及像素处理，单独统计启动和 I/O 在内的批处理耗时。

[验证脚本](../scripts/blood20.py)为可信的纯计算样本建立一个临时 Blood 包。它无需网关、网络或模型密钥。默认使用 Blood 的 VM 运行测试，可额外编译 LLVM IR。它不会注册 Agent 自动执行权限。临时目录隔开各轮源码和缓存，不能隔离不受信任代码的系统访问。

## 工具与命令

使用 [Blood 官方仓库](https://github.com/anomalyco/blood)的 Windows x64 发行版。本次下载的发行包 SHA-256 为 `5db3eb5c56217271f373b0000e5e6f8943a2eb22bf043af9d9da8aa95a2869dc`。将完整的 Blood 0.0.23 发行目录放在项目的 `.runtime/blood20`，使 `bin/blood.exe` 和 `share/blood/std-store` 都位于该目录内。编译器与 Clang 独立安装，不纳入应用包。脚本固定核对 `blood.exe` 的 SHA-256。

```text
f009f586d0c457d8cb13039a31ac25a3c4f589fbf1a258297eeae4cd4766e3a9
```

在项目根目录运行。第二条命令仅在已配好本机 Clang 时使用。

```powershell
python scripts/blood20.py --output .runtime/blood-vm.json
python scripts/blood20.py --clang (Get-Command clang.exe).Source --output .runtime/blood-ir.json
```

脚本连续验证同一算术题的三份手写输入。第一份把整数分支写成布尔值，要求 `blood check` 返回类型不符。第二份计算倍率错误，要求 `blood test --engine vm` 找到数值反例。第三份修正函数后必须实际执行一组含四条断言的测试，禁用旧测试结果缓存。指定 Clang 时，最后另用 `blood build sample.main --emit ir` 生成 LLVM IR 并检查分片数和非空内容。三轮完成且符合预期时脚本退出码为零。每轮的 `exit_code` 分别表明该版本代码是否通过。

## 作为本机验证器调用

在 `scripts` 下的其他脚本中直接导入。第一个参数只写函数，第二个参数是测试体。脚本使用相同的 `namespace sample`，将它们分别写入 `lib.blood` 和 `tests.blood`，并将测试体包在 `test "values"` 内。可以传入多条断言，每条独占一行。

```python
from pathlib import Path
from blood20 import verify

code = """pub fn overtime(hours: i64) -> i64 {
    if hours <= 8 { 0 } else { (hours - 8) * 3 }
}"""
tests = """assert overtime(-1) == 0
assert overtime(8) == 0
assert overtime(9) == 3
assert overtime(15) == 21"""
receipt = verify(code, tests, Path(".runtime"))
print(receipt["phase"], receipt["exit_code"], receipt["diagnostic"])
```

每次调用都在传入的目录下创建独立临时包，完成后清理。可选关键字参数 `clang=Path(...)` 要指向受信任的本机 Clang 可执行文件。命令直接向编译器传参。每个命令限时 90 秒。结果包含源码和测试体各自的 SHA-256。`phase` 标明最后阶段，成功时为 `complete`。`checked` 表示静态检查已通过，`executed` 和 `passed` 是测试组数量，`cached` 为缓存命中组数，`ir_shards` 只在成功生成 IR 时返回。

## 本轮实测边界

Windows x64 本机已验证类型错误、断言反例 `2 != 3` 和修复后的 VM 执行，修复版一组测试通过、缓存命中为零。LLVM-MinGW 提供的 Clang 23.1.8 生成了 31 个非空 LLVM IR 分片。原生可执行文件链接仍缺少 Windows SDK 和 MSVC 库，本次没有通过原生链接或原生运行验收。上述手写样本只验证工具链与诊断通路，不能用于推算模型的跨语言移植成功率。
