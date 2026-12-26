# RC1 · 通用 Visio 与 Blender 适配器

[应用入口](../scripts/rc_apps.py)接收一条结构化请求，调用一次指定的应用操作。规划器决定调用顺序、命名和参数。适配器没有跨应用业务流程，也不依赖评测数据。每次核验返回实际文件摘要与原生测量值。宿主需另行判断这些结果是否符合自然语言目标。

## 接入

使用具备 pywin32 的本机 Python 3.11 或更新版本。在仅供当前任务使用的已存在目录中工作，先由宿主取得操作许可。Visio 使用已安装的桌面版，启动独立不可见的 COM 实例。Blender 默认使用 Windows 标准安装目录内的 5.3 版。宿主可在进程环境的 `MIAO_BLENDER` 指定其他可信的绝对程序路径，实际兼容性需要另行验证。不要向应用进程传入供应商密钥。

```powershell
python -B -X utf8 scripts/rc_apps.py --root "专用任务目录"
```

调用者将一份 UTF-8 JSON 经标准输入送入并关闭输入。标准输出只有一个 JSON 对象。成功以 `ok=true` 判断。失败时关注 `error`，不要把应用异常当作批准变更或重放的依据。也可以在同一 Python 环境调用 `scripts.rc_apps.execute(root, request)`。

| action | 请求 | 产物 |
|---|---|---|
| `visio_write` | `name` 和 `items` | 可编辑 VSDX，写入后重开测量 |
| `visio_inspect` | `name` | 从 VSDX 重新测量，默认额外生成 SVG |
| `blender_write` | `name` 和 `items` | 可编辑 BLEND，写入后重开测量 |
| `blender_inspect` | `name` | 从 BLEND 重新测量，默认额外生成 PNG 和 STL |

`name` 是不带扩展名的文件名。它和对象 `id` 均支持英文、数字、基本汉字、下划线、短横和内部空格，最长 60 个 UTF-8 字节。每个文件内的 ID 忽略大小写后仍须唯一。以一批 `items` 提交多个对象，避免逐个启动应用。

`preview` 控制 SVG 或 PNG，`stl` 仅适用于 Blender。写入时默认不导出，已生成的衍生文件会在更新原件时一并刷新。检查操作不修改原件，但默认会写出衍生文件，需只读时将相关开关设为 false。返回 `files` 和 `sha256` 列出本次涉及的产物。

## 图元和坐标

全部几何单位为毫米。X 向右、Y 向上，Blender 使用右手坐标，Z 为高度方向，场景比例为每单位 0.001 米。Visio 的逻辑原点位于自动调整后的页面中心。读取外部测量数据时须减去半页宽高。线用起点、终点，其他图元都用中心坐标。支持负坐标。

| 应用 | kind | 必填几何字段 |
|---|---|---|
| Visio | `rect` | x、y、w、h |
| Visio | `circle` | x、y、d |
| Visio | `line` | x、y、x2、y2 |
| Visio | `label` | x、y、w、h、text |
| Blender | `box` | x、y、z、w、h、t，后三项分别是 X、Y、Z 方向的尺寸 |
| Blender | `cylinder` | x、y、z、d、t，直径 d，高度 t |

每项另需 `id` 和 `kind`。可选 `color` 为 sRGB 格式 `#RRGGBB`，用于图形填充、线条颜色、独立标签文字或 Blender 材质基色。Visio 的任意图元均可设居中文字 `text` 和磅值 `size`。Blender 可设 `holes`，每项为 `{x,y,d}`，孔中心使用场景绝对 XY 坐标。孔贯穿 Z 方向，不得相交或穿越外壁。圆柱和切孔采用 96 边离散。模型回执 `solids` 含欧拉示性数、封闭流形检查及每个对象的体积。多个物件相交时，体积不可直接视为合并实体的净体积。

尺寸范围为 0.01 至 5000 毫米，坐标绝对值不超过 5000。每个文件最多 200 个对象，每物件最多 48 个孔，整场景最多 120 个孔。建模内核和数值精度仍可能限制极小特征。

## 更新与回读

`mode=replace` 为默认写入模式，整份替换当前适配器管理的同名文件。`mode=patch` 按已有 ID 更新提供的字段，可通过 `remove` 指定删除哪些对象。新增对象或更换种类需要完整参数。修改通过在私有暂存区重建受管文档完成，原文件有外部编辑时拒绝操作。以下请求演示部分字段修改，需先创建同名图纸与对应对象。

```json
{"action":"visio_write","name":"草图","mode":"patch","items":[{"id":"图题","text":"修订说明"}]}
```

Visio 通过 ShapeSheet 查询尺寸、形状类别、颜色与文字，保存时清除 Office 作者信息。Blender 从重开的网格侧面恢复截面与孔位，测量材质和顶点。对象尺寸与坐标按 0.01 毫米核对，颜色、ID 和文字按原值核对。校验成功后逐文件发布。单个文件用替换写入，不保证文件组在机器断电时整体原子提交。遇到中断应先核对摘要。

`.rc-apps` 保存更新所需的明文图元和文件摘要。宿主应将此目录保留为私有状态，禁止模型或其他工具直接改写，并串行调度同目录内的操作。只接收本适配器在专用目录创建并持有摘要的原件。不要将未知来源的文件及清单放入该目录。大型工程、任意已有 Office 文件或用户自带 Blender 脚本不属于此接口范围。

## 独立合成复测

```powershell
python -B -X utf8 scripts/rc_apps_check.py --app visio
python -B -X utf8 scripts/rc_apps_check.py --app blender
```

[合成测试](../scripts/rc_apps_check.py)在各自临时目录执行新增、局部修订、移除、重开、导出及外部变更检查。已在 Visio 16.0 和 Blender 5.3.0 验证。通过表示这些基础操作的读回结果符合合成输入，不能推断模型规划的可靠性或生产可用性。
