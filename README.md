# AWMC-Verify

> **舞萌元素多模态抗 VLM 网页人机验证组件包**  
> 零前端依赖原生 Web Component (`<awmc-verify>`) + Shadow DOM 样式隔离 + FastAPI 一次性验签服务

AWMC-Verify 将 5 种面向舞萌生态与视觉心理学设计的抗多模态大模型（Anti-VLM）图形验证引擎封装为**独立开箱即用的开源前后端组件包**：前端仅需引入单个脚本即可一行嵌入，后端提供线程安全的一次性 Challenge 生命周期管理与 HMAC-SHA256 `pass_token` 服务端二次核验。

> 📄 **技术研究论文**：[中文学术排版 PDF（16 页）](paper/AWMC-Verify_Paper.pdf) · [Markdown 全文](paper/AWMC-Verify_Paper.md)  
> 详细记录了 80 题三轮匿名红队盲测、五路探针消融、联网搜索 AI 实证案例与 CPU 性能基准。

---

## 核心特性

- **一行嵌入，零前端依赖**：原生 Custom Element `<awmc-verify>`，内置 Shadow DOM 样式完全隔离，兼容原生 HTML、React、Vue、Astro、XenForo 等任意前端框架。
- **5 种多模态抗 VLM 视觉题型**：支持单选与多选随机池（自动尽量规避连续重复题型），同时支持 `easy / medium / hard / devil` 四档难度。
- **自适应智能作答交互**：
  - 编号类题型（`maimai` / `wire` / `note` / `mirror`）自动渲染一键点击的数字快捷键矩阵（`1~4 / 1~6 / 1~8 / 1~9 / 1~10 / 1~12 / 1~14`），手机与 PC 均一步直达；
  - 动图题型（`motion`）自动切换为大号等宽数字输入框 + 回车提交。
- **完整防重放闭环**：
  - Challenge Token 一次性消费（通过、耗尽或 TTL 过期立即销毁）；
  - 核验通过后签发短期 HMAC-SHA256 `pass_token`，并通过隐藏表单字段 `awmc_verify_pass_token` 自动同步给 `<form>`；
  - 业务后端调用 `POST /api/captcha/validate-pass` 完成一次性验签，二次提交自动拦截。
- **双主题与开发者游乐场**：内置 `light`（清透蓝紫糖果风）与 `dark`（暗夜霓虹风）双主题，启动即自带 `/demo` 交互式游乐场。

---

## 支持的 5 种视觉题型

| 题型 ID | 展示名称 | 媒体格式 | 交互模式 | 抗 VLM 核心机制 |
| :--- | :--- | :--- | :--- | :--- |
| `maimai` | 舞萌蓝图角色（推荐） | `image/png` | 一键编号 (`1~4/6/9/12`) | 清透双色调蓝图印刷风剥离发色/瞳色文本线索，同画风池零重复强干扰 |
| `wire` | 有机细线追踪（推荐） | `image/png` | 一键编号 (`1~8/10/12/14`) | 全单色密集有机缠绕曲线，无水平平台与白边挖空，人眼 Gestalt 秒追而 VLM 极易串轨 |
| `note` | 音符与交叉滑条 | `image/png` | 一键编号 (`1~8` 或 `1~4/6/9/12`) | 舞萌圆盘单大盘交叉滑条追踪 + 官方谱面特征（WiFi / EX 保护套 / 绝赞 / 无理配置） |
| `motion` | 3px 护眼动态噪点 | `image/gif` | 数字输入 (`3~5` 位) | Random-Dot Kinematogram 动态视差 GIF，任意单帧纯雪花，循环播放 0.3 秒立体浮现 |
| `mirror` | 曲绘镜像找不同 | `image/png` | 一键编号 (`1~4/6/9/12`) | 外圈音符干扰下的舞萌曲绘/贴图水平镜像手性辨识，高难度叠加任意角度旋转 |

---

## 快速启动

### 1. 安装依赖

```bash
cd awmc-verify
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
```

> 若在主仓库根目录已有 `.venv`（已含 `fastapi`、`uvicorn`、`pillow`、`numpy`），可直接复用。

### 2. 启动验证服务与 Demo 游乐场

```bash
# 方式一：通过 uvicorn 启动
uvicorn backend.server:app --app-dir awmc-verify --host 127.0.0.1 --port 8088

# 方式二：直接运行模块（支持 --host / --port / --reload）
cd awmc-verify
python -m backend.server --host 127.0.0.1 --port 8088
```

打开浏览器访问 `http://127.0.0.1:8088/demo`（访问 `/` 会自动重定向至 `/demo`）即可在开发者游乐场中多选题型、切换难度/主题、体验表单一次性验签并复制实时嵌入代码。

