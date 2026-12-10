# AWMC-Verify：面向多模态大模型时代的领域语义与感知非对称人机验证研究

> **作者 / 研究团队**：AWMC-TEAM（`maimaiDX-QueryBot` 工程安全组）  
> **研究领域**：可用安全（Usable Security）、人机交互（HCI）、对抗多模态大模型（Adversarial VLM Defense）  
> **文档性质**：技术研究论文 / 开源系统白皮书（v1.0，2026 年 12 月）  
> **关联系统**：`AWMC-Verify`（多模态抗 VLM 人机验证引擎与开源 Web Component 套件）

---

## 摘要

随着具备原生高分辨率视觉编码与深度思维链（Chain-of-Thought）推理能力的多模态大语言模型（Vision-Language Models, VLMs）迅速普及，传统基于失真文本、常见物体九宫格分类与规则几何计数的 CAPTCHA 已陷入严峻的范式危机：人类承受着日益沉重的认知与操作摩擦，而前沿 VLM 与代理化视觉求解器却能以极低延迟和近乎饱和的准确率批量通关。本文以大型音游社区机器人平台 `maimaiDX-QueryBot` 的真实攻防演化为实证载体，系统提出并实现了面向 VLM 时代的轻量级人机验证框架 **`AWMC-Verify`**。

在三轮严格匿名盲测与五路控制变量诊断探针（共 80 题实证评估，并辅以联网搜索增强 Agent 专项测试）中，我们首先揭示了早期视觉验证方案在前沿 VLM 面前的五类核心失效机理——包括颜色配对降维、离散列与水平平台状态机化、跨格相似度聚类、百科发色/瞳色先验与画风混搭泄露，以及静态高清谱面语义读谱。首轮 20 题全量匿名盲测中，前沿 VLM 取得了 **19/20（95.0%）** 的极高破解率。针对上述机理，我们提出以**「感知非对称（Perceptual Asymmetry）」**与**「色度剥离的垂直领域语义（Chroma-Stripped Domain Semantics）」**为核心的防御范式，设计并实现了三类互补的抗 VLM 主力验证机制：（1）基于随机点运动图（Random-Dot Kinematogram, RDK）的单帧零信息熵动态噪点视差验证码 `motion`；（2）采用舞萌蓝图双色调（Blueprint Duotone）色度剥离与四套画风池严格隔离的领域角色辨识验证码 `chara`；（3）消除离散列与立交桥、基于多谐波中轴收束包络与逐线增量几何质检（最小交叉角 $\ge 20.5^\circ$、零相切粘连、$O(1)$ 分桶防三线共点）的单色密集有机缠绕曲线追踪验证码 `wire`。

多轮匿名盲测与消融实验表明：`AWMC-Verify` 将前沿 VLM 的破解率从基线的 **95.0%** 显著压低至防线阈值（45%）以下——其中 `motion` 实现 **0/4（0.0%）** 破解率；蓝图双色调 `chara` 在剔除外部联动角色并加固采样后，独立单题综合命中率降至 **7/18（38.9%）**（8 位核心看板娘在前两轮盲测中仅 **1/8 = 12.5%**，且单色乙姬样图在联网检索 10 个关键词、参考 46 篇外部资料后仍被误判为拉兹）；收束加密版 `wire` 命中率由 100% 降至 **4/10（40.0%）**，且 12 线困难题直接触发高阶推理模型单批思考超时 **> 480 秒**（超过 120 秒业务验证时限 4 倍以上）。同时，三类主力引擎在单核 CPU 上均具备毫秒级生成性能（`motion` 12.4–26.1 ms / 59.9–115.0 KB，`wire` 47.4–126.4 ms，`chara` 287.5–533.2 ms），零外部网络依赖，并已抽象为具备一次性 HMAC-SHA256 令牌协议与 Shadow DOM 封装的开源 Web 组件架构，为垂直社区与通用 Web 站点提供了低摩擦、低成本、可落地的抗 VLM 人机验证实践蓝图。

**关键词**：人机验证（CAPTCHA）；多模态大语言模型（VLM）；感知非对称；随机点运动图（RDK）；双色调色度剥离；格式塔连续性；可用安全

---

## 1. 引言

### 1.1 多模态大模型时代的 CAPTCHA 范式危机

自 von Ahn 等人于 2003 年在 EUROCRYPT 上形式化提出 CAPTCHA（Completely Automated Public Turing test to tell Computers and Humans Apart）以来 [1]，人机验证的安全性便建立在一条经典的**「人工智能困难问题归约（AI-Hard Reduction）」**假设之上：只要验证码底层映射到一个当前机器难以解决而人类可以轻松完成的感知或认知问题，任何能稳定攻破验证码的程序都等价于攻克了该项 AI 难题。

然而，在过去二十余年特别是 2023–2025 年多模态大语言模型（VLM / MLLM）爆发之后，这一核心假设正在发生系统性瓦解：

1. **人类摩擦与安全防御的倒挂**：Searles 等人在 USENIX Security 2023 上对 1,400 名真实用户完成的 14,000 次现代 CAPTCHA 交互开展了大规模实证研究 [2]，指出传统验证码不仅耗费了人类大量时间并引发显著的任务放弃率，且在许多视觉任务上自动化算法的准确率与速度已经全面超越人类。
2. **专用检测器与通用代理 VLM 的双重夹击**：Plesner 等人（2024）证明基于现代目标检测模型（YOLO 系列）的求解器可在 Google reCAPTCHAv2 图像网格题上达到 **100%** 通关率 [3]；Teoh 等人在 USENIX Security 2025 上提出的代理化 VLM 框架 *Halligan* [4]，无需针对单一厂商重新训练，即可在涵盖 26 类视觉验证码的 2,600 道题目中实现 **60.7%** 的通用求解率（在真实商业打码平台题集上达 **70.6%**）；Wang 等人（*COGNITION*）[5] 与 Wu 等人（*MCA-Bench*, 2025）[6] 进一步证实，商业与开源多模态大模型能够以类人甚至超人延迟低成本击穿大多数面向静态识别与浅层语义分类的验证码。
3. **规则逻辑型验证码的「反向象限」陷阱**：为对抗传统 OCR 与简单 CNN，社区曾尝试引入基于布尔逻辑表达式与合成几何图形计数的验证码（如开源项目 `NyanCaptcha`）。例如题面形如*「有多少个图形满足：`((是椭圆形)或者(是紫色的))并且(是圆形)`？」*或双重否定表达式。我们在 `maimaiDX-QueryBot` 生产环境中接入该机制后观察到典型的**可用性—安全性倒挂**：普通人类用户常因自然语言布尔嵌套（如「或者」在中文口语中易被误读为互斥二选一、「满足：不满足」产生语法绕口）而频繁答错、投诉；反观具备长上下文与结构化解析能力的 VLM，恰恰极其擅长解析布尔语法树并对规则纯色几何体逐一计数。

```mermaid
flowchart LR
    subgraph Q["可用安全四象限：人类认知成本 vs VLM 求解难度"]
        direction TB
        A["高人类摩擦 / 低抗 VLM（反向象限）— NyanCaptcha 布尔计数、重度扭曲字符"]
        B["低人类摩擦 / 低抗 VLM（已失效区）— 常见物体九宫格、彩色连线、静态高清图谱"]
        C["高人类摩擦 / 高抗 VLM（不可用区）— 极端微缩曲线、长耗时多步逻辑推理"]
        D["低人类摩擦 / 高抗 VLM（AWMC-Verify 目标区）— RDK 动态噪点、蓝图双色调角色、有机单色细线"]
    end
    A -.->|"范式迁移：去逻辑负担 + 感知非对称"| D
    B -.->|"对抗加固：剥离色度、列结构与跨格异常"| D
```

### 1.2 应用背景与研究问题

`maimaiDX-QueryBot` 是服务于舞萌 DX（maimai DX）玩家社群的大规模即时通讯机器人与配套群管/账号绑定服务，每日承载高频的「签到」「邮箱绑定（`qbind`）」「入群验证」与「人机验证挑战」交互。该场景对人机验证提出了比传统 Web 登录更为严苛的工程约束：

- **无交互式轨迹通道**：在 QQ/IM 对话流中，服务端无法采集浏览器鼠标轨迹、Canvas 指纹或 Cookie 历史（而 Plesner 等人指出 reCAPTCHAv2 的核心风控恰恰高度依赖浏览器历史与 Cookie [3]），防御必须几乎完全依靠**单轮或少轮媒体内容本身**的感知壁垒；
- **短时限与严格容错**：签到与邮箱绑定门禁默认配置为 **120 秒超时、1 次作答机会**（答错即销毁重发），这就要求真人玩家能在 **2–8 秒** 内直观看出答案，而攻击者在 120 秒内难以通过高阶 VLM 推理或人工外包低成本批量绕过；
- **零外部网络与低算力开销**：服务端并发高且不可依赖第三方闭源风控 API（如 reCAPTCHA/Turnstile 的网络可达性与隐私限制），生成引擎必须在本地 CPU 上以毫秒级延迟完成渲染，并输出体积可控的 PNG/GIF 资源。

围绕上述约束，本文聚焦三个核心研究问题：

- **RQ1（失效归因）**：前沿高阶推理 VLM（及联网搜索增强 Agent）究竟通过哪些具体感知与推理捷径击穿现代视觉 CAPTCHA？
- **RQ2（非对称构造）**：在不依赖浏览器行为指纹的前提下，能否基于人类视觉皮层的底层时空/格式塔感知优势以及垂直社区的去色度领域先验，构造出「人类秒解、VLM 失准或严重超时」的轻量级验证机制？
- **RQ3（系统工程化）**：如何将经过红队迭代验证的多引擎方案抽象为可配置多选随机池、一次性加密令牌协议与跨平台 Web 组件（`AWMC-Verify`），在垂直社区与通用 Web 站点间取得安全、性能与可访问性的最优平衡？

### 1.3 本文主要贡献

