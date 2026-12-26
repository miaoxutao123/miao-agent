# 大型开源项目验证 · 2026-12-25

测试机使用 Windows x64、Go 1.27.5 和本机 Strata 的 Qwen4 35B-A3B。验证对象为 [cmark-gfm 0.29.0.gfm.14](https://github.com/github/cmark-gfm/releases/tag/0.29.0.gfm.14) 与本机 Go 源码树的 `src/cmd/compile/internal`。移植范围是前者。后者用于扩大分析和压缩样本。

## 怎样看结果

| 项目 | cmark-gfm | Go 编译器内部目录 |
|---|---:|---:|
| 静态规划文件 / 行 | 90 / 38,692 | 718 / 399,227 |
| 符号 / 依赖边 | 731 / 734 | 18,030 / 32,340 |
| 任务 / 批次 | 89 / 15 | 473 / 79 |
| 最大 12 KiB 的研读片段 | 157 | 1,490 |
| 回放文件 / 遍数 | 132 / 5 | 732 / 1 |
| 分批计数累计输入 token | 2,973,413 | 6,645,661 |
| 对话轮数 / 成对工具记录 | 488 / 975 | 687 / 1,373 |
| 增量压缩次数 | 286 | 559 |
| 重开后最终提问输入 token | 3,357 | 2,736 |
| 按顺序找回用户标记 | 4/4 | 4/4 |

两种文件计数采用不同口径。静态规划沿用项目索引的语言、目录及 512 KiB 文件限制。回放也读文档与测试语料，单文件最多 1 MiB。历史中模拟读文件消息与回执，真实写入 SQLite，使用 Strata 分批分词，最后由真实 Qwen4 回答。模型窗口是 262,144 token。累计量不能当作单次推理长度，4 个标记只衡量已埋入的历史事实，不能估计全部源码的保真度。

- [上下文压缩](CONTEXT.md)保留完整调用组。只有已完成的旧轮次能进入滚动摘要。压缩后可按标识符从同会话已折叠的用户原文中找回证据。
- [项目记忆](MEMORY.md)保存所有者确认的事实或带版本的文件引用。46 份源码有 499 个唯一声明，另排除 32 个歧义名称。重开后 499 次首位命中。实机验证随机引用名、重启和修改文件后失效，三次都满足预期。
- 用 4 份原文的 245 条引用测试 15 个自然问题。普通前四条结果覆盖 14 个问题的全部证据。一次本机英文扩词使覆盖达到 15 个问题、19 处证据。文件变动后 122 条记忆过期，扩词组实际过滤 27 次旧引用，保留 33 次其他引用。调试集参与过排序调整，不能据此推断陌生项目成功率。
- 联合实测将 157 片写为历史，产生 109 个检查点。重开 Store 后再由 Qwen4 回答 8 道具体 API 问题，逐题对照声明行和输出标识符，8 道同时满足证据与答案条件。该组取自上述问题集。
- [静态图](REPO_PLAN.md)保留循环依赖。Go 源码最大的强连通分量包含 136 个文件、199,996 行，进一步切成 552 片。按原字节逐片核对 SHA-256 和连续性。cmark-gfm 真正互调的两个源文件合并为 M072，三个未解析引用均指向构建生成的 `cmark-gfm_export.h`。C 预处理、条件编译、间接调用仍可能影响精度。

### 目标文件交叉验证

对原版 34 个内核与扩展单元及命令行入口，用 LLVM-MinGW `-O0 -DNDEBUG` 独立编译。用 `llvm-nm -g` 将未定义的外部符号与其他目标文件导出的代码符号匹配，比较同一批 C 文件中的调用、宏和回调候选。此项包括取地址，不代表执行路径，也不含所有头文件依赖。

| 粒度 | 改进前 | 改进后 |
|---|---:|---:|
| 文件关系命中 / 实测 | 115 / 124 | 124 / 124 |
| 符号关系命中 / 实测 | 340 / 395 | 379 / 395 |
| 静态识别中得到目标文件支持的文件关系 | 115 / 116 | 124 / 125 |

唯一多报的文件关系是 `main.c` 到 `node.c`，由调试分支触发。尚未直接命中的 16 条符号关系来自头文件的内联函数。此对照只代表一个 Windows 编译配置。

## 复跑

从项目根目录执行，使用已安装项目依赖的 Python。移植源码包解压为同级 `cmark-go`，先在该目录执行 `python port.py extract`。实机参数依赖已配置的本地网关，脚本应依次运行。移除 `--strata` 可运行离线部分，离线计数仅为词法估计。

```powershell
$repo = '..\cmark-go\upstream\cmark-gfm-0.29.0.gfm.14'
$goSrc = Join-Path (go env GOROOT) 'src\cmd\compile\internal'
python scripts/repo_plan_check.py $repo --output .runtime/cmark-plan.json
python scripts/repo_plan_check.py $goSrc --output .runtime/compiler-plan.json
python scripts/long_context_check.py --source $repo --passes 5 --strata --output .runtime/cmark-live.json
python scripts/long_context_check.py --source $goSrc --passes 1 --strata --output .runtime/compiler-live.json
python scripts/memory_check.py --repo $repo --probes 1000 --strata --output .runtime/decl-live.json
python scripts/memory_natural_check.py --repo $repo --output .runtime/lexical.json
python scripts/memory_natural_check.py --repo $repo --strata --output .runtime/expanded.json
python ../cmark-go/verify_reading.py --strata
```

## 移植与协作边界

配套的 Go 工程用 [ccgo/v4](https://pkg.go.dev/modernc.org/ccgo/v4) 将 34 个 C 编译单元转为 Go，手写流式接口、AST 快照和命令行。Windows x64 构建关闭 cgo。C 参考程序和最初的移植版均未通过扩展第 25 例，修复脚注标签截断后，Go 版上游 9 组测试通过 3,570 项、跳过 6 项。另有六格式 186 组、命令行 26 组、模型合成 48 组差分检查。底层 API 用例只覆盖部分操作。

真实源码只交给本机。Qwen4 对照验证三条跨文件调用，匿名互调示例交给 GPT-6.2-Sol 做阶段排序，Kimi K3.2-Flash 生成四例，GPT-6.1-Terra 复核并补四例。两条 OpenAI 路由均经回环 10808。报告中的费用为网关配置估算，Kimi 订阅用量单独计算。模型输出均只作数据。静态计划未自动执行，移植工作由工具链和单独实现的 Go 代码完成。
