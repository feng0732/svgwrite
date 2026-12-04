# animateMotion：同一条椭圆弧的正向 / 反向运动与朝向

本文以 svgwrite 1.4.3 的实际序列化结果为例，说明编辑者在查看生成过的 SVG 时，如何从 XML 本身读出三件事：

1. `path`（运动路径）绑定在哪个节点；
2. `keyPoints` / `keyTimes`（沿路径的位置采样）绑定在哪个节点；
3. `rotate` 的取值如何决定图形朝向。

报告刻意把**源码能保证的结构**与**必须由渲染器解释的行为**分开。前者是 svgwrite 序列化后必然出现在 XML 里的事实；后者是 XML 语义规定的、但 svgwrite 既不计算也不校验的部分。文中的角度都由几何推导得出，用具体弧段验证过。

示例文件：`animation-orientation-example.svg`（与本报告同目录，由 svgwrite 生成）。

---

## 1. 示例 XML

```xml
<?xml version="1.0" encoding="utf-8" ?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:ev="http://www.w3.org/2001/xml-events"
     xmlns:xlink="http://www.w3.org/1999/xlink" baseProfile="full" height="600"
     version="1.1" width="320">
  <defs>
    <path d="M -10 -8 L 10 0 L -10 8 Z" fill="black" id="arrow"/>
  </defs>
  <path d="M 40 120 A 110 60 0 0 1 260 120" fill="none" id="guide-fwd" stroke="#bbb" stroke-width="1"/>
  <use id="fwd" xlink:href="#arrow">
    <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze" keyPoints="0;0.5;1"
                   keyTimes="0;0.5;1" path="M 40 120 A 110 60 0 0 1 260 120"
                   rotate="auto" xlink:href="#fwd"/>
  </use>
  <path d="M 260 220 A 110 60 0 0 0 40 220" fill="none" id="guide-rev" stroke="#bbb" stroke-width="1"/>
  <use id="rev" xlink:href="#arrow">
    <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze" keyPoints="0;0.5;1"
                   keyTimes="0;0.5;1" path="M 260 220 A 110 60 0 0 0 40 220"
                   rotate="auto" xlink:href="#rev"/>
  </use>
  <path d="M 40 320 A 110 60 0 0 1 260 320" fill="none" id="guide-fwdrev" stroke="#bbb" stroke-width="1"/>
  <use id="fwdrev" xlink:href="#arrow">
    <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze" keyPoints="0;0.5;1"
                   keyTimes="0;0.5;1" path="M 40 320 A 110 60 0 0 1 260 320"
                   rotate="auto-reverse" xlink:href="#fwdrev"/>
  </use>
  <path d="M 260 420 A 110 60 0 0 0 40 420" fill="none" id="guide-revrev" stroke="#bbb" stroke-width="1"/>
  <use id="revrev" xlink:href="#arrow">
    <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze" keyPoints="0;0.5;1"
                   keyTimes="0;0.5;1" path="M 260 420 A 110 60 0 0 0 40 420"
                   rotate="auto-reverse" xlink:href="#revrev"/>
  </use>
  <path d="M 40 520 A 110 60 0 0 1 260 520" fill="none" id="guide-fixed" stroke="#bbb" stroke-width="1"/>
  <use id="fixed" xlink:href="#arrow">
    <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze" keyPoints="0;0.5;1"
                   keyTimes="0;0.5;1" path="M 40 520 A 110 60 0 0 1 260 520"
                   rotate="90"/>
  </use>
</svg>
```

（生成脚本用 `Drawing.save(pretty=True)`，属性顺序只需与 `BaseElement.get_xml()` 的排序一致；此处为便于阅读做了换行。）

箭头图形 `id="arrow"` 的几何是：原点在箭头中心，尖端指向 **+x**，即 `rotate="0"` 时箭头指向屏幕右侧。这一点是理解下文全部角度的前提。

---

## 2. 绑定关系：这些属性挂在哪个节点上

### 2.1 源码保证的结构