1. **系统化的 VLM 破解机理剖析**：基于首轮 20 题匿名盲测（19/20 告破）与后续五路探针诊断，归纳并实证验证了前沿 VLM 击穿视觉验证码的 **5 类典型漏洞模型**，填补了从通用基准测试到具体生成器工程缺陷之间的断层。
2. **三类感知非对称验证机制与数学建模**：提出并开源实现了 `AWMC-Verify` 的核心三支柱——单帧统计零泄漏的 RDK 运动视差引擎（`motion`）、蓝图双色调色度剥离与四画风隔离的领域角色引擎（`chara`）、以及多谐波中轴收束+逐线增量几何质检的有机单色细线追踪引擎（`wire`），给出各自的形式化安全模型与几何/信息论约束。
3. **三轮闭环红队盲测与消融实证**：严格遵循匿名盲测协议，完整记录了从 Round 1（95.0%）→ Probe v1 诊断分化 → Round 2（70.0%）→ Round 3（全主力引擎压制至 $< 45\%$：`motion` 0.0%、`chara` 38.9%、`wire` 40.0% 且触发 $> 480\text{ s}$ 推理超时）的真实演进数据，以及外部联网搜索 AI（10 关键词 / 46 篇参考资料）仍判错单色立绘的深度案例。
4. **生产级性能基准与开源 Web 组件规范**：提供五类引擎全难度档位的实测 CPU 耗时与图片体积基准，并设计了支持 IM Bot 内存门禁与独立 HTTP/HMAC-SHA256 令牌 + `<awmc-verify>` Web Component 的统一架构，明确区分垂直社区部署与跨社区无版权依赖部署边界。

---

## 2. 威胁模型与前沿 VLM 破解 CAPTCHA 的五类典型机理

### 2.1 对手能力分层模型

与传统假设攻击者仅使用开源 OCR（如 Tesseract）或轻量级 CNN 的旧威胁模型不同，本文定义面向 2026 年攻防现实的五级对手模型（$\mathcal{A}_1$–$\mathcal{A}_5$）：

| 对手层级 | 代表能力与工具链 | 典型推理延迟 | 边际单题成本 | 攻击特征 |
| :--- | :--- | :---: | :---: | :--- |
| **$\mathcal{A}_1$ 传统自动化脚本** | 像素哈希、连通域分割、模板匹配、开源 OCR | $< 0.2\text{ s}$ | $\approx 0$ | 依赖固定字体、固定颜色映射或静态跨格差异 |
| **$\mathcal{A}_2$ 标准单帧 VLM** | 商业/开源多模态 API（单张静态图输入，快速模式） | $1.5\text{–}5\text{ s}$ | 极低 | 强于全局语义理解、文字识别、颜色聚类与常见角色百科回忆 |
| **$\mathcal{A}_3$ 高阶思维链推理 VLM** | 具备慢思考（Reasoning / CoT）与高分辨率切片感知的前沿 VLM（本实验主要盲测对象） | $10\text{–}180\text{ s}+$ | 中等 | 能逐格排除、逐列模拟状态机、阅读复杂游戏谱面并执行多步几何推理 |
| **$\mathcal{A}_4$ 联网搜索增强 Agent** | VLM + 多轮关键词检索 / 反向搜图 / 外部 Wiki 工具调用 | $15\text{–}60\text{ s}$ | 中高 | 试图通过外部百科文本特征反查冷门领域角色或专有名词 |
| **$\mathcal{A}_5$ 领域定制专用求解器** | 针对开源生成器专门编写光流分析脚本、骨架图追踪算法或定向微调数据集 | $< 1\text{ s}$（推理） | 高研发/维护成本 | 破坏通用性前提；需通过多引擎随机池、动态参数扰动与业务风控协同对抗 |

本文核心防御目标聚焦于**阻断 $\mathcal{A}_1$–$\mathcal{A}_4$ 的低成本通用自动化攻击**（将通用 VLM 单题正确率压制至 $45\%$ 以下，或使其单题有效思考耗时突破 120 秒验证 TTL 从而丧失实用性），同时在第 6 节系统讨论应对 $\mathcal{A}_5$ 定制攻击的纵深加固策略。

### 2.2 Round 1 盲测与红队暴露的五大 VLM 破解漏洞

在项目早期设计阶段，我们最初直观地认为：引入舞萌社区专有素材（音符、角色、曲绘镜像）以及连线追踪题即可天然阻断通用视觉模型。然而，在首轮 20 题全量匿名盲测（不向模型透露任何题库源码或内部命名）与专项红队探测中，前沿 VLM 取得了惊人的 **19/20（95.0%）** 破解率（其中彩色 `chara` **7/8 = 87.5%**，静态 `note` **6/6 = 100.0%**，单色分列编织 `wire` **6/6 = 100.0%**）。逐题回溯模型推理过程后，我们精准定位出五大结构性漏洞：

#### 漏洞 1：颜色配对降维（Color-Pairing Dimensionality Reduction）
在第一版细线追踪题（`wire` v0）中，为提升人类辨识舒适度，每条曲线被赋予不同色相（红、蓝、绿、橙等）。前沿 VLM 根本无需沿曲线逐像素追踪拓扑连通性，而是直接把问题**降维为「读取起点像素色相 $\to$ 在右侧端点扫描同色相节点」的 $O(1)$ 颜色查表任务**，单题几乎瞬时 100% 破解。

#### 漏洞 2：离散列与水平平台状态机化（Discrete-Column & Horizontal-Plateau State Machine）
为修复漏洞 1，我们将 `wire` v1 改为 100% 纯单色线条，采用类似「编织图（Braid Diagram）」的离散交换列布局，并在交叉处绘制宽白边「立交桥」以防线条糊团。然而在 Round 1 盲测中，前沿推理 VLM 依然打出 **6/6（100.0%）** 全胜。推理轨迹显示：由于离散列之间存在清晰可辨的水平直线平台段，且白边立交桥将每个交叉点明确标注为上下分层事件，推理模型只需将画布按 $x$ 轴切分为 $C$ 个离散时间步，从左到右维护一个状态变量 `track_id` 并在每个交换列执行局部邻接置换即可零失误求解——**原本期待的连续视觉追踪被彻底离散化为了确定性有限状态机**。

#### 漏洞 3：8 同 1 异跨格聚类与翻转文字 OCR 泄露（Cross-Cell Clustering & Mirrored-Text OCR Leakage）
在镜像找不同（`mirror`）机制中，虽然我们对本地曲绘与贴图执行了 $48\times 48$ 像素的左右与正交旋转手性不对称校验（$\mathrm{MAE}_{LR} \ge 0.24$，$\min_{k\in\{1,2,3\}}\mathrm{MAE}_{\mathrm{rot90}^k} \ge 0.20$），但在 9 格「8 正向 + 1 镜像」结构下仍存在两类致命捷径：
1. **跨格分布聚类**：即使施加随机旋转，模型仍可将 9 个格子视为同源视觉集合，快速识别出唯一手性（chirality）与多数派不共轭的离群项；
2. **曲绘内嵌文字 OCR 泄露**：大量音游曲绘包含日文假名、英文字母或数字标题，人类需仔细比对画面构图，而 VLM 的高敏 OCR 能力几乎一眼就能锁定唯一呈现「镜像反字」的格子。

#### 漏洞 4：百科发色/瞳色先验与画风混搭泄露（Encyclopedic Color Priors & Art-Style Mismatch）
Round 1 中彩色版舞萌角色辨识（`chara`）虽然面向垂直二次元社群，却仍被前沿 VLM 命中 **7/8（87.5%）**。其推理链路高度依赖三类非本意信息泄露：
- **百科文本色相映射**：前沿 VLM 在预训练语料中记住了舞萌主要看板娘的文字设定（如「淡紫/银蓝发 + 蓝绿瞳 = 纱露朵（Salt）」「珊瑚粉发 + 翠绿瞳 = 拉兹（Ras）」「金发双马尾 = 雪纺（Chiffon）」），彩色立绘直接为模型提供了高信噪比的文本—颜色对齐锚点；
- **画风与头身比混搭排除**：早期题库未隔离 Q 版（2–3.5 头身）与正比（5–7 头身）立绘，且混入了 9 张东方 Project 联动角色；模型无需认识舞萌角色，只需凭借「排除东方角色」「目标应为正比立绘而干扰格多为 Q 版」即可大幅缩减候选集；
- **特殊个体视觉孤立**：在熊类角色池中，迪拉熊（Derakkuma）的基础立绘 `chara-101` 为纯白无服饰造型，当干扰格均为戴头饰/持道具的变装熊时，模型凭借「唯一素白无饰品」轻松命中；而青柠熊（Limekuma）所在的草帽熊池仅含 2 名角色，退化为 50% 概率的二选一。

#### 漏洞 5：孤品视觉异常与静态高清图语义读谱（Singleton Visual Anomalies & High-Res Static Chart Parsing）
早期音符辨识题（`note`）被寄予厚望，我们先后加入了极其硬核的舞萌玩家黑话与复合配置：如双特征交集（`保护套 + 绝赞`、`WiFi + 绝赞`、`Touch Hold + 保护套`）、`绝赞 WiFi`、`无理配置（三押）`、`撞尾`（两条滑条终点落于同一按键）以及单大圆盘 4–7 条交叉滑条追踪（`slide_trace`）。然而，在静态高清 PNG 条件下，前沿高阶推理 VLM 展现出惊人的规则推断与读谱泛化能力：
- Round 1 常规与复合 `note` 题：**6/6（100.0%）**；
- Probe B 专项硬核音符探针（`撞尾`/`无理配置`/`双特征交集`/`绝赞 WiFi`）：**4/4（100.0%）**；
- Round 2 单大圆盘交叉滑条追踪（`slide_trace`）：**3/3（100.0%）**；
- 同时，Probe D 测试的经典「相位错位高频条纹错视字」在 VLM 面前也达到 **3/4（75.0%）**，证明高分辨率 ViT 编码器已能跨局部空间频率重建静态错视字形。

这一发现揭示了一条关键规律：**在静态高清图像域中，只要目标特征在颜色、语义规则、局部异常度或离散结构上具有可言语化的区分线索，前沿推理 VLM 就能通过多步思维链（CoT）完成逐项排查与结构重建。**

---

## 3. AWMC-Verify 系统架构与五类感知非对称机制设计

### 3.1 总体系统架构与设计哲学

