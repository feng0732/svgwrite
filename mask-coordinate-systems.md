# SVG 遮罩坐标系：`maskUnits` 与 `maskContentUnits` 在非方形目标上的缩放分析

> 基于本仓库 svgwrite 1.4.3（`svgwrite/version.py:31`，`version = (1, 4, 3, 'release')`）源码与实际运行输出。
> 文中所有数值结果均由脚本实际生成验证，复现脚本放在 `/tmp/mask-demo-411/`（`build_mask_demo.py`、`reuse_demo.py`、`percent_demo.py`、`camelcase_demo.py`），运行方式 `python3 -I <脚本>`。

---

## 1. 问题设定：一个遮罩，两个非方形目标

遮罩（`<mask>`）里有两套互相独立的坐标系，分别由两个属性控制：

| 属性 | 控制谁的坐标系 | SVG 1.1 规范默认值 |
|---|---|---|
| `maskUnits` | 遮罩**区域矩形** `x / y / width / height`（离屏缓冲区的裁切矩形） | `objectBoundingBox` |
| `maskContentUnits` | 遮罩**内部图形**（`<circle>` 等子元素）所在的坐标系 | `userSpaceOnUse` |

关键点是：这两个属性可以分别取值，组合出 4 种情况。当目标不是正方形（宽高比 ≠ 1）时，`objectBoundingBox` 会把目标的宽和高分别映射到单位区间 `[0,1]`，于是 **x 方向和 y 方向的"1 个单位"物理长度不同**，圆形会被拉成椭圆。

本文在同一文档里放两个尺寸不同、但同为 2:1 非方形的目标矩形，让它们通过 `mask="url(#id)"` 引用**同一个** `<mask>`：

- 目标 T1：`rect x=0 y=20 width=200 height=100`，包围盒 bbox₁ = (0, 20, 200, 100)
- 目标 T2：`rect x=0 y=150 width=100 height=50`，包围盒 bbox₂ = (0, 150, 100, 50)

并构造一对"互换"的遮罩：

- **M1（默认组合，属性在 XML 里省略）**：`maskUnits=objectBoundingBox` + `maskContentUnits=userSpaceOnUse`
  区域 `x=0 y=0 width=1 height=1`（无单位数 = 分数），内部一个用户空间白圆 `cx=100 cy=50 r=30`。
- **M2（显式互换）**：`maskUnits=userSpaceOnUse` + `maskContentUnits=objectBoundingBox`
  区域 `x=0 y=0 width=150 height=100`（绝对用户单位），内部一个包围盒空间白圆 `cx=0.5 cy=0.5 r=0.25`。

实际生成的 XML（`build_mask_demo.py` 输出，属性按字母序排列）：

```xml
<defs>
  <mask height="1" id="maskA" width="1" x="0" y="0">
    <circle cx="100" cy="50" fill="white" r="30" />
  </mask>
  <mask height="100" id="maskB" maskContentUnits="objectBoundingBox"
        maskUnits="userSpaceOnUse" width="150" x="0" y="0">
    <circle cx="0.5" cy="0.5" fill="white" r="0.25" />
  </mask>
</defs>
<rect fill="teal"   height="100" mask="url(#maskA)" width="200" x="0"   y="20"  />
<rect fill="orange" height="50"  mask="url(#maskB)" width="100" x="0"   y="150" />
```

注意 M1 序列化后**根本没有** `maskUnits` / `maskContentUnits` 字样——svgwrite 不写默认值，默认行为完全交给渲染器按规范补全（见第 6 节源码路径）。

---

## 2. 两个坐标系各自的数学映射（独立推导）

设目标包围盒为 `bbox = (bx, by, bw, bh)`，本问题里 `bw ≠ bh`。

### 2.1 区域矩形（由 `maskUnits` 决定）

区域矩形 `(x, y, width, height)` 先被换算成当前用户坐标系下的绝对矩形 `R`，遮罩离屏缓冲区在 `R` 之外的部分不参与合成（规范：区域矩形与目标自身裁切路径取交集）。

**`maskUnits = objectBoundingBox`（默认）** —— 区域值是 bbox 的分数/百分比，x、y 用各自轴向的 bbox 尺寸缩放：