| 内容 | 所在节点 | 源码依据 |
| --- | --- | --- |
| 被移动的图形 | `<use id="fwd" xlink:href="#arrow">` 引用 `defs` 里的 `<path id="arrow">` | `container.Use.__init__` 调 `set_href`（`container.py:172-201`、`mixins.py:135-166`） |
| 运动路径 `path` | `<animateMotion>` 的**属性** | `AnimateMotion.set_value` 里 `self['path'] = path`（`animate.py:105-116`） |
| `keyPoints` / `keyTimes` | 同一条 `<animateMotion>` 上，两个并列属性 | `set_value` 写 `keyPoints`；`set_timing` 写 `begin/dur`；`keyTimes` 无专用方法，需 `am['keyTimes']=...` |
| 动画目标 | `<animateMotion xlink:href="#fwd">` 指向 `<use id="fwd">`，且该 `<animateMotion>` 是 `<use>` 的**子节点** | `AnimateMotion.__init__` → `Set.__init__(href=...)` → `set_href`（`animate.py:95-103`、`animate.py:23-30`） |
| 备选绑定方式 | 省略 `xlink:href`，把 `<animateMotion>` 直接作为 `<use>` 的子节点，即隐式“作用于父元素” | 文档字符串 `animate.py:99-102`：“else the target SVG Element is the parent SVG Element” |

四条 `<use>` 都采用“显式 href + 子节点”这一对双保险写法；`id="fixed"` 的那条故意**不写** `xlink:href`，演示隐式绑定的 XML 形态（见 §2.3）。

### 2.2 三类“href”不要混淆

XML 里有三种 `xlink:href`，编辑器缩略图或大纲面板常常把它们画在一起，但它们的作用完全不同：

1. `<use xlink:href="#arrow">`：**画什么**。引用被复用的图形。
2. `<animateMotion xlink:href="#fwd">`：**动谁**。引用要加动画的元素（这里是 `<use>` 自身，所以用它的 `id`）。
3. 若改用 `<mpath>`（本文 §3.4）：`<mpath xlink:href="#arcpath">` 引用**哪条路径**作运动轨迹，而不是“动谁”。

第 2 条把目标写成 `<use>` 自身，是合法且常见的写法：运动动画作用在 `use` 上，`use` 再按 transform 移动整个箭头。不要误以为 `animateMotion` 的 `href` 应当指向 `defs` 里的原始图形。

源码对这个目标绑定做了两件事：

- `XLink.update_id()` 在 `Use.get_xml()` 与 `Set.get_xml()` 时都会被调用（`mixins.py:159-166`，`container.py:199-201`，`animate.py:33-36`）。所以**用对象**传 href 时，目标元素后来改了 `id`，序列化会自动跟上：

  ```
  AnimateMotion(href=use_obj).tostring()  →  <animateMotion xlink:href="#moved" .../>
  ```

  但**用字符串**传 href（如 `href='#fwd'`）时，`update_id` 只把字符串原样写回，不会知道目标改过名 —— 生成后的 XML 仍写 `#fwd`。这是源码可以断言的行为，也是编辑器里“绑定看起来没错、实际指向不存在 id”的常见来源。

- 校验器只检查 `xlink:href` 是不是 `<use>` / `<animateMotion>` 的合法属性（`validator2.py:54-76`），**不检查被引用的 id 是否真的存在、是否与父节点自洽**。所以“绑定”在源码层面只是“把 id 字符串写对”，可达性由渲染器与文件本身决定。

### 2.3 不写 `xlink:href` 时

`id="fixed"` 这条只有 `<animateMotion ... rotate="90"/>`，没有 `xlink:href`。按源码文档，它的目标是父元素 `<use id="fixed">`。序列化层面没有任何额外标记，编辑器只能从 DOM 树位置（是否作为 `<use>` 的子节点）判断目标。源码能保证的是“没有 href 属性”；“作用于父元素”是规范语义，需渲染器解释。

---

## 3. `rotate` 数值与 `auto` / `auto-reverse` 如何影响朝向

### 3.1 三种取值的定义（来自本仓库文档，`doc/classes/animate.rst:130-160`）