针对上述五大漏洞，`AWMC-Verify` 摒弃「堆砌复杂规则来难倒机器」的旧路线，确立了三条核心设计原则：

1. **感知非对称原则（Perceptual Asymmetry）**：利用人类视觉系统在**短程运动视差整合**（初级视皮层 V1/MT 方向选择性神经元）与**格式塔良好连续性**（V1 水平长程连接构成的局部关联场）上的原生生物优势 [7, 8, 9]，构造对人类 0.5–5 秒直觉可解、但对逐块（patch-based）静态编码的 VLM 构成信息瓶颈或组合爆炸的视觉挑战；
2. **色度剥离与分布齐性原则（Chroma Stripping & Distributional Homogeneity）**：在领域语义题中主动抹除可被百科文本直接索引的色相通道，并强制全盘格子在画风、头身比、原创归属与背景明暗分布上保持严格齐性，杜绝任何「孤品排除法」；
3. **无状态解耦与多选混合防御原则（Randomized Pool & One-Time Tokenization）**：通过统一引擎 `maimaidx_captcha_engine` 调度多题型随机池（避免单一类型被 $\mathcal{A}_5$ 针对性建模），并向下兼容 IM Bot 内存状态门禁与独立 Web API 的一次性 HMAC-SHA256 验证令牌协议。

```mermaid
flowchart TD
    subgraph Client["客户端接入层"]
        IM["IM Bot 交互端（QQ / OneBot 签到、入群、邮箱绑定）"]
        WEB["Web 前端页面（awmc-verify 原生 Shadow DOM 组件）"]
    end

    subgraph Protocol["协议与安全门禁层"]
        GATE["Bot 内存一次性门禁（TTL 120s / 1次机会 / 自动淘汰）"]
        API["AWMC-Verify FastAPI 服务（challenge / verify / validate-pass）"]
        HMAC["ChallengeStore 与 HMAC-SHA256 pass_token（jti 一次性防重放）"]
    end

    subgraph Engine["AWMC-Verify 统一调度引擎（maimaidx_captcha_engine）"]
        POOL["多选随机题型池与难度路由（社区 maimai,wire / 通用 wire,motion）"]
        ANTI_REP["防连续重复调度（exclude_kind）与异步线程池隔离"]
    end

    subgraph Generators["五类视觉渲染引擎（2x 超采样 / 零网络依赖）"]
        G_MOT["motion：RDK 动态噪点视差 GIF（单帧零熵泄漏 · 3px 护眼）"]
        G_CHA["chara：蓝图双色调舞萌角色（82张纯原创 · 4画风隔离）"]
        G_WIR["wire：密集有机缠绕单色细线（多谐波收束 · 交角 >= 20.5°）"]
        G_OPT["可选与娱乐保留引擎（note 读谱 · mirror 镜像 · nyan 计数）"]
    end

    IM --> GATE --> POOL
    WEB --> API --> HMAC
    API --> POOL
    POOL --> ANTI_REP
    ANTI_REP --> G_MOT
    ANTI_REP --> G_CHA
    ANTI_REP --> G_WIR
    ANTI_REP -.->|"手动勾选或娱乐挑战"| G_OPT
```

---

### 3.2 机制一：`motion` — 单帧零信息熵的 RDK 动态噪点视差 GIF

#### 视觉神经科学基础
1974 年，Braddick 在 *Vision Research* 中首次系统阐明了人类视觉系统处理随机点运动图（Random-Dot Kinematogram, RDK）的**短程视动机制（Short-Range Apparent Motion Process）** [7]：当一幅由均匀随机二值噪点构成的画面中，某一隐藏轮廓区域内的噪点相对于背景发生微小、连贯的帧间位移时，初级视皮层与中颞叶（MT/V5）的方向选择性神经元会在 0.3–0.5 秒内自动完成时空相关整合，使隐藏数字仿佛具有立体深度般「浮出」噪点海；然而，只要静止截取任意单一帧，前景与背景在空间统计分布上完全不可区分。

#### 信息论建模与防单帧泄漏约束
设画布尺寸为 $W \times H$，噪点元胞边长为 $c \in \{2, 3\}\text{ px}$，则量化后的噪点网格尺寸为 $G_h = \lceil H/c \rceil$、$G_w = \lceil W/c \rceil$。设待隐藏的 $d$ 位数字串（字符集 $\mathcal{D} = \{2,3,4,5,6,7,8,9\}$，排除易混淆且产生前导零的 `0` 与 `1`）经粗体渲染并下采样量化到网格空间后的布尔前景蒙版为 $M \in \{0, 1\}^{G_h \times G_w}$：

$$
M(u, v) = \mathbb{I}\left(\frac{1}{c^2} \sum_{\delta_y=0}^{c-1}\sum_{\delta_x=0}^{c-1} I_{\mathrm{glyph}}(u c + \delta_y, v c + \delta_x) \ge \tau\right), \quad \tau = 115.0
$$

由于蒙版严格对齐到整数噪点格边界（**无描边、无亮度差、无半格切边**），消除了早期动态验证码常见的「边缘半像素锯齿泄露」。进一步地，系统分别为前景纹理 $G_{\mathrm{fg}}$ 与背景纹理 $G_{\mathrm{bg}}$ 独立生成均匀平衡的二值随机场（各恰含 $50\%$ 零值与 $50\%$ 一值），并通过拒绝采样（`_balanced_noise_grid`，最多 16 次洗牌）强制单帧蒙版区域内的均值偏差严格受控：

$$
\left|\frac{1}{|M|} \sum_{(u,v)\in M} G_{\mathrm{fg}}(u,v) - 0.5\right| \le 0.005, \qquad \left|\frac{1}{|\bar{M}|} \sum_{(u,v)\in \bar{M}} G_{\mathrm{bg}}(u,v) - 0.5\right| \le 0.005
$$

在第 $t \in \{0, 1, \dots, T-1\}$ 帧，给定前景与背景网格位移速度向量 $\mathbf{v}_{\mathrm{fg}} = (v_{x}^{\mathrm{fg}}, v_{y}^{\mathrm{fg}})$、$\mathbf{v}_{\mathrm{bg}} = (v_{x}^{\mathrm{bg}}, v_{y}^{\mathrm{bg}})$（单位：格/帧），合成帧 $F_t$ 通过环形平移算子 $\mathcal{R}$ 定义为：

$$
F_t(u, v) = M(u,v)\cdot \mathcal{R}(G_{\mathrm{fg}}, t\cdot \mathbf{v}_{\mathrm{fg}})(u,v) + \big(1 - M(u,v)\big)\cdot \mathcal{R}(G_{\mathrm{bg}}, t\cdot \mathbf{v}_{\mathrm{bg}})(u,v)
$$

在任意固定单帧 $t$ 上，由于 $G_{\mathrm{fg}}$ 与 $G_{\mathrm{bg}}$ 独立同分布于 $\mathrm{Bernoulli}(0.5)$ 且边界精确对齐到元胞网格，观测单帧 $F_t$ 与隐藏蒙版 $M$ 之间的互信息趋近于零：

$$
I(M; F_t) = H(M) - H(M \mid F_t) \approx 0 \implies H(M \mid F_t) \approx H(M)
$$

因此，任何仅对单帧图像编码的静态 VLM（$\mathcal{A}_2, \mathcal{A}_3$）在理论上只能退化为均匀随机猜测（3 位数字猜测概率 $8^{-3} \approx 0.195\%$，4 位数字 $8^{-4} \approx 0.024\%$）。

#### 护眼调优与四档难度设计
为避免纯黑 `#000000` 与纯白 `#FFFFFF` 高速滚动造成眩光刺眼，`AWMC-Verify` 采用柔炭黑 `(28, 32, 40)` 与柔亮白 `(236, 240, 246)` 的 2 色 P 模式 GIF 调色板，在维持约 **12.5:1 高对比度**（确保人类 0.3 秒读出）的同时大幅降低视觉疲劳与 LZW 编码体积；并在最高难度 `devil` 中叠加每帧 $1\text{ px}$ 随机全帧微抖动（`frame_jitter_px = 1`），在不破坏单帧零泄漏的前提下显著干扰固定偏移帧差脚本：

| 难度档位 | 数字位数 | 画布尺寸 (px) | 噪点元胞 $c$ | 帧数 / 帧间隔 | 字体大小与错位 | 运动模式（前景 vs 背景） |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `easy` | 3 位 | $300 \times 120$ | $3\text{ px}$ | 20 帧 / 65 ms | 102 pt，无倾斜 | `static_bg`：前景 $(1,0)$，背景静止 $(0,0)$ |
| `medium` | 4 位 | $340 \times 124$ | $3\text{ px}$ | 20 帧 / 70 ms | 88 pt，无倾斜 | `opposite_h`：水平反向对流 $(1,0)$ vs $(-1,0)$ |
| `hard` | 4 位 | $340 \times 124$ | $2\text{ px}$ | 22 帧 / 70 ms | 84 pt，$\pm 5^\circ$，上下错位 5 px | `orthogonal`：8 组正交/斜交速度对随机抽取 |
| `devil` | 5 位 | $380 \times 128$ | $2\text{ px}$ | 24 帧 / 65 ms | 76 pt，$\pm 8^\circ$，错位 5 px + 1 px 帧抖 | `counterflow`：6 组水平/对角反向对流速度对 |

---

### 3.3 机制二：`chara` — 蓝图双色调色度剥离与四画风隔离的领域角色辨识

#### 色度剥离的数学变换
Round 1 的失败深刻说明：垂直社区角色验证的真正壁垒不在「色彩鲜艳」，而在于玩家经长期游玩沉淀下来的**角色剪影、发型轮廓、兽耳/饰品造型与神态语义记忆**；而色彩恰恰是 VLM 通过百科文本先验投机取巧的最大泄漏通道。

为此，`AWMC-Verify` 为所有难度的网格区域引入**「舞萌蓝图双色调（Blueprint Duotone）」**单色漫画印刷风渲染管线（顶部标题栏保持清爽彩色以维持品牌亲和力）。对任意 RGBA 立绘像素 $\mathbf{p} = (R, G, B, \alpha)$，先按 ITU-R BT.601 计算感知亮度 $L$：