### 3. 独立部署环境变量

本仓库已内置全部纯 Python 核心引擎（`libraries/maimaidx_captcha_*.py`，其中 `wire` 与 `motion` 为 100% 纯算法生成、零外部版权图片依赖；`chara` / `note` / `mirror` 无外部图包时自动降级为内置矢量徽记，详见 [`libraries/assets/README.md`](libraries/assets/README.md)）。独立打包或容器化部署时可通过以下环境变量自定义路径与密钥：

| 环境变量 | 说明 | 默认值 |
| :--- | :--- | :--- |
| `AWMC_VERIFY_LIB_DIR` / `MAIMAI_CAPTCHA_LIB_DIR` | 指向包含 `maimaidx_captcha_*.py` 的目录 | 自动优先加载仓库内置 `./libraries` |
| `AWMC_VERIFY_STATIC_DIR` / `MAIMAI_CAPTCHA_STATIC_DIR` | 指向可选字体/曲绘静态资源目录 | 自动探测（缺失时优雅降级为内置矢量兜底） |
| `AWMC_VERIFY_SECRET` | HMAC-SHA256 签发 `pass_token` 的服务端密钥 | 进程启动随机 32 字节 |
| `AWMC_VERIFY_CORS_ORIGINS` | 逗号分隔的允许跨域来源 | `*` |
| `AWMC_VERIFY_TYPES` | 固定题型池，英文逗号分隔。配置后忽略客户端 `types` 和 `exclude_kind` | 未设置，沿用组件选择 |
| `AWMC_VERIFY_MIN_DIFFICULTY` | 服务端难度下限，保留客户端请求的更高难度 | `easy` |
| `AWMC_VERIFY_MAX_ATTEMPTS` | 同一题最多作答次数，范围 1–5 | 上限 5，默认请求 1 |
| `AWMC_VERIFY_MAX_TTL_SECONDS` | 题目有效期上限，范围 15–600 秒 | 上限 600 秒，默认请求 90 秒 |

### 4. 生产环境的出题策略

公开访问的服务应在服务端固定题型池，并限制单题尝试次数和有效期。以下示例只使用不需要外部素材的两种题型。有完整角色素材包的站点可改为 `maimai,wire,note`。切换前确认业务插件允许池内全部题型，并给前端保留相同的配置。

```dotenv
AWMC_VERIFY_TYPES=wire,motion
AWMC_VERIFY_MIN_DIFFICULTY=medium
AWMC_VERIFY_MAX_ATTEMPTS=1
AWMC_VERIFY_MAX_TTL_SECONDS=90
```

策略在创建应用时读取，配置错误会阻止启动。未配置时保留已有请求行为。组件和演示页共用同一策略，显示时请使用服务端返回的实际题型、难度和剩余次数。角色题无素材时使用的几何占位图只适合联调，正式启用前应核查题面是否可辨认。

当前题目和一次性通行凭证都保存在进程内，建议单进程运行。仅共享密钥无法同步不同进程的题目与消费记录。请在受信任的入口处另行限制重复取题，并由业务后端调用 `validate-pass`。客户端的 `elapsed_ms` 仅供展示，不应用于放行。

中等难度角色题和非简单镜像题在每个格子内独立微调旋转与缩放，保持格子位置和作答规则不变。评估效果时按题型与难度分别记录真人首答正确率、中位用时、换题率和授权离线模型首答正确率。只用一次性新题对照，避免将接口测试结果当成模型识别率。

---

## 一行嵌入 HTML 示例

```html
<script src="https://verify.example.com/static/awmc-verify.js"></script>

<form action="/login" method="POST">
  <input type="text" name="username" required />

  <!-- 自动同步隐藏字段 <input type="hidden" name="awmc_verify_pass_token"> -->
  <awmc-verify
    api-base="https://verify.example.com"
    types="maimai,wire"
    difficulty="medium"
    theme="light">
  </awmc-verify>

  <button type="submit">登录</button>
</form>

<script>
  const verifyEl = document.querySelector("awmc-verify");

  verifyEl.addEventListener("verified", (e) => {
    // { passToken, token, kind, type, elapsedMs, expiresAt }
    console.log("验证通过:", e.detail.passToken);
  });

  verifyEl.addEventListener("failed", (e) => {
    console.log("验证失败:", e.detail.status, e.detail.attemptsLeft);
  });

  verifyEl.addEventListener("expired", () => {
    console.log("题目已过期");
  });
</script>
```

### `<awmc-verify>` 属性与方法

