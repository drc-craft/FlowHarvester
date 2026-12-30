# FlowHarvester 维护约定

先读 docs/UPGRADE_ROADMAP.md，按已确认的阶段实施，每次提交同步更新核对清单。

- 保持 FastAPI、原生 JS/CSS、FFmpeg 与数学抠像管线。按职责适度拆分，保留旧接口和历史任务字段。
- 测试使用临时 data、workspace、下载目录和 MochiDesk 根目录。不要对真实目录运行监听、迁移、转码或发布测试。禁止越界修改相邻 MochiDesk。
- 默认读取无副作用。旧配置及扩展字段须无损往返。仅显式迁移，先备份。素材异常只提示，禁止自动删除、替换、改选。
- 保留 safe_files 的同卷原子替换、占用重试和回滚，outputs 的完整批次暂存，以及 WebM/PNG 短句柄快照。快速发布只复制已安装媒体对，不能等待编码或自动安装待重试批次。
- 保留中文输入法组合保护、自动保存队列与未保存草稿。避免后台刷新覆盖输入。凭据独立保存，禁止写入配置响应、日志、发行包或提交。
- 提交前运行 `.venv\Scripts\python.exe -B -m unittest discover`、`node tests/workbench.cjs` 和 `git diff --cached --check`。确认暂存范围与阶段一致。