$$
L = \frac{0.299 R + 0.587 G + 0.114 B}{255.0} \in [0, 1]
$$

在有效不透明像素集合 $\Omega = \{(x,y) \mid \alpha(x,y) > 20\}$ 上，为防止浅发色角色映射后发灰发白，执行截断式 2%–98% 百分位自适应对比度拉伸并施加 $\gamma = 1.10$ 的中暗部压实：

$$
\ell_{\mathrm{lo}} = \min\big(Q_{0.02}(L_\Omega), 0.22\big), \quad \ell_{\mathrm{hi}} = \max\big(Q_{0.98}(L_\Omega), 0.86\big)
$$

$$
\tilde{t} = \mathrm{clip}\left(\frac{L - \ell_{\mathrm{lo}}}{\max(0.28, \ell_{\mathrm{hi}} - \ell_{\mathrm{lo}})}, 0, 1\right)^{1.10}
$$

随后将归一化亮度 $\tilde{t}$ 分段线性映射至三段固定蓝图色阶锚点——深藏青 $\mathbf{c}_0 = (24, 38, 66)$、舞萌天蓝 $\mathbf{c}_1 = (74, 118, 168)$ 与雪白 $\mathbf{c}_2 = (248, 251, 255)$：

$$
\mathbf{p}'_{\mathrm{RGB}} = \begin{cases}
(1 - 2\tilde{t})\mathbf{c}_0 + 2\tilde{t}\,\mathbf{c}_1, & 0 \le \tilde{t} < 0.5 \\[4pt]
(2 - 2\tilde{t})\mathbf{c}_1 + (2\tilde{t} - 1)\mathbf{c}_2, & 0.5 \le \tilde{t} \le 1
\end{cases}
$$

最后仅对 RGB 通道应用轻柔线稿锐化（`UnsharpMask(radius=0.9, percent=95, threshold=3)`）并保留原始抗锯齿 Alpha 通道，再以 $2\times$ 超采样结合 `LANCZOS` 下采样合成为圆形舞台卡片。该变换将三维 RGB 色彩空间彻底坍缩至一维蓝图亮度流形，**从物理上彻底清除发色、瞳色与肤色线索**，同时最大化保留了人类玩家 0.5–1 秒即可识别的线稿与轮廓特征。

#### 纯舞萌原创库构建与四画风隔离策略
为彻底堵死 Round 1 与 Round 2 暴露的跨画风排除、外部联动排除及素白/二选一漏洞，我们对角色资产库（`libraries/assets/captcha_charas/manifest.json`）实施了系统重构：

- **100% 纯舞萌原创素材库（82 张立绘）**：剔除全部 9 张东方 Project 联动角色立绘，当前资产库包含 **82 张纯舞萌官方旅行伙伴立绘**（少女组 `girl` 59 张，吉祥物熊组 `bear` 23 张）；
- **四套画风与头身比严格隔离池**：
  - `chibi`（2–3.5 头身萌系 Q 版）：**30 张立绘，覆盖 18 名互不重复角色**；
  - `anime`（5–7 头身正比立绘）：**29 张立绘，覆盖 17 名互不重复角色**；
  - `bear_ring`（圆环头套变装熊）：**18 张立绘，覆盖 14 名互不重复角色**；
  - `bear_hat`（草帽熊专项）：**5 张立绘，覆盖 2 名角色**（仅支持显式指定 `limekuma` 调用，移出默认随机池以消除二选一捷径）；
- **目标与干扰格对齐规则**：单题严格锁定「同画风池 + 全图零重复角色 + 题干仅点名中文名零剧透」。默认随机抽题中，**90% 等概率抽取 8 位舞萌看板娘**（纱露朵、拉兹、雪纺、乙姬、莎玛、牛奶、黑姬、百合咲美香；`easy` 级精选前 6 位最高知名度看板娘），**10% 抽取换装迪拉熊**（在 `medium`/`hard`/`devil` 强制避开素白经典款 `chara-101`，仅抽取带姿态/道具的版本装扮）；
- **背景齐性控制**：`hard` 级采用均衡 5 格深蓝图虚化曲绘底 + 4 格清透冰蓝底（杜绝单格亮度异常成为「孤品线索」），并施加 $\pm 3^\circ\text{–}8^\circ$ 轻微旋转；`devil` 级（4×3 共 12 格）全员深蓝图曲绘底并施加 $\pm 4^\circ\text{–}12^\circ$ 旋转与 $0.88\text{–}1.00\times$ 缩放。

---

### 3.4 机制三：`wire` — 密集有机缠绕单色细线追踪与几何质检

#### 格式塔「局部关联场」的感知非对称优势
Field、Hayes 与 Hess（1993）在 *Vision Research* 提出的**局部关联场（Association Field）**理论及 Wagemans 等人（2012）的格式塔心理学百年综述表明 [8, 9]，人类初级视皮层 V1 的水平长程连接对「共切线、光滑曲率连续（Good Continuation）」的轮廓路径具有高度自动化的并行整合能力。即便多条纯单色细线在中央区域密集交叉、形成几十个「小眼形」空隙，人类只需用视线或指尖顺着切线方向滑动 **4–6 秒** 即可稳定穿透交叉点而不串轨。

相反，现代 VLM 的视觉编码器（如 ViT）将图像切分为离散 Patch（如 $14\times 14$ 或 $16\times 16$ 像素块）并经多层自注意力聚合。当 $N \in \{8, 10, 12, 14\}$ 条 **100% 相同深炭青 RGB、1.5 px 极细且无白边立交桥** 的光滑曲线在中区紧密缠绕时，单个 Patch 内往往同时包含 2–3 条相互穿越的同色曲线段与同色系低对比度短弧干扰，导致局部空间位置与切线连续性在 Patch Token 压缩中迅速退化；VLM 若尝试用语言思维链逐步「口算」追踪，会在每经过一个交叉点时累积串轨概率，并引发极长的 Token 推理耗时。

#### 多谐波中轴收束参数方程
为彻底消除 Round 1 中被 VLM 状态机化的「离散列」与「水平平台」，`wire` 采用连续光滑的参数曲线模型。设左、右端点纵坐标集合为 $\{y^{\mathrm{L}}_k\}_{k=0}^{N-1}$ 与随机非恒等置换 $\pi$（强制至少 $\max(3, \lfloor 2N/3 \rfloor)$ 个节点发生位移）决定的右侧纵坐标 $y^{\mathrm{R}}_{\pi(k)}$。令归一化横坐标 $t \in [0, 1]$ 在 $S = 180$ 个均匀采样点上展开（对应横向步距约 $3.1\text{–}3.6\text{ px}$），引入三次平滑插值基函数 $s(t) = 3t^2 - 2t^3$、强中轴收束包络 $E_{\mathrm{pinch}}(t) = \sin(\pi t)^{1.3}$ 与谐波包络 $E_{\mathrm{wave}}(t) = \sin(\pi t)^{1.35}$，第 $k$ 条曲线的纵坐标定义为：

$$
y_k(t) = b_k(t) + \rho_k E_{\mathrm{pinch}}(t)\big(y_{\mathrm{mid}, k} - b_k(t)\big) + E_{\mathrm{wave}}(t)\sum_{m=1}^{K} A_{k,m}\sin\!\big(\omega_{k,m} t + \phi_{k,m}\big)
$$

其中基础连线 $b_k(t) = y^{\mathrm{L}}_k + (y^{\mathrm{R}}_{\pi(k)} - y^{\mathrm{L}}_k)s(t)$，收束强度 $\rho_k \in [0.62, 0.92]$ 按难度递增，$K=3$（`easy`）或 $K=4$（`medium`/`hard`/`devil`）。该公式天然满足边界条件 $E_{\mathrm{pinch}}(0) = E_{\mathrm{pinch}}(1) = E_{\mathrm{wave}}(0) = E_{\mathrm{wave}}(1) = 0$，保证**左右两端自然宽敞地接入字母/数字徽章，而中段全部曲线向画布中轴强劲收拢、高频交织**。在工程实现上，内循环采用三角函数递推旋转（$\sin(\theta+\Delta\theta) = \sin\theta\cos\Delta\theta + \cos\theta\sin\Delta\theta$），彻底消除采样热路径上的 `math.sin` 调用开销。

#### 逐线增量几何质检算法（防相切、防粘连、防三线共点）
密集细线若缺乏严格几何质检，极易产生连人类都无法分辨的浅角相切或三线糊团。`AWMC-Verify` 在构造布局时逐线增量执行四重硬几何约束：

1. **双尺度最小交叉角约束**：对任意两曲线 $y_a, y_b$ 在符号反转处插值求得交点 $(x_c, y_c)$，同时计算局部一步斜率 $(m_a^{\mathrm{loc}}, m_b^{\mathrm{loc}})$ 与三步宏观斜率 $(m_a, m_b)$，要求两者对应的切线夹角均满足：

$$
\theta = \min\!\Big(|\arctan m_a - \arctan m_b|,\; |\arctan m_a^{\mathrm{loc}} - \arctan m_b^{\mathrm{loc}}|\Big) \ge \theta_{\min}
$$

其中 $\theta_{\min}$ 在 `easy`/`medium`/`hard`/`devil` 四档分别为 **$22.5^\circ$ / $21.5^\circ$ / $21.0^\circ$ / $20.5^\circ$**，并要求交点远离左右端点引脚区（距端边 $\ge 14\text{ px}$）。

2. **近距粘连与「擦边吻合」否决**：维护连续近距计数器（$|y_a(t_i) - y_b(t_i)| < d_{\mathrm{stick}}$，其中 $d_{\mathrm{stick}} \in [3.8, 4.4]\text{ px}$）。若连续近距采样点数超过 `max_stick_samples = 5`，或两线进入近距窗口后**未发生真实穿越即分离**（俗称「吻合/擦碰」，对人类极具误导性），立即否决该候选曲线。

3. **基于 $X$ 分桶的 $O(1)$ 三线共点防护**：将已确认的所有交叉点按桶宽 $w_b = \max(8.0, 1.5 d_{\mathrm{triple}})$ 存入哈希桶 `cross_buckets`。新候选线产生的每个交叉点仅需检索相邻 3 个桶（$b-1, b, b+1$）及其自身新交点对，确保任意两交叉点欧氏距离严格满足 $\|(x_c, y_c) - (x_o, y_o)\|_2 \ge d_{\mathrm{triple}}$（$3.0\text{–}5.2\text{ px}$）。