- `rotate="<number>"`：**恒定角度**，在整个动画期间不变；“The rotation transformation is applied after the supplemental translation transformation that is computed due to the **path** attribute.”
- `rotate="auto"`：角度 = 运动路径的**方向切线角**（directional tangent vector）。
- `rotate="auto-reverse"`：角度 = 上述切线角 **+ 180°**。

两个关键点：

1. 旋转是**后乘**（post-multiply）到 CTM 上，且“applied after the supplemental translation”（`doc/classes/animate.rst:132-139`）。后乘的顺序意味着：先把目标平移到路径上的点，再在该点处的局部坐标系里旋转。由于箭头几何以自身原点为中心，绕的就是箭头自己的中心（也就是它当前落在路径上的那个点），而不是画布左上角的 (0,0)。这一点属于规范语义，XML 里只存了 `rotate` 关键字，并不描述旋转中心。
2. `rotate` 的数值 / 关键字是“角度”，而**不是**“箭头当前的朝向角”。朝向 = 平移后的局部坐标系先被旋转。对箭头来说，`rotate="0"` → 尖端 +x；`rotate="90"` → 尖端 +y（屏幕向下）；依此类推。

因此 `rotate="auto"` 的 XML 含义是“每时刻把切线角作为角度”；**切线角本身**由渲染器根据路径求导算出，svgwrite 完全不参与。

### 3.2 源码保证 vs 渲染器解释

源码能保证：

- `rotate` 只能是 `number` 或常量 `'auto'`/`'auto-reverse'`。这来自 `data/full11.py:633-641` 的 `SVGMultiAttribute`：`animateMotion` 的 `rotate` 定义为 `types=frozenset(['number'])`、`const=frozenset(['auto','auto-reverse'])`；校验入口是 `BaseElement.__setitem__`（`base.py:156-167`）→ `validator2.py:64-76`。
- `'auto-reverse'` 作为**字符串整体**被接受；`'auto reverse'`（空格）、`'30deg'`、大写 `'AUTO'` 会被 `TypeError` 拒绝。
- 数值可以给 int/float，也可给字符串 `'45'`；序列化由 `value_to_string`（`base.py:221-231`）转成文本。
- tiny profile 不认 `auto`/`auto-reverse`：`data/tiny12.py:384-386` 只给 `rotate` 定义 `list-of-number`，因此 `profile='tiny'` 下写 `rotate='auto'` 直接 `TypeError`。但数值角度仍可用。
- 同一属性反复赋值是“后写覆盖”，无警告：`am['rotate']=45` 后再 `am['rotate']='auto'`，最终只有 `rotate="auto"`。

源码**不**保证、必须由渲染器解释：

- `auto` 的“切线角”按什么坐标系与符号约定（y 轴向下、角度顺时针为正）。这只是规范一致的约定，svgwrite 里没有一行三角函数计算路径切线（全仓库只在 `extensions/shapes.py` 有 `atan2`，用于箭头/多边形扩展，与 `animateMotion` 无关）。
- `rotate` 以哪个点为中心旋转，以及“中心”是否等同于箭头的视觉中心（取决于被移动图形的几何原点）。
- `auto-reverse` 是否等价于“把 `auto` 的箭头掉头 180°”。

### 3.3 用弧的切线做两处推导

两段弧都取 `rx=110, ry=60`、水平端点、半圆参数范围（`large-arc-flag=0`、`sweep-arc-flag` 决定方向）。半圆弧的几何中心正好落在两端点的中点，参数化从 `θ=180°` 到 `360°`（正向）或 `0°` 到 `-180°`（反向）。椭圆参数方程 `P(θ)=(cx+rx·cosθ, cy+ry·sinθ)`，切线 `dP/dθ=(-rx·sinθ, ry·cosθ)`，方向随 `dθ` 的正负取反。

> 注意：`keyPoints` 是按**弧长**比例取点，不是按参数 θ 比例。半圆弧恰好满足弧长对称（实测 50% 弧长 = θ=270° / −90°），所以下文在 `keyPoints=0.5` 处直接用参数中点是对的；对非对称弧段不能这样近似（详见 §3.5）。

**推导 A：正向弧 `M 40 120 A 110 60 0 0 1 260 120`（行 `id="fwd"`）**