```
R.x      = bx + x·bw
R.y      = by + y·bh
R.width  = width·bw
R.height = height·bh
```

由于 `bw ≠ bh`，区域里写 `width=1, height=1` 得到的是一个和目标同形状的非方形矩形，而不是单位正方形。百分比（如 `width="120%"`）等价于 `1.2·bw`，与无单位数 `1.2` 在该模式下数值含义相同。

**`maskUnits = userSpaceOnUse`** —— 区域值就是引用遮罩时所在用户坐标系里的绝对长度，**完全不经过 bbox**：

```
R = (x, y, width, height)      # 原样使用
```

### 2.2 内部图形（由 `maskContentUnits` 决定）

遮罩子元素的坐标先在其内容坐标系中表达，再换算到用户坐标系。

**`maskContentUnits = userSpaceOnUse`（默认）** —— 内容坐标 = 用户坐标，无额外变换：

```
用户坐标点 = 内容坐标点
```

**`maskContentUnits = objectBoundingBox`** —— 内容坐标系以 bbox 为基准建立：原点平移到 `(bx, by)`，x 轴单位向量长度取 `bw`、y 轴单位向量长度取 `bh`。对内容点 `(ux, uy)`：

```
用户x = bx + ux·bw
用户y = by + uy·bh
```

对一个内容圆 `(cx, cy, r)`，其 x、y 半径被分别乘以 `bw`、`bh`；当 `bw ≠ bh` 时它在用户空间变成**椭圆**：

```
椭圆中心 = (bx + cx·bw, by + cy·bh)
x 半径   = r·bw
y 半径   = r·bh
```

两套映射是**串联**关系：内部图形先按 `maskContentUnits` 落到用户空间，再被按 `maskUnits` 算出的区域矩形 `R` 裁切。两个属性互不读取对方的值。

---

## 3. 数值例子：四种组合的实际换算结果

`reuse_demo.py` 让 M1、M2 分别套到 T1、T2 上（共 4 种组合），脚本实际打印的换算结果：

### 3.1 M1 = `objectBoundingBox` 区域 + `userSpaceOnUse` 内容

| | 套到 T1（bbox 200×100） | 套到 T2（bbox 100×50） |
|---|---|---|
| 区域矩形 R（`0,0,1,1` 换算） | (0, 20) 尺寸 **200×100** | (0, 150) 尺寸 **100×50** |
| 内部白圆 `cx=100 cy=50 r=30` | 用户空间恒为中心 (100,50)、半径 30 的**正圆** | 同一个正圆，中心仍是 (100,50)、半径仍 30 |
| 圆相对目标的位置 | 圆心落在 bbox₁ 内偏右（bbox₁ 横向 0–200） | 圆心 x=100 已在 bbox₂（横向 0–100）**右边界上**，大半圆落在区域外被裁掉 |

解读：区域随目标缩放（每个目标都被同形状的区域完整覆盖），但内部图形钉死在用户坐标 (100,50)，**不跟着目标走**。目标一缩小，同一个圆相对目标就"偏移、出界"了。

### 3.2 M2 = `userSpaceOnUse` 区域 + `objectBoundingBox` 内容

区域 `0,0,150,100` 对两个目标换算结果**完全相同**：R = (0, 0) 尺寸 **150×100**（与 bbox 无关）。

内部圆 `cx=0.5 cy=0.5 r=0.25` 的实际输出：

| | 套到 T1（bbox 200×100） | 套到 T2（bbox 100×50） |
|---|---|---|
| 椭圆中心 | (0+0.5·200, 20+0.5·100) = **(100, 70)** | (0+0.5·100, 150+0.5·50) = **(50, 175)** |
| x / y 半径 | 0.25·200 = **50**，0.25·100 = **25** | 0.25·100 = **25**，0.25·50 = **12.5** |
| 形状 | 椭圆（2:1 拉伸），且中心始终在目标正中 | 同样 2:1 的椭圆，同样居中 |
| 区域裁切 | bbox₁（到 x=200）比 R（到 x=150）宽，目标右段 50px 落在区域外 → 被裁 | bbox₂ 整体在 R 内（100≤150、200 区间内 150–200 也在 R 的 y 0–100 之外，见下） |

