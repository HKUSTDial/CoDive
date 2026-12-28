<div align="center">

# ✦ CoDive

### **与你并肩协作的全双工、自进化桌面与移动端智能体**

*开口指挥电脑，让它在零冲突后台沙盒中独立干活；*  
*随时屏幕教学、语音插话打断、动鼠标无感接管 —— 并且通过四层 RSI 越用越快、越点越准。*

<p>
  <a href="README.md"><strong>English</strong></a> &nbsp;·&nbsp; <strong>简体中文</strong> &nbsp;·&nbsp; <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><strong>📥 下载 Windows 免安装傻瓜版 (CoDive.exe)</strong></a> &nbsp;·&nbsp; <a href="assets/codive-promo.mp4"><strong>🎬 产品发布演示片 (1080p)</strong></a> &nbsp;·&nbsp; <a href="docs/EdgeJev_Offline_CUA_Academic_Reference.md"><strong>📄 EdgeJev 离线低算力架构白皮书</strong></a> &nbsp;·&nbsp; <a href="docs/proposals/streaming-imitation.md"><strong>📐 流式模仿提案 (RFC)</strong></a>
</p>

<p>
  <a href="https://github.com/HKUSTDial"><img src="https://img.shields.io/badge/HKUST(GZ)-DIAL%20%E5%AE%9E%E9%AA%8C%E5%AE%A4-003366?style=flat-square" alt="HKUST(GZ) DIAL Lab" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><img src="https://img.shields.io/badge/版本-0.6.0-0A84FF?style=flat-square" alt="Version 0.6.0" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/releases/latest"><img src="https://img.shields.io/badge/Windows%20傻瓜版-单文件%20EXE%20直下即用-0078D4?style=flat-square&logo=windows" alt="Download CoDive.exe" /></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" /></a>
  <a href="https://github.com/HKUSTDial/CoDive/tree/main/tests"><img src="https://img.shields.io/badge/测试-106%20%2F%20106%20全绿通过-30D158?style=flat-square" alt="106/106 Tests Passed" /></a>
  <img src="https://img.shields.io/badge/前台鼠标抢占-0%20px%20(默认后台沙盒)-5E5CE6?style=flat-square" alt="0px Mouse Conflict" />
  <img src="https://img.shields.io/badge/四层%20RSI%20自进化-7步%20%E2%86%92%201次技能直调-BF5AF2?style=flat-square" alt="4-Layer RSI" />
  <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/badge/开源协议-MIT-F5F5F7?style=flat-square" alt="MIT License" /></a>
</p>

<br/>

<img src="assets/codive-preview.gif" width="100%" alt="CoDive 产品发布预览" />

<p>
  <sub>🔊 <a href="assets/codive-promo.mp4"><strong>点击观看 1080p 产品发布级演示视频（含真实双人全双工语音打断与实机操作）→</strong></a></sub>
</p>

</div>

---

## ⚡ 为什么选择 CoDive？

目前绝大多数 GUI 智能体依然停留在**“单向批处理”模式**：*下达指令 → 干等 15 秒 → 物理鼠标和窗口焦点被强行抢走 → 明天遇到同样的任务还要一模一样慢吞吞重点 8 步*。

**CoDive** 围绕 **全双工人机协同（Full-Duplex Collaboration）** 与 **四层递归自我进化（4-Layer RSI）** 重构了桌面智能体体验，并用 Apple 极简毛玻璃单对话框呈现：