| 属性 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `api-base` | `""`（同源） | 后端服务基础地址，末尾无需斜杠 |
| `types` | `"maimai,wire"` | 逗号分隔的单选或多选题型随机池（支持 `maimai,wire,note,motion,mirror`） |
| `difficulty` | `"medium"` | 难度：`easy` / `medium` / `hard` / `devil` |
| `theme` | `"light"` | 主题：`light` / `dark`（动态修改立即生效，不刷新题目） |
| `max-attempts` | `"1"` | 单题最大尝试次数（`1~5`） |
| `ttl-seconds` | `"90"` | 单题有效期秒数（`15~600`） |
| `field-name` | `"awmc_verify_pass_token"` | 自动写入的隐藏表单 `<input>` 字段名 |

实例方法：
- `el.refresh()`：重新拉取一道新题（多选池自动传入 `exclude_kind` 减少连续重复）
- `el.reset()`：清空已通过状态与隐藏字段并重新出题
- `el.getPassToken()`：获取当前 `pass_token`（未通过时返回 `null`）

---

## REST API 文档

### 1. 查询题型与难度元数据

`GET /api/captcha/types`

返回全部 5 种题型的 `id / label / description / media_type / input_mode / recommended` 以及 4 档难度元数据与默认配置。

### 2. 签发验证码题目

`POST /api/captcha/challenge`

请求体：
```json
{
  "types": ["maimai", "wire"],
  "difficulty": "medium",
  "max_attempts": 1,
  "ttl_seconds": 90
}
```
> `types` 同时兼容逗号分隔字符串（如 `"maimai,wire,note"`）。

响应示例：
```json
{
  "token": "k9Q7...",
  "kind": "chara",
  "type": "maimai",
  "type_label": "舞萌蓝图角色",
  "difficulty": "medium",
  "difficulty_label": "中等",
  "question": "请找出图中【莎玛】所在的那一格，直接回复编号（1~6）",
  "answer_hint": "回复 1~6 中的一个数字",
  "mime_type": "image/png",
  "image_data_url": "data:image/png;base64,iVBORw0KGgo...",
  "input_mode": "choice",
  "options": ["1", "2", "3", "4", "5", "6"],
  "digits": null,
  "ttl_seconds": 90,
  "expires_at": 1765340090,
  "max_attempts": 1
}
```

### 3. 提交作答并换取 `pass_token`

`POST /api/captcha/verify`

请求体：
```json
{
  "token": "k9Q7...",
  "answer": "3",
  "elapsed_ms": 2410
}
```

响应示例（通过）：
```json
{
  "ok": true,
  "status": "passed",
  "pass_token": "eyJkaWZmaWN1bHR5Ijoi...",
  "pass_expires_at": 1765340390,
  "attempts_left": 0,
  "kind": "chara",
  "elapsed_ms": 2410,
  "message": "人机验证已通过。"
}
```
`status` 取值：`passed`（通过）、`wrong`（答错但可重试）、`exhausted`（次数耗尽并销毁）、`expired`（超时销毁）、`invalid`（不存在或已被消费）。

### 4. 业务后端一次性验签 `pass_token`

`POST /api/captcha/validate-pass`

业务表单提交时，由**你的业务后端**携带客户端传入的 `awmc_verify_pass_token` 请求本接口完成二次核验（验证 HMAC-SHA256 签名与有效期，并立即消费 `jti` 防止重放）：

```json
// 请求
{ "pass_token": "eyJkaWZmaWN1bHR5Ijoi..." }

// 首次核验响应
{
  "valid": true,
  "expires_at": 1765340390,
  "issued_at": 1765340090,
  "kind": "chara",
  "difficulty": "medium",
  "elapsed_ms": 2410
}

// 重复提交响应
{
  "valid": false,
  "expires_at": 1765340390,
  "reason": "already_consumed_or_unknown"
}
```

---

## 运行测试

```bash
python3 -m py_compile awmc-verify/backend/*.py awmc-verify/tests/test_web_captcha_api.py
node --check awmc-verify/frontend/awmc-verify.js
python3 awmc-verify/tests/test_web_captcha_api.py
```

---

## 开源协议与素材版权声明

- **源代码**：本项目全部自研代码（Web Component、后端服务、有机细线 / 动态噪点算法与矢量兜底渲染器）基于 [MIT License](./LICENSE) 开源。
- **第三方游戏素材**：舞萌 DX（maimai DX）相关商标、角色立绘、曲绘与音符贴图版权归 **SEGA CORPORATION** 及各自版权方所有，**不包含在本项目 MIT 协议授权范围内**。独立部署时请自行遵守相关素材授权，或仅启用纯程序化无素材依赖的 `wire` / `motion` 及内置矢量兜底模式。