注意 T2 的 y 区间是 150–200，而 R 的 y 只到 100：**整个 T2 都在遮罩区域之外，被区域矩形整体裁掉**（这正是 `userSpaceOnUse` 区域不随目标移动的直接后果——同一个固定矩形对换了位置的小目标可能完全失效）。脚本输出与该结论一致：

```
== M2 on target bbox x=0 y=20  w=200 h=100 ==
mask region (userSpaceOnUse): rect=(0.0,0.0) size=(150.0,100.0) [independent of target]
content circle: bbox-space (.5,.5) r=.25 -> user center=(100.0,70.0), radii=(50.0,25.0) -> ELLIPSE
== M2 on target bbox x=0 y=150 w=100 h=50 ==
mask region (userSpaceOnUse): rect=(0.0,0.0) size=(150.0,100.0) [independent of target]
content circle: bbox-space (.5,.5) r=.25 -> user center=(50.0,175.0), radii=(25.0,12.5) -> ELLIPSE
```

### 3.3 四种组合速查（含另两种对称情况）

| 组合 | 区域矩形 R 随目标变化？ | 内部图形随目标变化？ | 非方形目标上的形状 |
|---|---|---|---|
| `maskUnits=objectBoundingBox` + `maskContentUnits=userSpaceOnUse`（双默认 M1） | 是，按 bbox 缩放 | 否，钉在用户坐标 | 内部正圆不变形，但可能相对目标出界 |
| `maskUnits=userSpaceOnUse` + `maskContentUnits=objectBoundingBox`（M2） | 否，固定矩形 | 是，按 bbox 缩放并平移 | 圆被拉成椭圆，始终居中 |
| 两者都 `objectBoundingBox` | 是 | 是 | 区域与内容都随 bbox 变，椭圆 |
| 两者都 `userSpaceOnUse` | 否 | 否 | 遮罩整体像一块固定模板，与目标尺寸/位置完全无关 |

---

## 4. 同一遮罩复用时，哪些结果随目标变化

把"同一份 `<mask>` XML 被两个不同尺寸目标引用"时的变化项拆开：

**随目标变化的量（凡是走 `objectBoundingBox` 的那一侧）：**

1. 区域矩形的绝对位置与尺寸——仅当 `maskUnits=objectBoundingBox`。M1 对 T1 给出 200×100、对 T2 给出 100×50。
2. 内部图形的绝对坐标、尺寸——仅当 `maskContentUnits=objectBoundingBox`。M2 的圆对 T1 是中心 (100,70)、半径 (50,25) 的椭圆；对 T2 是中心 (50,175)、半径 (25,12.5) 的椭圆。
3. 非方形带来的轴向拉伸比——`objectBoundingBox` 内容坐标系的 x/y 单位长度分别是 `bw`/`bh`，宽高比 2:1 意味着同样的 `r=0.25` 在两个轴向上物理半径差一倍。
4. 可见范围（区域 ∩ bbox 的交集）——即使区域本身固定（`userSpaceOnUse`），目标 bbox 一变，交集也变，T2 因此在 M2 下整体落到区域外。

**不随目标变化的量（凡是走 `userSpaceOnUse` 的那一侧）：**

1. 区域矩形的绝对数值——`maskUnits=userSpaceOnUse` 时 R 恒为 (0,0,150,100)，两个目标完全一样。
2. 内部图形的用户空间几何——`maskContentUnits=userSpaceOnUse` 时白圆恒为 (100,50) r=30 的正圆，不缩放、不平移、不变形。
3. XML 源文件本身——引用是 `url(#id)` 形式的 FuncIRI，同一个 `<mask>` 元素在 DOM 里只有一份，被任意多个目标共享，源码字节不随目标改变。

一句话总结复用规律：**`objectBoundingBox` 让对应那一层"贴着目标缩放"，`userSpaceOnUse` 让对应那一层"钉在画布上"；两层各自由独立属性选择，所以可以出现"区域跟着目标走、内容不跟"（M1）或反过来（M2）。**

---

## 5. 遮罩可见性的两个额外机制（数值例子容易漏掉的部分）

