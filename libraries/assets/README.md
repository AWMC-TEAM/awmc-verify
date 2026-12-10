# 自定义社区素材挂载说明（Custom Domain Asset Packs）

本开源仓库默认内置 100% 纯算法生成、零版权图片依赖的 `wire`（密集有机单色细线）与 `motion`（RDK 动态噪点视差 GIF）引擎；`chara`、`note`、`mirror` 在未挂载外部图包时会自动使用内置矢量几何徽记与星空底盘优雅降级，保证开箱即用。

如需在垂直社区（例如游戏社群、高校社团、开源社区）中启用自定义蓝图双色调角色辨识（`chara` / `maimai`），请按以下结构挂载自有版权或 CC 协议素材（本仓库**不包含**任何第三方商业游戏版权图片）：

```text
libraries/assets/captcha_charas/
├── manifest.json
├── char_001.png
└── ...
```

`manifest.json` 条目格式示例：

```json
[
  {
    "id": "char-001",
    "char_key": "salt",
    "name_zh": "角色名称",
    "group": "girl",
    "style": "chibi",
    "askable": true,
    "classic": true,
    "file": "char_001.png"
  }
]
```

也可以通过环境变量 `AWMC_VERIFY_STATIC_DIR` 指定外部静态资源目录（字体位于 `font/`、背景封面位于 `mai/cover/`）。