4. **目标线最低拓扑复杂度与抗 VLM 背景层**：强制目标线经历不少于 `12 / 18 / 24 / 30` 次清晰交叉；画布底层叠加无缝柔和纸纹（`grain_strength` 6.5%–7.5%）与 **54–118 条同色系低对比度（19%–24%）弯曲及断续干扰短弧**；题面文字绝不泄露起点字母，仅以左侧珊瑚红箭头与高亮圆环指示起点，逼迫模型必须跨空间关联视觉锚点与曲线拓扑。

| 难度档位 | 画布尺寸 (px) | 线数 $N$ | 目标最少交叉 | 最小交角 $\theta_{\min}$ | 防粘连距 $d_{\mathrm{stick}}$ | 三线防聚距 $d_{\mathrm{triple}}$ | 谐波阶数 $K$ | 低对比干扰短弧 | 布局预算 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `easy` | $640 \times 360$ | 8 条 | $\ge 12$ | $22.5^\circ$ | 4.4 px | 5.2 px | 3 阶 | 54 条（19–23%） | 90 ms |
| `medium` | $680 \times 420$ | 10 条 | $\ge 18$ | $21.5^\circ$ | 4.2 px | 4.4 px | 4 阶 | 76 条（20–24%） | 100 ms |
| `hard` | $720 \times 470$ | 12 条 | $\ge 24$ | $21.0^\circ$ | 4.0 px | 3.6 px | 4 阶 | 96 条（20–24%） | 110 ms |
| `devil` | $760 \times 530$ | 14 条 | $\ge 30$ | $20.5^\circ$ | 3.8 px | 3.0 px | 4 阶 | 118 条（20–24%） | 170 ms |

---

### 3.5 被降级或淘汰机制的实证复盘

在 `AWMC-Verify` 的演进中，我们保留了部分经过工程化打磨但实证抗 VLM 能力不足的引擎作为「手动可选 / 群内娱乐挑战」题型，同时彻底淘汰了无效探针：

- **`note`（舞萌音符与单大圆盘滑条追踪）**：涵盖 17 种题型（含 `slide_trace`、`tail_collision` 撞尾、`triple_each` 无理三押及三类双特征交集）。尽管对人类音游玩家极具趣味性，但 Probe B（4/4）与 Round 2 `slide_trace`（3/3）均被前沿推理 VLM 100% 破解，因此从默认防线池中降级为手动可选。
- **`mirror`（舞萌曲绘镜像找不同）**：虽已叠加外圈舞萌 8 键音符遮挡与 NumPy $48\times 48$ 手性过滤，但在「多同 1 异」拓扑下无法根除跨格聚类与文字镜像 OCR 泄露，故不进入默认防线池。
- **Probe D（相位错位高频条纹错视字）**：在诊断探针中被 VLM 破解 **3/4（75.0%）**，且高频黑白条纹极易造成人眼莫尔效应眩晕，属于「双输方案」，实证直接淘汰。

---

### 3.6 多选随机池与一次性 HMAC-SHA256 验证令牌协议

在调度与协议层，`AWMC-Verify` 采用**「多选随机池 + 防连续重复 + 一次性绑定令牌」**的纵深架构：

1. **多选随机池策略**：引擎支持逗号分隔的任意组合（如 `maimai,wire`、`wire,motion`），并接受 `exclude_kind` 参数尽量避免同一用户连续两题抽到相同引擎。在 `maimaiDX-QueryBot` 生产环境中，入群验证默认 `maimai`、签到/邮箱门禁默认 `maimai,wire`、人机挑战默认 `maimai,wire,nyan`；而在面向无游戏背景的通用 Web 站点中，推荐配置 **`wire,motion`**（纯算法、零外部版权资产、双感知正交防线）。
2. **双形态状态与令牌协议**：
   - **IM Bot 内存门禁模式**：服务端在 `_pending` 字典维护 `(scope, user_key) -> GateItem(answer, kind, expires_at, attempts_left)`，容量上限 5,000 条并自动按过期时间清理；默认 TTL = **120 秒**，最大作答次数 = **1 次**（答错或答对均立即销毁记录，杜绝同一题重复试错）。
   - **Web / FastAPI 挑战与一次性 `pass_token` 签名协议**：在独立部署模块 `awmc-verify/backend/`（`server.py` + `store.py`）中，服务端通过 `POST /api/captcha/challenge` 签发随机 24 字节 URL-safe `token`（默认 TTL = 90 秒，可配 15–600 秒；容量上限 10,000 条并发挑战）、Data URI 图像与智能作答元数据（`input_mode`、`options`、`digits`）；用户提交答案经 `POST /api/captcha/verify` 核对通过并**原子核销 `token`** 后，`ChallengeStore` 使用密钥 $K_{\mathrm{secret}}$ 签发短期（默认 `pass_ttl_seconds = 300`）一次性通行凭证 `pass_token`：

$$
\text{payload} = \mathrm{Base64URL}\!\Big(\mathrm{CanonicalJSON}\big(\{\texttt{iss}, \texttt{jti}, \texttt{kind}, \texttt{difficulty}, \texttt{iat}, \texttt{exp}, \texttt{elapsed\_ms}\}\big)\Big)
$$

$$
\text{pass\_token} = \text{payload} \;\Vert\; \texttt{"."} \;\Vert\; \mathrm{Base64URL}\!\Big(\mathrm{HMAC\text{-}SHA256}(K_{\mathrm{secret}}, \text{payload})\Big)
$$

业务后端在表单提交接口调用 `POST /api/captcha/validate-pass`（采用 `hmac.compare_digest` 常量时间验签 + `_active_passes` 内存表按 `jti` 原子消费，上限 20,000 条并自动过期清理），确保每个 `pass_token` 严格仅可消费一次、防重放且不可伪造。

---

## 4. 实证红队评估：三轮匿名盲测与五路探针消融实验

### 4.1 实验设计与盲测协议

为确保评估结果不受数据污染、源码泄露或主观偏见影响，我们在整套迭代过程中执行了严格的**黑盒匿名盲测协议**：

1. **隔离盲测环境**：每次测试使用独立生成脚本批量导出匿名编号图片（如 `q01.png`–`q20.png` 或 `q01.gif`），剥离所有文件名提示、题库元数据与源码上下文，仅向前沿高阶推理 VLM 提供图像及与真实终端用户完全一致的自然语言题干；
2. **明确防线目标**：鉴于 4–12 选 1 的随机猜测期望为 $8.3\%\text{–}25.0\%$，且生产门禁采取「单次作答机会 + 120 秒超时」的硬约束，我们设定单题型**VLM 盲测破解率严格低于 $45\%$**（或在典型交互时限内大概率推理超时）作为主力防线的准入红线；
3. **跨题参照偏差控制**：在批量送测时，若同批次内偶然重复出现同一目标角色（例如 Round 3 批次中连续 3 题目标均为 `纱露朵`），模型可能利用同批多图交叉比对获得真实线上单题场景不存在的额外信息；我们在汇总分析中同时报告原始批次结果与剔除同批交叉参照偏差后的独立单题统计，确保评估严谨透明。

### 4.2 对抗演化全流程总览

```mermaid
flowchart TD
    R1["Round 1 基线盲测（20题）— 总破解率 19/20（95.0%）：Chara 7/8 · Note 6/6 · Wire 6/6"]
    P1["Probe v1 五路诊断探针（20题）— A: motion 0/4（0%） | C: 蓝图 Chara 1/4（25%） | E: 有机 Wire 2/4（50%） | D: 条纹字 3/4（75%） | B: 硬核 Note 4/4（100%）"]
    R2["Round 2 生产池盲测（20题）— 总破解率 14/20（70.0%）：蓝图 Chara 2/6（看板娘 0/4） | Wire 10线 2/4 | 单盘 slide_trace 3/3（100%）"]
    R3["Round 3 加固收官盲测（20题）— Chara 独立单题 7/18（38.9%） | Wire 加密 4/10（40.0%，2题超时 >480s） | Motion 0/4（0.0%）"]

    R1 -->|"定位 5 大 VLM 破解漏洞"| P1
    P1 -->|"淘汰 D/B · 蓝图与有机缠绕进生产"| R2
    R2 -->|"删9张东方 · 避素白熊/草帽熊 · 加密 Wire"| R3
```

### 4.3 定量实验结果汇总

#### 表 1：三轮匿名盲测与五路诊断探针分项实证数据（共 80 题盲测 + 专项复测）