1. **区域矩形是硬裁切。** 遮罩内容即使画得很大，超出 `R` 的部分不进入离屏缓冲区。M2 下 T2 整体位于 R 的 y 范围（0–100）之外，所以无论内部白圆怎么画，T2 都不可见。
2. **遮罩靠亮度+透明度转 alpha，不是靠几何本身。** 渲染器取遮罩像素的 luminance（`mask-type: luminance` 为 SVG1.1 默认行为）合成 alpha：白色 → 完全不透明（目标可见），黑色 → 完全透明（目标被遮掉）。因此演示里内部矩形/圆必须显式 `fill='white'`。svgwrite 不会替你填色，而 SVG 图形默认 `fill` 是**黑色**——若忘了写 `fill='white'`，遮罩内容默认黑，目标会整片消失。这与 `clipPath`（只看几何轮廓、不看颜色，见 `svgwrite/masking.py:13-28` 的类注释）有本质区别。

---

## 6. svgwrite 源码：默认值从哪来、属性怎么校验、XML 怎么序列化

### 6.1 `Mask` 类本身不持有任何默认值

`svgwrite/masking.py:32-50`：

```python
class Mask(BaseElement):
    elementname = 'mask'

    def __init__(self, start=None, size=None, **extra):
        super(Mask, self).__init__(**extra)
        if start is not None:
            self['x'] = start[0]
            self['y'] = start[1]
        if size is not None:
            self['width']  = size[0]
            self['height'] = size[1]
```

构造函数只做两件事：把 `start` 二元组写进 `x/y`、把 `size` 二元组写进 `width/height`，其余属性（含 `maskUnits`、`maskContentUnits`）走 `**extra`。**代码里没有任何 `objectBoundingBox` / `userSpaceOnUse` 字面量默认值**——这两个默认值是 SVG 规范给渲染器的约定，svgwrite 选择"不写属性"来表达默认。实测空遮罩序列化结果：

```
BARE: <mask />
```

规范默认值在仓库文档 `doc/classes/masking.rst` 中写明：`maskUnits` "Default is 'objectBoundingBox'"、`maskContentUnits` "Default is 'userSpaceOnUse'"；几何默认 `x/y='-10%'`、`width/height='120%'`（同样只存在于规范/文档，构造器不主动写入，所以 `Mask()` 输出里看不到它们）。

### 6.2 合法枚举值由数据表 + 校验器约束

允许的两个枚举字符串在 `svgwrite/data/full11.py:417-422` 声明：

```python
'maskContentUnits': SVGAttribute('maskContentUnits', anim=True,
    types=empty_list,
    const=frozenset(['userSpaceOnUse', 'objectBoundingBox'])),
'maskUnits': SVGAttribute('maskUnits', anim=True,
    types=empty_list,
    const=frozenset(['userSpaceOnUse', 'objectBoundingBox'])),
```

`<mask>` 元素允许携带的属性白名单在 `svgwrite/data/full11.py:1280-1283`：`x, y, width, height, maskUnits, maskContentUnits, id, class, style, ...`。

赋值链路：`BaseElement.__setitem__`（`svgwrite/base.py:156-167`）在 `debug=True` 时调用 `validator.check_svg_attribute_value`；`Full11Validator` 继承自 `Tiny12Validator`（`svgwrite/validator2.py:54-79`），先查属性名是否在元素白名单，再用 `_check_svg_value` 比对 `const` 枚举集合，不匹配抛 `TypeError`。实测：

```
>>> Mask(debug=True)['maskUnits'] = 'pixelSpace'
TypeError: 'pixelSpace' is not a valid value for attribute 'maskUnits' at svg-element <mask>.
```

两个重要边界（均实测）：

- **debug 关闭即跳过校验**：`Mask(debug=False)` 后写入 `'pixelSpace'` 会被原样序列化（`<mask maskUnits="pixelSpace" />`），错误留到渲染器才暴露。
- **下划线 kwargs 的坑**：`BaseElement.update`（`base.py:72-85`）会把 `_` 统一替换成 `-`，所以写 `mask_units=...` 会变成非法属性名 `mask-units` 并抛 `ValueError: Invalid attribute 'mask-units'`；必须用驼峰原名 `maskUnits='userSpaceOnUse'`（驼峰不含下划线，原样透传，实测输出 `<mask maskContentUnits="objectBoundingBox" maskUnits="userSpaceOnUse" />`）。
- tiny 1.2 profile 的数据表 `svgwrite/data/tiny12.py` 中没有 `mask` 元素条目，遮罩是 full/basic profile 能力。