中心 `(150,120)`，起点 `(40,120)`→θ=180°，终点 `(260,120)`→θ=360°，`dθ=+180°`（sweep=1，顺时针方向即屏幕上沿弧顶）。

- 起点 θ=180°：切线 `(-rx·sin180°, ry·cos180°) = (0, -60)` → 方向角 `atan2(-60,0) = 270°`。`auto` ⇒ 箭头旋转 270°：尖端从 +x 转到 **−y（屏幕上方）**，即沿切线向上。与“起点在弧左端、向上起跑”一致。
- 中点 θ=270°：切线 `(-110·sin270°, 60·cos270°) = (110, 0)` → 方向角 `0°/360°`。`auto` ⇒ 箭头指向 **+x（屏幕右方）**，即弧顶处水平前进。切线为零角度，`auto-reverse` 会是 180°（指向左）。
- 终点 θ=360°：切线 `(0, +60)` → 方向角 `90°`。`auto` ⇒ 箭头指向 **+y（屏幕下方）**，沿切线向下收尾。

这与“箭头在顶部走弧、全程朝向切线”的直觉一致。

**推导 B：反向弧 `M 260 220 A 110 60 0 0 0 40 220`（行 `id="rev"`）**

中心 `(150,220)`，起点 `(260,220)`→θ=0°，终点 `(40,220)`→θ=−180°，`dθ=−180°`（sweep=0）。参数递减，切线要取反号。

- 起点 θ=0°：未取反切线 `(0, +60)`；取反后 `(0, -60)` → 方向角 `270°`。`auto` ⇒ 箭头朝 **上**。这与正向弧的**起点**方向完全一致（同一条弧的两个端点，沿不同方向出发时应各自沿路径前进方向）。
- 中点 θ=−90°：未取反切线 `(-110, 0)`；取反后 `(+110, 0)` → 方向角 `0°`。`auto` ⇒ 箭头朝 **右**。（正向弧中点也是 0°，因为两段弧在中点都沿 +x 行进；但路径的空间轨迹是镜像的：反向弧顶在 y=160，正向弧顶在 y=60。）
- 终点 θ=−180°：未取反切线 `(0, -60)`；取反后 `(0, +60)` → 方向角 `90°`。`auto` ⇒ 箭头朝 **下**。

**结论**：`auto` 的朝向只由“**当前位置的路径切线方向**”决定，而不是由“整条路径是正向还是反向”决定。同一端点（例如 `(260,120)`）在正向弧里是终点、在反向弧里是起点，`auto` 给出的角度会不同（正向终点 90°、反向起点 270°），因为它们在该点的运动方向相反。编辑器要判断“箭头有没有反着走”，不能只看某一时刻的截图，必须同时看 `path` 的起点/终点与 `sweep-arc-flag`。

### 3.4 `auto-reverse` 与 `rotate="90"` 的对照

`auto-reverse` 在上述每一点都比 `auto` 多 180°：

- 正向弧：起点 270°→90°（尖端朝下）、中点 0°→180°（朝左）、终点 90°→270°（朝上）。
- 反向弧：起点 270°→90°、中点 0°→180°、终点 90°→270°。

也就是说 `auto-reverse` 让箭头**像倒着飞**——中心仍按路径前进，但箭头尖端指向来路。这正是“反向运动”场景要的小心之处：如果路径本身已经用 `sweep=0` 把方向反过来，再叠 `auto-reverse`，箭头会变成“后退着走”的观感（`id="revrev"` 行即演示）。反过来，`auto` + `sweep=0`（`id="rev"` 行）才是“图形顺着反向路径前进”。

`rotate="90"`（`id="fixed"` 行）完全不看切线：整段动画里箭头始终指向 +y（屏幕下方），无论它在弧的哪个位置。编辑器看到 `rotate` 是数字，就应预期“朝向恒定”，看到是 `auto`/`auto-reverse` 才应预期“朝向随位置变化”。

### 3.5 `keyPoints` 的实际作用，以及为什么它不能代替切线推导

`keyPoints` 是“**沿路径已走距离的比例**”，`keyTimes` 是“时间比例”，两者逐项对应（`doc/classes/animate.rst:115-128`）。源码层面：

