# FlowHarvester — 2D AI 桌宠角色资产与灵魂工作台

> **v0.1.0-beta（公开测试版）** · **MochiDesk** 配套角色资产与动态表情包生产工作台。

面向 **MochiDesk** 生态打造的本地可视化 2D 角色生产工作台（FastAPI + 零构建原生 HTML/CSS/JS + OpenCV/FFmpeg）。支持从任意纯色幕布视频（Google Flow / 即梦 / 可灵 / 海螺 / Wan / ComfyUI 或本地视频）一键完成**数学色度抠像、透明 VP9 `.webm` 转码、256×256 碰撞掩码生成、可视化摆位与热区标注、角色灵魂与台词编辑、`.mochipack` 打包分享与导入返修，以及微信 GIF / Telegram 贴纸 / 高清透明 WebP 动态表情包导出**。

- 桌宠运行端仓库：**`MochiDesk`**（https://github.com/drc-craft/MochiDesk）
- **新手从 0 到 1 完整操作手册**：[USAGE.md](USAGE.md)（环境安装、5 步做出 `.mochipack`、动态表情包导出与常见避坑）

![FlowHarvester 抠像精修舞台](docs/preview.png)

## 快速启动

Windows 环境请安装 Python 3.10+（推荐 3.12）与 FFmpeg（确保 `ffmpeg.exe` 在 `PATH` 中，或在界面「设置」里指定路径）。首次启动需联网安装依赖，`start.bat` 默认优先使用国内清华镜像源加速（失败自动回退官方源），可执行 `start.bat --check` 自检。

- **推荐**：直接双击根目录 `start.bat`（自动创建 `.venv`、安装依赖并打开 `http://127.0.0.1:8765`）。
- **命令行**：
  ```powershell
  python -m venv .venv
  .venv\Scripts\pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
  .venv\Scripts\python app.py
  ```

## 五视图核心工作流

1. **`🎭 角色`（基因、L1 模板与全局配置）**：管理角色库（支持 `.mochipack` 导出与安全导入返修）、四块式角色基因（画风 / 可动部位 / 道具 / 首选幕布色）、L1 最小开机包/完整生活包一键补槽，以及角色灵魂（人设、性格预设、关键词设定集 `codex`、示范对话与台词）编辑。
2. **`🎨 抽卡`（提示词、底图预检与自动归档）**：支持手写覆盖锁、可选大模型 API 辅助扩写（带候选 Diff 确认，无 Key 自动降级为剪贴板指令）、底图 16:9 安全框预检与纯色留白重铺、PNG 一键复制进剪贴板，以及本地拖放上传或浏览器下载目录实时监听归档。
3. **`🎬 舞台`（一屏零滚动抠像与精修）**：未转码原片支持秒级单帧透明预演（实时拖拽摆位、滚轮绕脚底缩放、吸管取色、内部保护、动态防遮挡幕布追踪）、双头时间轴裁切与自动寻缝循环、以及镜像联动触摸热区拉框标注；确认满意后通过串行转码队列低内存生成透明 VP9 `.webm` 与 `_hitmask.png`。
4. **`📐 对齐`（比例墙与只读体检）**：按五类姿态分组对照头围与脚底基线、批量微调重编与只读素材体检，一键批量发布至目标 MochiDesk 皮肤目录。
5. **`⚙ 设置`（目录、凭据与维护）**：配置下载监听目录、工作区、MochiDesk 目录（支持自动发现 `%APPDATA%\com.mochidesk.app` 或通过 `MOCHIDESK_DIR` 覆盖）、FFmpeg 路径与独立保存的 AI 凭据（绝不进入配置响应、日志或发行包）。

## 透明动态表情包

在角色库或抠像精修舞台点击「导出表情包」。点动作名预览实际成片，下载当前预览，或勾选 2～24 个动作打包 ZIP。默认按全段可见区域统一裁剪居中，每侧约留 4% 安全边距。关闭紧致裁剪可保留原画布摆位。

- 微信 GIF 支持 240 / 300 像素方图、透明底或白底。目标 1 MiB，超限逐档降低帧率与色数。
- Telegram 透明 VP9 WebM 输出 512 方图、无音轨、最多 20 fps，取前 3 秒。目标 256 KiB，超限自动降低码率。
- 高清透明 WebP 支持 360 / 512 像素方图，循环播放。GIF 和 WebP 支持最长 15 秒。

预览与批量报告显示实际尺寸、时长、体积和超限情况。压缩后仍超限时保留最小结果供下载。仅使用已安装的透明 VP9 WebM，工作区缺片时回读已发布动作。未保存的摆位、待安装批次不会进入导出。需要支持 libvpx、palettegen / paletteuse、libwebp_anim 的 FFmpeg。单源最多 64 MiB，单张最多 16 MiB，ZIP 最多 32 MiB。

## 数据与安全边界

- 全局配置：`data/workbench_config.json`；角色任务队列：`data/tasks_<skin_id>.json`；素材与转码产物：`workspace/<skin_id>/<pose_id>/`。
- 读取与启动默认零副作用；发布采用同卷原子替换、占用重试与失败回滚机制，未安装批次保存在 `processed/.job_*` 并由 `.pending.json` 跟踪。
- 显式旧数据迁移（先自动备份至 `data/backups/`）：
  ```powershell
  .venv\Scripts\python.exe app.py --migrate-skin <skin_id>
  ```

## 开发验证

```powershell
.venv\Scripts\python.exe -B -m unittest discover
node tests/workbench.cjs
```

## 开源协议与授权边界

- 本项目源代码采用 [MIT License](LICENSE)。
- 本工具仅分发源码、示例配置与测试文件，排除 `.venv/`、`workspace/`、`data/`、缓存与本地原图；FFmpeg 由用户本机自行安装并经命令行调用，不包含在源码仓库中。
- 使用本工具处理的角色立绘、视频及第三方素材，请由创作者自行核实授权并遵守对应平台条款。