| 核心维度 | 传统 GUI Agent | ✦ **CoDive** |
| :--- | :--- | :--- |
| **鼠标与焦点冲突** | 强抢物理鼠标与前台焦点，运行期间电脑没法用 | **`0 px` 零干扰默认后台沙盒** — 独立 `1280×800` 工作台 + 专属虚拟光标，按 **`F10`** 随时呼出画中画小窗 |
| **人工介入体验** | 人一动鼠标就乱点，或每步弹窗逼你点“确认下一步” | **`2.0 秒` 自动礼让租约 + `15 ms` 幻影归位** — 人动鼠标即刻交还控制权，停手 2 秒自动衔接新画面继续 |
| **全双工语音与打断** | 回合制等待；中途改口仍按旧计划把错事做完 | **`< 5 ms` 音频瞬清 + `< 25 ms` 动作中途截断** — `0.48 s` 流式分句识别 + `中止 / 追加 / 改向` 智能仲裁队列 |
| **跨模型精定位与小图标** | 写死单一坐标系，小图标点歪，每步放大重跑又慢又贵 | **`MoG` 混合零延迟定位 + 通用坐标层** — `~2 ms` 零 Token 控件吸附（自动防误点标签）+ 仅在密集歧义处触发 1:1 方形 `UI-Zoomer` |
| **局部聚焦与隐私保护** | 每次上传全屏截图，既易泄露旁边微信隐私又看糊小字 | **屏幕框选聚焦（`F8` / `⌖ 框选`）** — 一拖即锁视野与操作边界，框外像素物理裁切零上传，框内小字清晰度翻倍 |
| **后悔机制与安全护栏** | 点错无法后悔；模型漏标风险词就会误点支付/删除 | **时光回退（`↶` / 语音“撤回刚才那步”）+ 独立语义护栏** — 秒级恢复前一步表单/网页/窗口状态，本地零延迟拦截不可逆高危操作 |
| **跨软件长文本流转** | 靠多轮滚屏截图硬做肉眼 OCR，又慢又易认错字 | **划词与剪贴板无损直通（`grab_context`）** — 划选任意长文或复制表格直接开口，`< 1 ms` 零错字直达后台生成 PPT/文档 |
| **系统级动作空间** | 连“最小化微信”都要看图去猜 12px 标题栏小按钮 | **键鼠 + 原生系统命令融合** — `~2 ms` 免鼠标 `window_control`、剪贴板秒级中文 `paste_text`、长按三连、多点路径绘制 |
| **越用越聪明（RSI）** | 无状态记忆，同样弹窗和偏移每天重复踩坑 | **四层 RSI 自进化引擎** — 在线拟合坐标偏差、2D `dHash` 追踪界面偏移、把多步视觉轨迹编译为 **1 次 `run_skill` 复合技能** |
| **视频编码级画面与动作预测** | 每步重传整张全屏大图，每点一下都要干等一轮大模型往返 | **I/P 帧脏块增量流（`0x14`）+ 残差门控预测投机执行** — 同屏带宽直降 **~80%+**、大模型静态背景降熵 + 变化区高清特写，多步连发遇异常弹窗 **`< 4 ms` 残差刹车** |
| **断网弱机离线部署** | 依赖云端 API 或 `16 GB` 独显；小 VLM 在纯 CPU 上卡 `10s+` 且频繁吐崩 JSON | **`EdgeJev-CUA`（`--provider edge_jev`）** — `16.7 KB` INT8 ONNX System-1 决策头 + `MoG` 控件树：**纯 CPU `~3–10 ms` 极速决策**、`0` Token 生成、`0%` 格式报错、100% 物理断网可用 |
| **跨端协同能力** | 仅限单台电脑桌面 | **`0.28 ms` `SDP/1.0` 二进制双端协同** — 桌面 PC ↔ 无线安卓手机同屏操控 + 双端共享剪贴板保险箱 |

---

## 🎯 五种人机协同模式，浓缩于一条极简胶囊栏

平时桌面上只有一条 **无边框 430px Apple Spotlight 极简输入胶囊**（悬停或点 `⋯` 丝滑伸缩），自然融合五种交互范式：

1. **👻 帮我做 · Act for Me（默认零冲突后台模式）**  
   你在前台照常写代码、回微信、改表格；CoDive 在独立后台空间里替你搜资料、刷视频时间轴、填单或写幻灯片。需要检查时按 **`F10`**（或完成时自动轻柔滑出不抢焦点的 Safari 风小窗），一键 **`前台 ↗`** 即可无缝切回系统浏览器。
2. **🎓 教我做 · Teach Me（零接管实时屏幕教练）**  
   面对陌生软件不会用？CoDive 绝不抢你鼠标，而是在透明 HUD 上用呼吸高亮框 `highlight_box` 和指引箭头 `point_at` 一步一引导，**实时观察你是否点对**，点偏温柔纠偏，点对自动推进下一步。
3. **🤝 和我一起做 · Work With Me（零确认丝滑副驾）**  
   彻底告别反人类的“每步点确认”。无论在 `F10` 后台视窗里直接点选，还是切换到前台桌面直控（`--foreground`），只要你握住鼠标一动，CoDive 立即礼让 **`2.0 秒`** 并感知你点选的目标，停手即自动接力完成后续流程。
4. **👣 看我做 · Imitate Me（轨迹示范与主动接力）**  
   不知道怎么用语言描述复杂流程？点 **`示范`** 自己点两三步（自动生成 `[1]→[2]→[3]` 轨迹图）再点 **`● AI接力`**，或由 `ProactivePatternDetector` 自动识别你的重复操作循环并主动询问接手剩余批次。