- `keyPoints` 的类型是 `semicolon-list`（`data/full11.py:366-368`），校验只要求“分号分隔的非空字符串”。实测 `'0;2;1'`（超出 0..1）、`'1;0'`（逆序）、`'-1;0.5'`（负值）、`'a;b'` 都会被**接受**；`'0;1;;2'`（空项）才被拒。
- 它**不检查**与 `keyTimes` 的个数/单调/范围是否匹配。`keyPoints="0;0.5;1"` + `keyTimes="0;1"`（三项对两项）会正常生成 XML。
- 列表值必须传**字符串**：`keyPoints=[0,0.5,1]` 在 debug=True 下走 `is_semicolon_list`（`data/typechecker.py:169-175`）时对 list 调 `.replace`，抛 `AttributeError`；debug=False 则直接落成 `keyPoints="[0, 0.5, 1]"` 这种非法但“能生成”的产物。
- 没有快捷的 `key_points=` 关键字：`BaseElement.update` 会把 `key_points` 变成 `key-points`（`base.py:84-103`），debug 下报 `ValueError: Invalid attribute 'key-points'`。

而“渲染器如何按弧长采样”是 XML 语义：渐变插值若为 `paced`（`animateMotion` 的默认 `calcMode`），`keyTimes` 会被忽略；写 `calcMode="paced"` 时 `keyPoints` 的效果又依赖 UA 的距离算法。示例统一显式写 `calcMode="linear"` 与三项 `keyPoints`/`keyTimes`，就是为了让“时间→弧长比例→位置→切线”这条链路在 XML 上可读。

一个容易误判的点：弧长中点 ≠ 参数中点。上面半圆弧恰好相等；但对非对称弧段，两者会分开。数值验证：弧从 θ=180° 到 300°（`rx=110,ry=60`）时，参数中点 240°，而弧长 50% 处是 **248.7°**。因此“在 `keyPoints=0.5` 处用参数中点近似切线”只对对称弧段成立，编辑器若想给出精确朝向，必须依赖渲染器/真实求导。这也进一步说明：**`auto` 的角度是渲染器算出来的**，XML 只声明“要跟随切线”。

---

## 4. `<mpath>` 变体：路径不必是 `animateMotion` 的属性

`path` 也可以改由 `<animateMotion>` 的**子元素** `<mpath>` 提供：

```xml
<path d="M 40 120 A 110 60 0 0 1 260 120" fill="none" id="arcpath" stroke="#bbb"/>
<use id="mover" xlink:href="#arrow">
  <animateMotion begin="0s" calcMode="linear" dur="4s" fill="freeze"
                 keyPoints="0;0.5;1" keyTimes="0;0.5;1" rotate="auto" xlink:href="#mover">
    <mpath xlink:href="#arcpath"/>
  </animateMotion>
</use>
```

源码层面的限制：

- 校验器**允许** `animateMotion` 的子元素为 `mpath`（`data/full11.py:1037-1040`，`children` 含 `mpath`）。
- 但 `mpath` **没有工厂方法**：`elementfactory.py` 的 `factoryelements` 不含 `'mpath'`（对照 `elementfactory.py:33-57`），`Drawing.mpath` 会走 `ElementFactory.__getattr__` 抛 `AttributeError`。示例中的 `<mpath>` 是用一个 6 行的 `BaseElement` 子类手写出来的。
- 若同时写 `path` 属性和 `<mpath>` 子元素，svgwrite 会**两者都序列化**（实测 `path="M 0 0"` 与 `<mpath .../>` 并存），不报错、不提示。究竟哪一个生效（规范通常规定 `<mpath>` 优先），是渲染器语义。

对编辑者的意义：同一条弧若以 `<mpath>` 绑定，“路径去向”要看 `animateMotion` 的**子节点**，而不是它的属性；模板化编辑器若只读了 `path` 属性，会漏掉这条绑定。

---

## 5. 编辑者检查清单（按“能否由源码断言”分类）

**A. 源码能保证 / 能查到**