### 6.3 工厂、引用与序列化路径

**创建路径**：`Drawing` 混入 `ElementFactory`（`svgwrite/drawing.py:33`）；`ElementFactory.__getattr__` 按名查 `factoryelements` 表（`svgwrite/elementfactory.py:49` `'mask': masking.Mask`），经 `ElementBuilder.__call__`（同文件 59-68 行）注入 `factory` 参数，使新对象继承 Drawing 的 debug/profile。典型用法 `dwg.mask(...)` 再 `dwg.defs.add(...)`（`Defs` 见 `svgwrite/container.py:51-56`）。

**引用路径**：目标元素上设置表现属性 `mask`，其类型在 `full11.py:414-416` 声明为 `FuncIRI`（附加常量 `none/inherit`）。引用字符串由 `BaseElement.get_funciri`（`base.py:139-145`）生成：`"url(#%s)" % id`；id 由 `get_id()`（`base.py:121-129`）在缺失时经 `AutoID.next_id`（`svgwrite/utils.py:202-218`）自动生成，格式 `id1, id2, ...`。演示里手动给了 `id='maskA'`，目标上即出现 `mask="url(#maskA)"`。

**序列化路径**：

1. `BaseElement.tostring()`（`base.py:181-191`）→ `get_xml()`（`base.py:201-219`）。
2. `get_xml` 用 `svgwrite/etree.py` 里 monkeypatch 过的标准库 `xml.etree.ElementTree` 建元素；遍历 `self.attribs` 时用 `sorted(...)` 按属性名字典序输出（这就是 XML 里 `height` 排在 `id` 前、`maskContentUnits` 排在 `maskUnits` 前的原因），并过滤 `None` 与空串（`base.py:210-215`）——这也是未指定的几何/单位属性完全不出现在 XML 里的直接机制。
3. 值经 `value_to_string`（`base.py:221-232`）转字符串：int/float 走 `str()`，所以区域写 `size=(1, 1)` 输出 `width="1" height="1"`，写字符串 `'120%'` 则原样输出 `width="120%"`（`percent_demo.py` 实测两种都通过 length 类型校验）。
4. 子元素递归 `element.get_xml()` 挂到同一棵树（`base.py:217-218`），遮罩里的 `<circle>` 由此嵌套输出。
5. 落盘走 `Drawing.write`（`drawing.py:86-112`），先写 XML 头，可选 `pretty_xml`（`utils.py:221` 起）缩进，再写整棵树；`Drawing.get_xml`（`drawing.py:59-73`）额外注入 `xmlns`、`baseProfile`、`version`。

---

## 7. 工程结论与使用建议

1. 想要"遮罩随每个目标等比缩放、内部形状保持相对位置"——用默认的 `maskUnits=objectBoundingBox`，并把 `maskContentUnits` 也设成 `objectBoundingBox`；但非方形目标上内容会被非均匀拉伸，正圆需改用 `ellipse` 或接受变形。
2. 想要"一块固定模板遮多个目标、几何绝对不变形"——两个属性都用 `userSpaceOnUse`，并确保区域矩形覆盖所有目标的 bbox，否则会出现 M2/T2 那样整体落在区域外的空遮罩。
3. M1 这类"区域跟随、内容固定"的组合适合在用户坐标系里放一个固定光源/光斑，给不同位置的目标加高光；复用前要核对固定内容是否仍落在最小目标的 bbox 内。
4. 在 svgwrite 里写单位属性必须用驼峰原名 `maskUnits=` / `maskContentUnits=`，不要用下划线写法；保持 `debug=True` 让枚举拼写错误在构造期就以 `TypeError` 暴露，而不是带着非法值写进 SVG。
5. 内部图形显式给 `fill='white'`（或其它亮色），否则默认黑色填充会让遮罩等效为全透明。