5. **🎙️ 随时听我指挥 & 手机电脑双端协同（`SDP/1.0`）**  
   边做边说：一句 *“等等，把折线图改成柱状图”* 即可在毫秒级撤销在途动作；开启 `--mesh` 后还可直接读取或操控无线连接的安卓手机。

---

## 🧠 四层递归自我进化引擎（4-Layer RSI）

不同于往 Prompt 里无脑堆历史记录的传统 RAG（越堆越慢、网页一改版还会产生“记忆腐化”），CoDive 的 **`RSIEngine`**（`nano_skydive/rsi.py`）把昂贵缓慢的 **System-2 视觉试错** 递归编译为低延迟高确定的 **System-1 肌肉记忆**：

- **L1 · 空间残差与 2D `dHash` 视觉热区自校准（越点越准）**：自动从 `(Red-✕ 点歪无反应 → 重试命中)` 与 `(AI 礼让 → 人类接力点击)` 中学习模型在特定软件上的偏移 $(\Delta x, \Delta y)$，并用 **64-bit 二维梯度哈希（2D `dHash`）** 在 `< 2 ms` 内追踪局部平移的按钮，大幅抹平 DeepSeek Flash 等高性价比轻量模型的 Grounding 差距。
- **L2 · 轨迹 → 参数化技能自编译器（越用越快）**：任务完成后自动剔除无效试错点击，将低效标题栏点击升级为 `window_control`、长串打字升级为原子 `paste_text`，提取 `{query}` 等动态参数槽位并注册为 **`run_skill`** 复合工具。若日后软件改版导致某步后置断言失败，**即刻无缝回退 VLM 视觉接管并热更新技能（Self-Healing）**。
- **L3 · 打断驱动的策略基因库与淘汰门控（不犯重复错误）**：将你的语音纠偏（如 *“先按 Esc 关登录弹窗”*）提炼为应用级条件规则，按当前窗口域名 Top-3 精准注入，并基于胜率自动退役失效规则。
- **L4 · 后台零干扰沙盒自博弈演练（`codive --evolve`）**：利用不碰物理鼠标的后台沙盒自主演练与客观 DOM 校验，只晋升实测更快更稳的技能。

### 实测 3-Epoch 自进化曲线

通过内置无头沙盒自博弈（`codive --evolve 3`）与在线 **`deepseek-flash`** 端到端实测（`python scripts/benchmark_rsi_curve.py --live-vlm`）双重验证：

| 进化轮次 | 场景与环境扰动 | 模型/工具调用步数 | 点偏/阻挡失误 | 客观 DOM 校验 | CoDive 自动习得产物 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Epoch 1** *(冷启动)* | 登录弹窗遮挡 + 初始未校准偏移 | `7` 步 *(在线 VLM `4` 步)* | `2` 次 → 自动纠偏 | **100% 通过 ✓** | 提炼 `Esc` 关弹窗策略基因 + `4` 个 2D `dHash` 热区 + 编译 `{query}` 参数化技能 |
| **Epoch 2** *(全新主题词)* | 更换全新检索/工单参数 | **`1` 次 `run_skill` 直调** | **`0` 次** | **100% 通过 ✓** | 自动替换 `{query}` 参数槽位，一步执行完整多步闭环 |
| **Epoch 3** *(界面整体偏移 `+32px`)* | 界面布局右移 `+32px` + 新主题参数 | **`1` 次 `run_skill` 直调** | **`0` 次** | **100% 通过 ✓** | 64-bit **2D `dHash`** 在 `< 2 ms` 内自动重定位偏移按钮，零失误通关 |

---

## 🚀 60 秒快速上手

### 1. 安装

```bash
git clone https://github.com/HKUSTDial/CoDive.git
cd CoDive
python -m venv .venv

# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. 免 API Key 零风险体验

```bash
# 1) Apple 极简 HUD 视觉导览（灵动岛提示、教学高亮框、指引箭头、点击波纹）：
codive --demo-once

# 2) 在零干扰后台沙盒中运行 3 轮 RSI 自进化演练（完全不动你的物理鼠标）：
codive --evolve 3
```

### 3. 接入多模态大模型直接开用

复制 `.env.example` 为 `.env` 填入 API Key（完全兼容 DeepSeek、Qwen-Omni、GPT-6.1-Terra、Claude、Gemini Live、Kimi 及本地 Ollama/vLLM）：

```bash
# Windows 无黑框桌面启动（双击 `start.bat`，或双击 `start-voice.bat` 自动开启麦克风语音）：
.\start.bat