1. 每段运动都有且仅有一条 `<animateMotion>`；其 `xlink:href`（若存在）**按 2.2 的三种含义**分别是“动谁 / 哪条路径”。
2. `<animateMotion>` 是目标元素的子节点（隐式绑定），或显式 `href` 指向其 `id`；两者缺一，编辑器应报“目标不明”。
3. `rotate` 只能是 `number`、`auto`、`auto-reverse`；`auto`/`auto-reverse` 在 tiny profile 下不可用。
4. `keyPoints`/`keyTimes` 是字符串分号列表；个数/范围/单调性 svgwrite 不校验，需自行 lint。
5. `path` 的 `A` 命令的 `rx/ry` 必须非负、`large-arc-flag`/`sweep-arc-flag` 必须为 `0|1`（`data/svgparser.py:71-80` 的正则）；但**不校验**弧参数是否能让端点可达（`rx=ry=1` 连 220 距离的端点也能通过，交给渲染器的半径放大规则）。

**B. 属渲染器解释 / 无法仅从 XML 断言**

1. `auto` 的切线角符号、角度方向（屏幕 y 向下、顺时针为正）。
2. 旋转中心是否等于图形视觉中心（由被移动图形的原点决定）。
3. `auto-reverse` 是“切线角 + 180°”的具体矩阵效果。
4. `keyPoints` 的弧长采样：`paced` 时 `keyTimes` 被忽略；非对称弧段不能用参数中点代替弧长中点。
5. `path` 属性与 `<mpath>` 同时存在时的优先级。
6. 目标 id 是否真实存在、`<use>` 与 `<animateMotion>` 是否在同一文档树可达。

---

## 6. 一句结论

**XML 能表达“绑定在哪里”和“朝向规则是什么”，但不能替渲染器算出“这一时刻朝向多少度”**：`path`/`keyPoints`/`keyTimes`/`rotate` 都在 `<animateMotion>` 的属性里，目标通过 `xlink:href`（或父节点关系）绑定，而 `auto`/`auto-reverse` 的实际角度取决于渲染器对切线、弧长与旋转中心的解释。§5 的 A 组（绑定、可用取值、字符串形态）是可静态检查的硬事实，B 组（切线符号、旋转中心、弧长采样、`path` 与 `<mpath>` 优先级、id 可达性）是必须靠渲染或求导才能确定的软行为。

---

### 源码位置索引

- `svgwrite/animate.py:89-116` — `AnimateMotion`、`set_value(path, calcMode, keyPoints, rotate)`
- `svgwrite/animate.py:23-36` — `Set.__init__(href=...)`、`Set.get_xml` 中的 `update_id()`
- `svgwrite/base.py:84-103` — 关键字参数名转换（`key_points` → `key-points`）
- `svgwrite/base.py:156-167` — 赋值即校验
- `svgwrite/base.py:201-231` — 序列化与 `value_to_string`
- `svgwrite/mixins.py:135-166` — `XLink.set_href` / `update_id`（对象 href 跟随改 id，字符串不跟随）
- `svgwrite/container.py:172-201` — `Use`（`href` + 子节点）
- `svgwrite/data/full11.py:633-641` — `rotate` 的 `SVGMultiAttribute`（`animateMotion` 专用定义）
- `svgwrite/data/full11.py:366-368`、`559-561`、`1037-1040` — `keyPoints`/`path` 类型、`animateMotion` 合法子元素含 `mpath`
- `svgwrite/data/tiny12.py:384-386` — tiny profile 的 `rotate` 只有 `list-of-number`
- `svgwrite/data/typechecker.py:134-175`、`263-267` — `semicolon-list`、`path-data` 校验
- `svgwrite/data/svgparser.py:61-90` — 路径正则（`A` 命令各参数的定义）
- `svgwrite/validator2.py:54-76`、`121-137` — 属性值校验与父子元素校验
- `svgwrite/elementfactory.py:33-57`、`71-76` — 工厂表（无 `mpath`）
- `doc/classes/animate.rst:96-160` — `path`/`keyPoints`/`rotate`/`origin` 文档
- `doc/attributes/animation_value.rst:12-30` — `animateMotion` 默认 `calcMode='paced'`