| 实验阶段 | 测试机制 / 题型分组 | 样本数 | VLM 命中数 | VLM 破解率 | 关键诊断观察与工程决策 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Round 1**（基线，20 题） | 彩色 `chara`（早期未隔离画风/含联动） | 8 | 7 | **87.5%** | 依赖发色/瞳色百科先验、画风差异、东方角色排除 |
| | 静态 `note`（常规 + 复合音符） | 6 | 6 | **100.0%** | 静态高清图语义读谱零阻力 |
| | 单色分列编织 `wire` v1（含水平平台） | 6 | 6 | **100.0%** | 逐列跟踪水平平台退化为状态机 |
| | **Round 1 合计** | **20** | **19** | **95.0%** | **全面失守，触发架构级重构** |
| **Probe v1**（五路探针，20 题） | **Probe A**：`motion`（RDK 动态噪点 GIF） | 4 | 0 | **0.0%** | 单帧均值差 $< 0.005$，模型仅见雪花全部放弃盲猜 ✅ |
| | **Probe B**：硬核 `note`（撞尾/无理/双交集/绝赞WiFi） | 4 | 4 | **100.0%** | 即使叠加硬核音游术语仍 100% 破解 ❌ |
| | **Probe C**：`chara_duotone`（蓝图双色调单色角色） | 4 | 1 | **25.0%** | 剥离色度后破解率骤降 62.5 个百分点 ✅ |
| | **Probe D**：相位错位高频条纹错视字 | 4 | 3 | **75.0%** | 高分辨率 ViT 仍能读字且伤眼，直接淘汰 ❌ |
| | **Probe E**：`tangled_wire` v1（无平台有机缠绕） | 4 | 2 | **50.0%** | 去列去白边初版即腰斩，确立重点优化方向 ⚡ |
| **Round 2**（生产池，20 题 + 复测） | 蓝图 `chara`（含熊类与看板娘） | 6 | 2 | **33.3%** | **8 位看板娘 0/4（0.0%）**；答对 2 题暴露草帽青柠熊 2 选 1 与素白迪拉熊线索 |
| | 合并统计：Probe C + Round 2 看板娘 | 8 | 1 | **12.5%** | 蓝图色度剥离对舞萌看板娘具有压倒性防御效果 |
| | 有机缠绕 `wire`（10 线 `hard` 子集） | 4 | 2 | **50.0%** | 10 线已具杀伤力，但 6/8 线基础档位仍偏高 |
| | 单大圆盘交叉滑条 `note:slide_trace` | 3 | 3 | **100.0%** | 静态高清大圆盘滑条追踪仍被完全求解，正式降级 ❌ |
| | **Round 2 生产池合计** | **20** | **14** | **70.0%** | 锁定最后两处结构残余（熊类池与低线数 Wire） |
| **Round 3**（收官加固，20 题） | 加密收束 `wire`（8/10/12/14 线密缠） | 10 | 4 | **40.0%** | **突破 $< 45\%$ 红线**；其中 2 题 12 线 `hard` 直接导致单批思考超时 **$> 480\text{ s}$** ✅ |
| | 加固蓝图 `chara`（82 纯原创 · 90% 看板娘） | 18\* | 7\* | **38.9%**\* | 剔除 9 张东方联动与素白/草帽捷径，**合并独立单题 7/18（38.9% $< 45\%$）** ✅ |
| | 护眼优化版 `motion`（3px 粗体 RDK） | 4 | 0 | **0.0%** | 单帧统计特性保持零退化，**0.0% $< 45\%$** ✅ |

> **注（\*）**：Round 3 专项抽取 10 道蓝图 `chara` 与 10 道加密 `wire` 共 20 题匿名盲测；在 `chara` 评估中，由于随机批次内偶然同时包含 3 道目标为同一角色（纱露朵）的题目导致模型在同批上下文中产生跨题交叉参照偏差，上表按严格独立单题协议合并各轮独立样本统计为 **7/18（38.9%）**，真实反映线上单次独立请求下的 VLM 破解率。

#### 表 2：AWMC-Verify 主力防线演进对比总览（基线 vs 终版）

| 验证机制 | 基线 VLM 破解率 | 终版 VLM 破解率 | 破解率绝对降幅 | 是否达标（$< 45\%$） | 适用部署域 |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`motion`（RDK 动态噪点）** | N/A（新增机制） | **0.0%（0/4）** | — | ✅ 达标 | 通用 Web / 社区通用 |
| **`chara`（舞萌蓝图角色）** | 87.5%（7/8） | **38.9%（7/18）** | **$-48.6\%$** | ✅ 达标 | 舞萌等垂直文化社区 |
| **`wire`（有机单色细线）** | 100.0%（6/6） | **40.0%（4/10）** | **$-60.0\%$** | ✅ 达标 | 通用 Web / 社区通用 |
| **`note`（静态音符读谱）** | 100.0%（6/6） | 100.0%（Probe B 4/4；R2 3/3） | $0.0\%$ | ❌ 降级可选 | 仅作娱乐挑战/科普 |
| **`Probe D`（条纹错视字）** | 75.0%（3/4） | 已淘汰 | — | ❌ 淘汰 | 不使用 |

### 4.4 深度案例剖析：联网搜索增强 Agent（$\mathcal{A}_4$）为何仍栽在单色蓝图立绘上？

一个极具现实意义的安全质疑是：*「如果攻击者不只依赖离线 VLM，而是开启联网搜索、让 AI 现查舞萌 Wiki 百科，蓝图双色调角色题是否会瞬间失效？」*

我们在 Probe C 之后专门进行了外部联网 Agent 红队实测：将一道单色蓝图「找出【乙姬（Otohime）】所在的那一格」样图直接投入开启联网检索能力的前沿商业 AI 系统。整个推理链路完整记录如下：

1. **大规模外部知识检索**：该 AI 主动发起了 **10 组中/日/英文检索关键词**，共阅读并综合了 **46 篇外部网页与 Wiki 资料**，准确查到了乙姬的文字档案（包括龙宫城公主设定、和风服饰、双丸子头/发饰等描述）；
2. **色度缺失导致跨模态对齐崩溃**：当模型试图把文本百科锚定回 9 格单色蓝图立绘时，由于发色（珊瑚粉/红/黑/金）、瞳色与服装主色调全部被坍缩为相同的「深藏青—天蓝—雪白」明暗梯度，模型失去了最强的跨模态过滤特征；
3. **语义幻觉与错误锁定**：最终该 AI 将视线锁定在另一格饰品轮廓复杂但实为兔耳角色**拉兹（Ras）**的立绘上，并给出了看似自洽的错误推理。

该案例从实证层面揭示了一个深层机理：**联网搜索只能补全「文本先验知识」，却无法弥补视觉前端因色度剥离和同画风密集干扰所造成的「细粒度跨模态接地（Fine-Grained Grounding）鸿沟」**。人类玩家并不依赖「读百科 $\to$ 逐条核对文字标签」的符号推理路径，而是依靠整体格式塔面孔与造型表征在 1 秒内完成直觉匹配——这正是领域语义与感知非对称结合的威力所在。

### 4.5 推理延迟与「时间墙」经济成本模型

在真实对抗中，衡量 CAPTCHA 有效性的指标不仅是单题正确率 $p_{\mathrm{ai}}$，还必须纳入**有效时限内的通关率**与**单次成功绕过的算力时间成本**。

在 Round 3 对 10 道加密收束 `wire` 题的盲测中，我们观察到了显著的**推理时间墙效应**：有 **2 道 12 线 `hard` 题目**直接令前沿高阶推理模型在单批次思考中耗尽 **$> 480\text{ 秒}$** 触发超时。而在 `maimaiDX-QueryBot` 生产门禁中，每道题的硬性生存周期（TTL）仅为 $T_{\mathrm{ttl}} = 120\text{ 秒}$，且最多允许 1 次作答。

设模型对某引擎的条件正确率为 $p_{\mathrm{ai}}$，在业务时限 $T_{\mathrm{ttl}}$ 内完成推理的概率为 $p_{\mathrm{in\text{-}time}}(T_{\mathrm{ttl}})$，则单次挑战的有效破解概率为：

$$
P_{\mathrm{eff}} = p_{\mathrm{ai}} \cdot p_{\mathrm{in\text{-}time}}(T_{\mathrm{ttl}})
$$

即使保守假设攻击者对 `wire` 12 线题在 120 秒内仅因超时损失 20%–30% 的完成率，其单次有效通关率也将进一步压低至 $0.40 \times 0.75 = 30.0\%$ 以下；而若服务端采用 $k$ 轮连续挑战（如高危风控触发 2 题连验），攻击者连续通关概率将呈指数衰减为 $P_{\mathrm{eff}}^k$（如 $0.30^2 = 9.0\%$），而每次尝试却需支付数十秒高阶推理 API 的显著 Token 账单，彻底击穿自动化批量刷号/刷签到的经济盈亏平衡点。

---

## 5. 工程实现、延迟/体积性能基准与开源 Web 组件集成指南

### 5.1 异步无阻塞渲染与零外部依赖架构

在 Python 异步事件循环（如 NoneBot 2 / FastAPI / Starlette）中，密集的 NumPy 矩阵变换、Pillow $2\times$ 超采样 `LANCZOS` 缩放与 GIF LZW 编码属于 CPU 密集型任务，若直接运行在主事件循环中将导致高并发请求阻塞。`AWMC-Verify` 在工程实现上遵循四项生产级规范：

1. **线程隔离执行**：所有同步生成入口 `generate_sync(...)` 均通过 `asyncio.to_thread(...)`（或独立渲染进程/线程池）卸载出事件循环；
2. **多级只读缓存**：字体句柄（`_FONT_CACHE`）、预处理后的蓝图双色调角色立绘（`_SPRITE_CACHE`）、径向暗角遮罩（`_VIGNETTE_CACHE`）、抗锯齿圆形投影（`_SHADOW_DISC_CACHE`）以及目录文件索引均采用线程安全内存缓存，避免重复磁盘 I/O 与重复色彩映射；
3. **布局时间预算保护**：`wire` 引擎在几何搜索外层设置硬时间预算（`layout_budget_s` 为 90–170 ms），一旦已有合格备选布局且达到预算即安全返回最优结果，消除极端随机种子导致的尾部延迟尖峰；
4. **极端环境优雅降级**：`motion` 与 `wire` 为 100% 纯算法生成，不依赖任何外部图片；`chara`、`note`、`mirror` 在缺失本地贴图或曲绘目录的 CI/容器环境下，自动回退至内置矢量几何徽记或星空底盘，保证服务永不崩溃。

### 5.2 实测性能与传输体积基准

我们在本地开发机单线程热态环境（Python 3.12 / Pillow + NumPy，无 GPU 加速，每档连续采样 5 次取均值与区间）下对五大引擎的全部 4 档难度进行了实测基准评估，结果如表 3 所示：

#### 表 3：AWMC-Verify 五大视觉引擎实测生成延迟与资源体积基准

