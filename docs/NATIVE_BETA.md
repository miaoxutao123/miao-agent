# Go、Rust 与 Blood 原生批处理验证

这组测试回答两个问题。移植的四个函数能否组成实际处理管线，并与 Go 标准库逐字节一致？在同一台 Windows x64 机器上，从启动程序到完整读回结果各需多久？

[源码与许可](../ports/native/NOTICE.txt)和[复测脚本](../scripts/native_beta.py)可单独交付。Rust 和 Blood 复用 v0.20.0 经审查的四个数值函数，Blood 文件增加了包命名空间。主程序与裁剪、亮度处理模块分别手写。范围覆盖 Go 标准库的部分图像与日期行为，未覆盖整套标准库。此测试不调用模型，也不计入自主编码成功率。

## 一次复测

在仓库根目录使用 Python 3.11+ 和已配置的 Windows x64 工具链。实测为 Python 3.14.6、Go 1.27.5、Rust 1.100.1 的 GNU 工具链、Blood 0.0.23 和 LLVM-MinGW Clang 23.1.8。

1. 让 `go.exe`、`rustc.exe` 和 MinGW-w64 的 `gcc.exe` 在当前 PowerShell 的 PATH 中可用。使用含标准库源码和测试资源的 Go 发行版。若使用 rustup，请在当前会话选中 GNU 工具链。
2. 依照 [Blood 工具说明](BLOOD.md)将完整发行目录放入 `.runtime/blood20`。脚本校验 `blood.exe` 的 SHA-256。LLVM-MinGW 需要 `x86_64-w64-windows-gnu` 目标及 synchronization 导入库。
3. 运行以下命令。若 Clang 不在 PATH 中，将 `--clang` 的参数换成本机 LLVM-MinGW 的 `clang.exe` 绝对路径。

```powershell
python scripts/native_beta.py --clang (Get-Command clang.exe).Source --output .runtime/beta-native.json
```

工具只编译固定摘要的源码副本。程序收到测试字节和最小系统环境，临时工作目录在退出时清理。Go 编译缓存留在 `.runtime/beta-native-gocache`。这是本机可信代码验收，临时目录没有操作系统沙箱的隔离能力。调整源码后先审查完整变更，再更新脚本中的 `SOURCE_PIN`。摘要按排序后的相对路径、空字节、LF 规范化内容、空字节逐个拼接计算。

## 相同的输入和计算

每个可执行程序从标准输入读取一批记录。每帧依次包含大端 16 位年份、月、日、四个各加 64 的单字节矩形坐标和 128 × 96 的 RGB24 像素。日期限定为有效公历日期，矩形允许反向、相切、为空或越过边界。每帧输出两个大端 16 位整数，分别为年内日序和裁剪面积，随后逐行输出裁剪后的 RGB24 像素。空输入正常返回，末帧不完整时返回 2 且无输出。

| 环节 | Go 参考程序 | Rust 与 Blood |
| --- | --- | --- |
| 批次读写 | `go/main.go` | `rust/main.rs`、`blood/main.blood` |
| 日期与裁剪 | `time.Date`、`YearDay`、`image.Rect`、`Intersect` | `year_day`、`intersection_area` 与各自的 `render` |
| 颜色管线 | `color.RGBToYCbCr`、`color.YCbCrToRGB` | `rgb_ycc`、`ycc_rgb` 和亮度截断 |

年内日序决定亮度偏移 `day % 63 - 31`。每个保留像素经 RGB 到 YCbCr 转换后，只修改亮度并限制到 0–255，再转回 RGB。Python 独立核对 Go 结果的日序、矩形面积和输出总长度。Rust 与 Blood 的全部输出直接与 Go 字节串比较。

- **行为验收**使用种子 206 的 53 帧，含 1900、2000、2100 与 2400 年的日期边界。输出 389,941 像素，共 1,170,035 字节。脚本还在各自的临时副本中把亮度偏移增加一级，重新编译两个完整程序。两项负例都能正常运行且元数据正确，均从偏移 4 起出现差异，各有 1,101,824 个错误字节。
- **合成批次**使用种子 1079 的 384 帧，混合渐变色卡与伪随机像素。
- **标准库图像批次**由独立的 `fixture/main.go` 在计时前解码本机 Go 随附的 `src/image/testdata/video-001.png`。从同一张 150 × 103 图像依次取出全部 23 × 8 个不同位置的窗口并循环取样，复用合成批次的 384 组日期和矩形。测试图像只在本机读取，未随源码包分发。

两批各输入 14,158,848 字节，输出 2,929,283 像素，共 8,789,385 字节。下表供复测时核对。

| 负载 | 输入 SHA-256 | 输出 SHA-256 |
| --- | --- | --- |
| 合成 | `1b78ce1aa84a44674421e7c7768287c13ef480b0a4fd92a9b1629c59ac61ca57` | `bb4d166e1df9326415dbd56470c69eab185b50e986395a2bfbe13dca7ff1b3ec` |
| 标准库图像 | `d7d8264e9f10374a515753ea4c23adace608f1d48df9d126739a1ac6289eaa53` | `8f29e54d18b5ae1232486b610aee6d3c679988d0773bfc13fa8f49a9d52b0eef` |

## 原生构建和计时边界

Go 使用默认优化和 `-trimpath`，关闭 CGO。Rust 选择 `-C opt-level=2`。Blood 用 `build tiles.main --release --emit ir` 生成本次实测的 33 个 LLVM IR 分片，含入口、业务逻辑和运行时。LLVM-MinGW Clang 使用 `-O2` 编译全部原始分片。Clang 采用 Windows GNU 目标覆盖 IR 中的 MSVC 目标三元组，最后通过 `-lsynchronization` 解析 Windows 等待与唤醒函数。未替换入口、未裁出单独内核，也未使用虚拟机。Rust 和 Blood 链接时都关闭 PE 时间戳写入。脚本会核对三个 x86-64 PE 文件并实际启动它们。各编译器的优化开关含义不同，测试没有假定机器码具有相同优化效果。

每种负载先单独运行一次 Go 建立参考结果。之后每个实现预热 2 次、测量 9 次，按轮循环左移 Go、Rust、Blood 的执行顺序，串行运行。每次计时从新进程启动前开始，直到输入全部送入、输出与错误流读完且进程退出。构建、生成输入、解码 PNG 和 Python 比对都在计时之外。每次预热和测量均重新比对原始输出。

回执的 `benchmark` 和 `image_benchmark` 分别记录两种负载。`samples_ns` 是每轮耗时，`median_ms` 是中位数，`time_over_go` 是相对 Go 的中位耗时比，`output_mpix_per_s` 按实际输出像素计算。`build`、`source_files` 和 `executables` 保存版本、参数和哈希。并行推理、后台测试及操作系统调度都会影响整进程时间。比较时请分别标明负载环境，保留全部样本。这些数字只能描述本机批处理的端到端耗时。

移植涉及 Go 的 `image/color/ycbcr.go`、`image/geom.go` 和 `time/time.go`。源码与二进制再分发均应保留 [Go 版权及许可](../ports/native/GO-LICENSE.txt)与[来源说明](../ports/native/NOTICE.txt)。
