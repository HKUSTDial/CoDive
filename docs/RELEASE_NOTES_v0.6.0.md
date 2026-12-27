## ✨ CoDive v0.6.0 — Windows 零门槛单文件客户版（Foolproof Standalone Edition）

专为**不想折腾 Python / 命令行 / 环境变量**的普通电脑用户打造的免安装独立发行版。下载单个 `CoDive.exe` 双击即用！

---

### 📥 下载哪个文件？（How to Download & Run）

| 下载文件 | 适用人群 | 使用方式 |
| :--- | :--- | :--- |
| **[`CoDive.exe`](https://github.com/HKUSTDial/CoDive/releases/latest/download/CoDive.exe)** ⭐ **强烈推荐** | **绝大多数普通用户 / 客户演示** | **真正的单文件独立程序**——下载到桌面或任意文件夹，**直接双击打开**即可，无需安装、无需解压！ |
| [`CoDive-v0.6.0-Windows-Portable.zip`](https://github.com/HKUSTDial/CoDive/releases/latest/download/CoDive-v0.6.0-Windows-Portable.zip) | 追求毫秒级秒开的高频用户 | 解压后双击 `双击启动 CoDive.bat` 或 `app/CoDive.exe`（免去单文件首次启动解压缓存的 2~3 秒等待） |
| [`SHA256SUMS.txt`](https://github.com/HKUSTDial/CoDive/releases/latest/download/SHA256SUMS.txt) | 安全校验 | 包含上述两个发行包的 SHA-256 校验值 |

> 💡 **Windows 安全提示说明**：由于独立开源 EXE 暂未购买商业 EV 代码签名证书，首次双击时若弹出蓝色的 *“Windows 已保护你的电脑 (SmartScreen)”*，请点击 **【更多信息】 → 【仍要运行】** 即可正常打开。

---

### 🚀 只需 3 步，30 秒上手

1. **双击打开 `CoDive.exe`**。
2. **首次填写一次 DeepSeek 密钥**：屏幕中央弹出欢迎卡片，直接粘贴您的 DeepSeek API Key（`sk-` 开头，支持自动剔除多余空格/换行并联网校验余额与可用模型），点击 **【保存并开始使用】**。密钥安全保存在本机 `~/.codive/user_settings.json`，**以后打开永不再问**。
3. **一句话交给它做**：屏幕底部浮现极简半透明三按钮胶囊条（**语音** + **输入框** + **发送 / ■ 停止**）：
   - 🗣️ *“帮我上网查一下明天上海到北京的高铁”*（默认在独立**后台浏览器沙盒**静默执行，绝不抢您的鼠标！）
   - 🎓 *“教我怎么在 Excel 里求和”*（自动开启**零抢占教学指路模式**，只在屏幕上画呼吸高亮框一步步教您点哪里）
   - 📊 *“帮我新建一个记事本整理今天的会议纪要”*

---

### 🛠️ v0.6.0 核心升级亮点

- **零门槛单文件 EXE 封装**：内置品牌多分辨率图标（`codive.ico`）与 Windows PE 版本元数据，彻底剥离终端黑框（`--noconsole`）与开发依赖。
- **一次性 DeepSeek 密钥向导 + 智能降级容错**：自动清洗混乱粘贴文本、实时检测 `/v1/models` 并将 `401/402/429` 翻译为大白话中文提示；当账号仅开通纯文本 `deepseek-chat` 时自动无感降级至 Windows UIA / CDP 结构化控件树模式，永不报错崩溃。
- **极简三按钮悬浮胶囊 UI**：主界面仅保留 `语音`、`输入框` 与自动变形的 `发送 / ■ 停止` 主按钮；低频功能（`看画面`、`教学`、`↶ 撤回`、`🔑 密钥`）收纳进 `⋯` 抽屉；高危操作确认全面升级为原生置顶 GUI 弹窗。
- **底层性能与安全增强**：
  - 不可变前缀消息布局（Prefix KV-Cache 命中率 >85%，大幅节省 DeepSeek Token 费用与首字延迟）；
  - 事件驱动型 CDP `MutationObserver` DOM 静止检测 + `0x15` RFB `CopyRect` 滚动增量编码；
  - `BrowseSafe` 网页/剪贴板间接提示词注入（Indirect Prompt Injection）清洗护盾；
  - 全双工语音附和词（“嗯/好的”）抗误打断 + 半句停顿智能拼接。