# 命令行启动（以高性价比 DeepSeek Flash 为例，自动匹配像素坐标系与 crop_zoom 精定位）：
codive --provider openai_compat \
  --base-url https://api.deepseek.com/v1 \
  --model deepseek-flash \
  --grounder crop_zoom \
  --mic

# 需要直接操控前台 Windows 桌面应用？点胶囊栏 `⋯ -> 后台/前台`，或加 `--foreground`：
codive --provider openai_compat --foreground

# 如需开启 PC <-> 安卓手机无线协同（默认关闭，保持桌面端纯粹轻量）：
codive --mesh

# 100% 物理断网弱算力边缘模式（免 API Key、纯 CPU ~3-10ms INT8 System-1 极速决策，支持可选本地小模型兜底）：
codive --provider edge_jev
```

> **小米 / 红米 HyperOS 无线触控提示**：开启手机「开发者选项 → 无线调试」配对连接后，请同时打开下方的 **「USB 调试（安全设置）」** 以允许电脑端注入触控事件（可直接在电脑协同面板点击 **`开发者选项 ↗`** 一键跳转）。

---

## 📊 核心性能指标与测试集

| 子系统指标 | 实测数据 | 核心技术机制 |
| :--- | :--- | :--- |
| **默认后台模式前台鼠标干扰** | **`0 px` / `0` 次抢焦点** | 独立 `1280×800` 无头 Chromium CDP 沙盒 + 专属虚拟光标 |
| **全双工语音打断与紧急急停** | **`< 5 ms` 清音 / `< 25 ms` 停手** | 环形播放缓冲瞬清 + 异步可中断截帧 + 插值切片级 Epoch 校验（双击 `Esc`） |
| **4K 高分精定位事件循环占用** | **`14.1 ms`** *(原 `78.3 ms`)* | 线程池异步截帧 `asyncio.to_thread` + `httpx.AsyncClient` 连接池复用 |
| **原生窗口控制 (`window_control`)** | **`~2 ms`** (`0 px` 鼠标移动) | Win32 `EnumWindows` 进程别名直控（秒级最小化/聚焦/分屏微信、浏览器等） |
| **`SDP/1.0` 手机↔电脑局域网延迟** | **`0.22 – 0.35 ms`** | 纯二进制 WebSocket 帧（`0x11` 画面流 / `0x13` 触控流），零 Base64 膨胀 |
| **I/P 帧脏块增量编码 (`0x14`) 与中央凹压缩** | **节省 `75% – 90%` 画面带宽** | `8×5` 宏块差分合并脏矩形补丁 + 大模型静态区降熵与 `[Δ P-FRAME]` 局部变化高清特写 |
| **预测投机连发与 P 帧残差刹车** | **`< 4 ms` 异常残差急停** | 单轮连发 `获焦→输入→提交` 预测链；遇突发遮挡弹窗或前置空点立即截断后续预测动作 |
| **`EdgeJev-CUA` 离线纯 CPU 决策延迟** | **`3.2 – 9.9 ms` (`0` Token)** | RLCD 校准 INT8 ONNX System-1 决策头（`choice`/`noul`/`score`）+ `< 2 ms` 控件树提取 + L0 RSI 技能蒸馏 |
| **自动化单元、UI、RSI 与安全测试** | **`106 / 106 全部通过`** | 覆盖 EdgeJev 离线引擎、WinRT 37ms 离线 OCR、微信端到端协同、I/P 帧编解码、残差刹车、MoG 定位、框选裁剪、时光回退、四层 RSI、双端协同与密钥扫描 |

---

## 🤝 维护团队与开源致谢

本项目由 **香港科技大学（广州）数据智能与分析实验室（DIAL Lab @ HKUST(GZ)，[HKUSTDial](https://github.com/HKUSTDial)）** 开源维护，核心作者 [@IatomicreactorI](https://github.com/IatomicreactorI)，并特别感谢 [@souvenir20](https://github.com/souvenir20)（Grounder HTTP 连接池复用与异步可中断截帧优化）与 [@ziyangliu-666](https://github.com/ziyangliu-666)（[流式模仿 Streaming Imitation 提案](docs/proposals/streaming-imitation.md)）的精彩贡献！欢迎提交 Issue、PR 或分享你蒸馏出的 RSI 技能包。

## 📄 开源协议

本项目基于 [MIT License](pyproject.toml) 开源发布。