| 引擎模块 | 难度档位 | 平均延迟 (ms) | 延迟区间 (ms) | 平均体积 (KB) | 体积区间 (KB) | MIME 类型 | 外部素材依赖 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`motion`**（主力） | `easy` (3位/3px) | **12.4** | 11.8–13.1 | **59.9** | 59.8–60.0 | `image/gif` | 无（纯算法） |
| | `medium` (4位/3px) | **16.2** | 14.8–18.2 | **69.7** | 69.6–69.8 | `image/gif` | 无（纯算法） |
| | `hard` (4位/2px) | **19.8** | 18.9–21.0 | **92.6** | 92.6–92.6 | `image/gif` | 无（纯算法） |
| | `devil` (5位/2px) | **26.1** | 22.5–31.3 | **115.0** | 114.9–115.1 | `image/gif` | 无（纯算法） |
| **`wire`**（主力） | `easy` (8线) | **47.4** | 43.7–52.1 | **308.9** | 307.4–311.1 | `image/png` | 无（纯算法） |
| | `medium` (10线) | **66.5** | 56.5–77.0 | **395.8** | 393.2–399.1 | `image/png` | 无（纯算法） |
| | `hard` (12线) | **123.0** | 71.8–238.7 | **483.9** | 481.2–485.3 | `image/png` | 无（纯算法） |
| | `devil` (14线) | **126.4** | 96.3–176.2 | **586.0** | 582.5–589.2 | `image/png` | 无（纯算法） |
| **`chara`**（社区主力） | `easy` (2×2) | **287.5** | 283.5–294.4 | **271.2** | 265.2–277.4 | `image/png` | 本地立绘 + 曲绘 |
| | `medium` (3×2) | **355.3** | 305.3–383.6 | **339.8** | 330.6–353.2 | `image/png` | 本地立绘 + 曲绘 |
| | `hard` (3×3) | **533.2** | 438.3–793.0 | **465.0** | 444.0–480.4 | `image/png` | 本地立绘 + 曲绘 |
| | `devil` (4×3) | **522.0** | 494.9–560.2 | **525.9** | 518.7–531.6 | `image/png` | 本地立绘 + 曲绘 |
| **`note`**（可选） | `easy` – `devil` | 225.6–812.6 | 199.5–1098.0 | 273.5–360.0 | 219.6–559.5 | `image/png` | 本地贴图 + 曲绘 |
| **`mirror`**（可选） | `easy` – `devil` | 116.8–247.0 | 103.5–321.3 | 206.8–436.9 | 145.2–490.3 | `image/png` | 本地曲绘/贴图 |

> **性能观察**：
> - `motion` 凭借纯 NumPy 矩阵 `np.roll` 与 2 色 P 模式 GIF 调色板编码，不仅达成 **0.0%** VLM 破解率，同时也是速度最快（12.4–26.1 ms，常规 3px 护眼档 12–16 ms，历次压测稳定在 12.5–22.8 ms 区间）、体积最小（59.9–115.0 KB）的引擎，极为适合移动端弱网与高并发网关；
> - `wire` 通过递推三角旋转与 $O(1)$ X 分桶质检，8–14 线全档平均生成耗时仅 **47.4–126.4 ms**（与历史基准 49.8–126.9 ms 高度一致），单核每秒可支撑约 8–20 题生成；
> - `chara` 耗时主要消耗在单格高分辨率曲绘微底的实时高斯模糊与 $2\times$ 超采样合成上（287–533 ms），若生产环境进一步预渲染/预缓存压缩曲绘缩略图，可将耗时压低至 100 ms 以内。

### 5.3 开源 Web 组件（`<awmc-verify>`）集成架构指南

为使 `AWMC-Verify` 不局限于 IM Bot 生态，而是作为通用、可自托管的开源人机验证套件（类似自部署 Turnstile / Altcha 替代方案）服务于各类独立 Web 站点与论坛系统，我们设计了标准化的三段式 HTTP 交互协议与零依赖原生 Web Component 封装：

```mermaid
sequenceDiagram
    autonumber
    actor User as 人类用户
    participant WC as "awmc-verify Web Component"
    participant VAPI as "AWMC-Verify FastAPI 服务"
    participant APP as "业务应用后端"

    User->>WC: 打开登录/注册/发帖表单
    WC->>VAPI: POST /api/captcha/challenge (types, difficulty, exclude_kind)
    VAPI-->>WC: 200 OK (token, kind, image_data_url, input_mode, options, ttl_seconds)
    WC-->>User: 在 Shadow DOM 中渲染验证码卡片与智能作答控件
    User->>WC: 2~6 秒内点击编号或输入数字作答
    WC->>VAPI: POST /api/captcha/verify (token, answer, elapsed_ms)
    Note over VAPI: 核对答案并原子核销一次性 challenge token
    VAPI-->>WC: 200 OK (ok: true, pass_token, pass_expires_at)
    WC->>WC: 写入隐藏域 awmc_verify_pass_token 并派发 verified 事件
    User->>APP: 提交业务表单（携带 awmc_verify_pass_token）
    APP->>VAPI: POST /api/captcha/validate-pass (pass_token)
    Note over VAPI: 常量时间 HMAC-SHA256 验签 + jti 一次性消费防重放
    VAPI-->>APP: 200 OK (valid: true, kind, difficulty, elapsed_ms)
    APP-->>User: 放行业务请求
```

#### 前端零依赖 HTML 集成示例
在 `awmc-verify/frontend/awmc-verify.js` 中，组件基于标准 Custom Elements v1 与 Shadow DOM 样式隔离实现，支持 `light` / `dark` 主题切换、智能作答模式（编号快捷按钮 / 动图定长数字输入）、`verified` / `failed` / `expired` / `loaded` 标准事件冒泡，以及 `refresh()`、`reset()`、`getPassToken()` 实例方法：

```html
<!-- 1. 引入 AWMC-Verify 零依赖原生 Web Component -->
<script src="/static/awmc-verify.js"></script>

<!-- 2. 在目标表单中嵌入组件（跨社区默认推荐 wire,motion；舞萌社区可选 maimai,wire） -->
<form action="/api/register" method="POST">
  <input type="email" name="email" required placeholder="输入邮箱" />

  <awmc-verify
    api-base="https://verify.example.com"
    types="wire,motion"
    difficulty="medium"
    theme="light"
  ></awmc-verify>
  <!-- 验证通过后自动维护隐藏表单域 name="awmc_verify_pass_token" -->

  <button type="submit">注册账号</button>
</form>

<script>
  document.querySelector("awmc-verify").addEventListener("verified", (e) => {
    console.log("Pass token ready:", e.detail.passToken, "elapsed(ms):", e.detail.elapsedMs);
  });
</script>
```

#### 业务后端一次性 `pass_token` 核验示例（Python）
业务应用既可直接请求 `POST /api/captcha/validate-pass` 由 `AWMC-Verify` 服务完成原子核销，也可在共享 `AWMC_VERIFY_SECRET` 与防重放缓存（如 Redis `SETNX`）的微服务架构下执行本地常量时间验签：

```python
import hmac, hashlib, base64, json, time

def verify_awmc_pass_token(pass_token: str, secret: bytes, consumed_jtis: set) -> bool:
    try:
        payload_b64, sig_b64 = pass_token.split(".", 1)
        expected_sig = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        actual_sig = base64.urlsafe_b64decode(sig_b64 + "=" * (-len(sig_b64) % 4))
        if not hmac.compare_digest(expected_sig, actual_sig):
            return False
        raw = base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4))
        claims = json.loads(raw.decode("utf-8"))
    except Exception:
        return False

    now = int(time.time())
    jti = claims.get("jti")
    if claims.get("iss") != "awmc-verify" or not jti or jti in consumed_jtis:
        return False
    if now > int(claims.get("exp", 0)):
        return False

    consumed_jtis.add(jti)  # 生产环境建议使用 Redis SETNX + EXPIRE 原子防重放
    return True
```

---

## 6. 安全性讨论、可访问性权衡、版权合规与局限性

### 6.1 场景适配矩阵：社区内角色题 vs 跨社区通用组合

`AWMC-Verify` 的一个核心设计洞察在于：**不存在放之四海而皆准的单一验证题型，必须区分「垂直文化社区」与「开放公共互联网」两类用户画像**。

| 部署场景 | 推荐题型池配置 | 推荐难度 | 人类典型耗时 | VLM 抗性表现 | 适配理由 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **舞萌 / 二次元垂直社区**（IM Bot 签到、入群、论坛绑定） | `maimai,wire`（或 `maimai,wire,motion`） | `medium` / `hard` | 2–5 s | `chara` 38.9% / `wire` 40.0%（+超时墙） | 社区玩家对看板娘辨识极快且有亲切感，同时兼防外部无关脚本与营销号 |
| **跨社区通用 Web 站点**（博客评论、注册表单、公开 API 门禁） | **`wire,motion`** | `medium` / `hard` | 1–6 s | `motion` 0.0% / `wire` 40.0%（+超时墙） | **零垂直文化知识门槛、零外部版权图片依赖、纯算法毫秒生成** |
| **高风险防刷接口**（短信/邮箱验证码发送、抽奖抢购） | `motion` + `wire`（`hard`）或双题连验 | `hard` | 3–8 s | 单题 $0\%\text{–}30\%$，双题联乘 $< 10\%$ | 叠加 120s TTL 时间墙与单次试错销毁，彻底打穿商业 VLM 成本模型 |

### 6.2 应对定制化攻击者（$\mathcal{A}_5$）的纵深防御

前文已明确 `AWMC-Verify` 的核心目标是拦截低成本通用 VLM（$\mathcal{A}_1$–$\mathcal{A}_4$）。但若系统开源普及，针对性对手（$\mathcal{A}_5$）可能为单一引擎开发定制化计算机视觉求解器。Xu 等人在 USENIX Security 2012 / IEEE TDSC 2014 上曾指出，基于 2D 恒定投影的运动验证码在遭遇专用多帧光流叠加攻击时存在被攻破风险 [10]。针对三类主力引擎，我们梳理潜在 $\mathcal{A}_5$ 攻击面与纵深缓解对策：

1. **针对 `motion` 的帧差 / 光流累积攻击**：
   - *攻击原理*：读取 GIF 全部帧序列，计算相邻帧像素差 $|F_{t+1} - F_t|$ 或估计局部光流场，对运动一致性区域聚类即可还原隐藏数字轮廓。
   - *纵深缓解*：在 `medium`/`hard`/`devil` 档位中，前景与背景**同时运动**（普通帧差在全图均为高噪点，无法区分前景与背景）；`devil` 档进一步引入随机全帧 1 px 像素抖动（`frame_jitter_px=1`）与对角反向对流，破坏固定坐标像素差分；更进一步，未来可在前景/背景之间引入**有限点生命周期（Limited-Lifetime Dots）**或非刚体平滑速度场调制，显著抬高光流聚类难度。
