# bbsync 架构

## 源码目录

- `src/frontend/` 包含看板 HTML、CSS 和 JavaScript，安装时作为 `bbsync.frontend` 资源随包发布。
- `src/backend/` 对应 Python 包 `bbsync`，包含 CLI、后台同步、SQLite 存储和看板 HTTP 服务。
- `src/dependencies/` 中的 `runtime.txt` 和 `dev.txt` 分别声明运行依赖和开发额外依赖。构建时由 `pyproject.toml` 读取。

## 从命令到扫描

`bbsync` 由 Python 模块 `bbsync.cli` 提供。联网操作通过系统凭据存储和本地会话缓存建立 Blackboard 客户端。扫描器按课程抓取作业、成绩状态和公告；与 SQLite 中的记录比较后保存变化和待发通知。任务列表、搜索和看板从本地数据读取。桌面通知目前由 macOS 实现。

## 从课程到文件

`sync` 先扫描动态，再遍历在读课程，为存在匹配 TOML 配置的课程调用下载器。`scan.include` 和 `scan.exclude` 控制动态扫描范围。下载器遍历 Blackboard 内容树，将附件标识、源修改时间和本地路径写入 SQLite，用于后续增量下载与检索。课程配置决定根目录和文件分类。单门课程配置或下载失败时，同步会报告错误并继续处理其他课程。

## 定时执行与看板

用户级系统服务启动 `python -m bbsync.cli daemon`。daemon 立即同步，再按配置的分钟数等待，每轮重新读取配置。数据目录内的 daemon 锁限制常驻实例数量，工作锁协调手动同步、扫描、下载和后台同步。看板仅监听本机回环地址，通过子进程触发同一条扫描命令，浏览器可查询其进度。
