# 知鹭视频引擎

知鹭工作台管理视频服务的启动、会话、素材目录和退出。无需安装视频桌面应用、系统 Node.js 或 FFmpeg。工作台的管理员首次打开视频创作、任务中心或工作成果时加载引擎。主页只读取已运行的服务。

## 数据与升级

视频库保存在知鹭用户数据目录的 `video` 子目录。Windows 首次导入来源为 `%APPDATA%\clipforge\data`。迁移前请结束旧版编辑器中的写入操作，确保磁盘有空间容纳素材和数据库副本。

- 首次导入会复制项目、上传文件、成片和本机偏好设置，在临时副本中处理 SQLite WAL 和路径转换，检查通过后再将目录改名。
- 已有知鹭视频库时直接复用。不会反复导入，也不会把新改动写回旧库。请不要将两个库当作实时同步副本。
- 偏好设置可能包含供应商凭据。不要把运行中的数据目录、日志或配置打入安装包、提交到仓库或发送到聊天。
- 工作台与视频引擎分别持有自己的运行环境。视频服务仅监听回环地址，并验证来源和本次启动的会话。工作台退出或父进程管道断开时引擎停止。
- 渲染、转码和本机预览使用随包工具。第三方模型、素材检索和云端配音仍需用户配置相应服务。

## 本地开发

在工作台仓库根目录运行以下命令。构建机使用 Node 22 和 pnpm 10.33.0。这里的 pnpm 版本与云端管理系统无关。

```powershell
Push-Location video-engine
npx.cmd --yes pnpm@10.33.0 install --frozen-lockfile
npm run build
npm test -- --maxWorkers=4
node bundle.cjs ../packaging/build/video-engine
Pop-Location
```

打包脚本要求使用空缺的目标目录。重新构建前可先将旧的构建产物移到备份位置。开发态后端从 `packaging/build/video-engine` 加载引擎。使用工作台的回环地址打开页面，不要对外暴露视频服务。

## 验收

- 在 backend 目录执行 `python -m pytest tests/test_clipforge.py -q`，校验迁移、权限、单实例和退出清理。
- 在 frontend-enterprise 目录执行 `npm test -- --maxWorkers=3`，检查文案、任务和成片联动。
- Windows 完整版构建时会自动打包并执行 `zheron.exe --check-video-engine`。该检查使用空白临时目录，跳过个人数据迁移和业务任务。
- 在装有旧视频库的机器上，验证项目卡片、素材和成片，完成一次文案导入后从任务中心返回项目。确认退出时引擎停止，重新进入后项目仍在。

上游来源和许可证记录在 `UPSTREAM` 和 `LICENSE`。
