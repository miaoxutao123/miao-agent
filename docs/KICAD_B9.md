# Beta 9 · KiCad 单板机械匹配验证

本轮使用本机 KiCad CLI 10.0.8 校验一块与合成面板同尺寸的机械模板。模板只有板框、四个非金属化通孔和机械标注，没有电气原理图、电子元件或走线。未核对制造商板材、孔公差、电气或装配要求，禁止用于生产。

[复测脚本](../scripts/kicad_panel_b9.py)核对 Visio 尺寸与孔距、Chrome 预览实际回读的编号、Blender 回执及二进制 STL 摘要。脚本从三角网格重新取尺寸，在每个孔的上下表面分别识别 96 个不同的圆周顶点，再生成 KiCad 原生 `.kicad_pcb` 文件。所有尺寸以毫米计。

| 校验项 | 结果 |
|---|---|
| 外轮廓与厚度 | 120 × 80 × 4 |
| 孔中心距 | 横向 90，纵向 50 |
| 中心坐标 | 板中心为原点，四组 (±45, ±25) |
| 钻孔坐标 | 左上角为原点，X 向右 15 或 105，Y 向下 15 或 65 |
| 孔径 | 4 个直径 6 的 NPTH |
| KiCad DRC | 默认规则下零违规，零未连接项，不含原理图一致性检查 |

KiCad 实际加载模板并输出板框 SVG、Excellon 钻孔文件、板体 STEP 和 JSON 格式 DRC。SVG 按闭合板框的实际路径校验尺寸，钻孔数量以 Excellon 点位为准。STEP 除四个半径 3 的柱面外，还要在上下表面分别找到四个直径 6 的圆边和外轮廓八个角点。STEP 以底面 Z=0 为基准，Blender 以板厚中心为基准。

首版板体 STEP 仅有 3.93 毫米厚，原因是两个 0.035 毫米的铜层在仅导出基材时未包含。本模板将两层铜厚设为零并显式定义 4 毫米介质，重新验证两面高度差。该处理仅适用于无铜机械匹配模板。

## 复跑

在源码目录准备前序实测的 `office.json`、`browser.json`、`engineering.json` 与 `Panel.stl`，指定新的输出目录。默认查找本机 KiCad 10.0 安装路径，也可用 `--cli` 指定已安装的可信程序。

```powershell
.\.venv\Scripts\python.exe scripts/kicad_panel_b9.py --folder .runtime/b9-chain --output .runtime/b9-kicad-recheck
```

交付文件为 `Panel.kicad_pcb`、`Panel.svg`、`Panel.drl`、`Panel.step`、`drc.json` 与 `kicad.json`。最后一项记录输入和输出摘要。测试走 KiCad 原生 CLI，不涉及编辑器界面操作或任何用户工程。