2. **针对 `wire` 的二值化骨架提取与路径追踪攻击**：
   - *攻击原理*：通过颜色阈值过滤低对比度干扰弧（对比度 20–24% 低于主线 100%），对主线骨架化后在交点处按局部切线外推连接，还原连通路径。
   - *纵深缓解*：一方面通过多选随机池迫使攻击者同时维护多套异构求解器；另一方面可将干扰短弧对比度与曲率分布进一步向主线逼近（或引入局部轻微灰度渐变、细微墨水渗化纹理与动态线宽抖动），使简单阈值分割产生大量断点与伪分支。
3. **针对 `chara` 的垂直领域定向微调攻击**：
   - *攻击原理*：抓取公开舞萌 Wiki 立绘并套用相同蓝图双色调滤波，微调轻量级分类器（如 DINOv2 / ConvNeXt）。
   - *纵深缓解*：生产站点应持续扩充非公开/季节限定版本立绘、动态随机化蓝图色调映射曲线与局部透视/裁切/曲绘背景遮罩，并与 `wire`/`motion` 混合调度。

### 6.3 可访问性与护眼权衡

可用安全（Usable Security）要求防御机制不能以牺牲特定人群的基本访问权为代价：

- **色觉障碍（色盲/色弱）友好**：`chara` 采用纯单色明暗蓝图、`wire` 仅在起点箭头使用高明度差异的几何箭头形状（即使全灰度观看依然可见显眼右向箭头）、`motion` 为黑白高对比度二值噪点，**三类主力引擎均不依赖色相区分核心答案**，天然对红绿色盲及全色盲用户友好；
- **视觉疲劳与光敏性安全**：`motion` 虽将对比度柔化为 `(28, 32, 40)` / `(236, 240, 246)` 并放大至 `3px` 粗体元胞以降低闪烁感，但对于前庭敏感或光敏性用户，持续滚动噪点仍可能带来轻微不适。因此，在 `<awmc-verify>` 实际部署中，配合多选池（`types="wire,motion"`）提供的换题刷新（自动携带 `exclude_kind` 切换至静态题）即可让用户一键切回静态细线题，并建议业务页面结合 `prefers-reduced-motion: reduce` 媒体查询自动优先将 `types` 设为静态 `wire`；
- **非视觉辅助通道**：对于视障屏幕阅读器用户，视觉 CAPTCHA 均存在天然壁垒，生产部署可配合低频音频验证或人工申诉白名单作为无障碍补充通道。

### 6.4 素材版权合规声明

在开源发布与学术传播层面，必须严格界定算法代码与游戏版权素材的边界：

- `chara` 引擎在 `maimaiDX-QueryBot` 社区内所使用的 82 张角色立绘及曲绘版权均归 **SEGA Corporation** 及相关版权方所有，仅作为该非商业玩家社区的领域语义防御实证研究样本；
- 独立开源发布的 **`AWMC-Verify` 套件默认仅内置 100% 纯算法生成、零外部版权依赖的 `wire` 与 `motion` 引擎**；`chara` 引擎以**「通用领域双色调图包适配器（Custom Domain Duotone Pack Adapter）」**形式开源提供算法框架与 `manifest.json` 规范，允许任意社区（如高校社团、开源项目、独立游戏或企业内部系统）挂载自有版权或 CC 协议插画素材，而不附带任何受版权保护的第三方商业角色图片。

### 6.5 实验局限性

本着实事求是的学术态度，本文明确记录当前研究的四项局限：

1. **红队样本规模与统计置信区间**：三轮盲测与五路探针共涵盖 80 道严格匿名题目（外加联网搜索与单盘滑条专项复测），受限于前沿高阶推理模型单题耗时长（尤其 12 线 `wire` 触发 $> 480\text{ s}$ 超时）与人工严格逐题核验成本，各细分单元格样本量在 4–18 题之间，存在一定抽样方差；未来有必要依托自动化盲测框架扩充至数百题规模并覆盖多家商业与开源 VLM（如 GPT、Claude、Gemini、Qwen-VL 等家族）的横向对比矩阵；
2. **人类对照组大规模定量实验**：当前人类通过率与耗时（`motion` 0.5–2 s、`chara` 1–3 s、`wire` 4–6 s）主要来自社区开发者与小规模内测玩家反馈，尚未开展类似 Searles 等人 [2] 的大样本盲测人类用户研究（含不同年龄段、移动端小屏与桌面端对比）；
3. **原生视频多模态模型的演进风险**：`motion` 的 0.0% 破解率建立在当前主流 VLM 对 GIF/视频普遍采取稀疏关键帧抽样编码的架构前提之上；随着具备高帧率光流/时空 3D 卷积原生感知能力的新一代视频多模态模型成熟，RDK 动图的防御边界需持续开展动态红队追踪；
4. **单点视觉验证无法替代全链路风控**：任何图形验证码本质上都是提高自动化攻击边际成本的「减速带」，生产环境仍需结合速率限制、账号信誉分与异常行为审计构成纵深防线。

---

## 7. 结论与未来展望

面对多模态大语言模型重塑人机边界的新现实，本文围绕 `AWMC-Verify` 系统性地完成了从「漏洞实证解剖」到「感知非对称机制设计」再到「三轮闭环红队验证与开源组件化」的完整研究闭环。实证数据清晰地表明：依靠增加逻辑嵌套深度（如 `NyanCaptcha`）或静态图谱语义复杂度（如硬核 `note` 题）不仅无法阻挡高阶推理 VLM（破解率高达 95%–100%），反而会急剧恶化人类体验；相反，**回归人类视觉神经系统的底层感知非对称性**——利用短程运动视差构造单帧零信息熵的 RDK 动态噪点（`motion`，0.0% 破解率）、通过蓝图双色调剥离色度先验并严控画风齐性来释放领域视觉记忆（`chara`，38.9% 独立单题破解率且免疫联网 46 篇外部百科检索）、以及基于格式塔光滑连续性与严格几何质检构建无水平平台的密集有机单色缠绕细线（`wire`，40.0% 破解率并诱发 $> 480\text{ s}$ 推理超时墙）——能够在保持人类秒级低摩擦体验的同时，有效重建人机之间的感知与成本鸿沟。

展望未来，`AWMC-Verify` 将沿着三个方向持续演进：

1. **时序视差与领域语义的跨模态融合**：探索将 RDK 动态噪点蒙版从纯阿拉伯数字拓展至简化的社区图标轮廓或旋转手性符号，使攻击者即便构建专用光流脚本还原轮廓，仍需跨过第二层领域语义识别壁垒；
2. **Web 端轻量交互轨迹协同**：在 `<awmc-verify>` 组件中引入非侵入式、注重隐私保护的交互辅助模式（例如允许用户用手指/鼠标沿 `wire` 曲线自由划过辅助追踪，并在服务端验证轨迹与真实曲线几何的局部平滑相关性），实现「帮助人类降摩擦」与「校验生物运动特征」的双重增益；
3. **社区动态轮换题库与持续红队基准**：建立面向前沿 VLM 新版本的季度自动化盲测回归流水线，动态调优谐波频率、交叉角阈值、干扰弧对比度与双色调色阶曲线，使防御体系能够随多模态模型能力演化而持续自适应加固。

---

## 参考文献

[1] Luis von Ahn, Manuel Blum, Nicholas J. Hopper, and John Langford. **CAPTCHA: Using Hard AI Problems for Security**. In *Advances in Cryptology — EUROCRYPT 2003*, Lecture Notes in Computer Science, vol. 2656, pp. 294–311. Springer, 2003.

[2] Andrew Searles, Yoshimichi Nakatsuka, Ercan Ozturk, Andrew Paverd, Gene Tsudik, and Ai Enkoji. **An Empirical Study & Evaluation of Modern CAPTCHAs**. In *Proceedings of the 32nd USENIX Security Symposium (USENIX Security 23)*, pp. 3081–3097, Anaheim, CA, USA, August 2023.

[3] Andreas Plesner, Tobias Vontobel, and Roger Wattenhofer. **Breaking reCAPTCHAv2**. In *2024 IEEE 48th Annual Computers, Software, and Applications Conference (COMPSAC)* / arXiv preprint arXiv:2409.08831, 2024.

[4] Xiwen Teoh, et al. **Are CAPTCHAs Still Bot-hard? Generalized Visual CAPTCHA Solving with Agentic Vision Language Model**. In *Proceedings of the 34th USENIX Security Symposium (USENIX Security 25)*, August 2025.

[5] Junyu Wang, et al. **COGNITION: From Evaluation to Defense against Multimodal LLM CAPTCHA Solvers**. *arXiv preprint* / USENIX Security, 2025.

[6] Zonglin Wu, et al. **MCA-Bench: A Multimodal Benchmark for Evaluating CAPTCHA Robustness Against VLM-based Attacks**. *arXiv preprint*, 2025.

[7] Oliver J. Braddick. **A Short-Range Process in Apparent Motion**. *Vision Research*, vol. 14, no. 7, pp. 519–527, 1974.

[8] David J. Field, Anthony Hayes, and Robert F. Hess. **Contour Integration by the Human Visual System: Evidence for a Local "Association Field"**. *Vision Research*, vol. 33, no. 2, pp. 173–193, 1993.

[9] Johan Wagemans, James H. Elder, Michael Kubovy, Stephen E. Palmer, Mary A. Peterson, Manish Singh, and Rüdiger von der Heydt. **A Century of Gestalt Psychology in Visual Perception: I. Perceptual Grouping and Figure–Ground Organization**. *Psychological Bulletin*, vol. 138, no. 6, pp. 1172–1217, 2012.

[10] Yi Xu, Gerardo Reynaga, Sonia Chiasson, Jan-Michael Frahm, Fabian Monrose, and Paul C. van Oorschot. **Security and Usability Challenges of Moving-Object CAPTCHAs: Decoding Codewords in Motion**. In *Proceedings of the 21st USENIX Security Symposium (USENIX Security 12)*, pp. 49–64, Bellevue, WA, USA, August 2012 (extended version in *IEEE Transactions on Dependable and Secure Computing*, 2014).
