# bbsync 使用指南

## 首次设置

在终端运行 `bbsync setup`，输入账号密码后会验证身份。按回车同步并打开看板，输入 `n` 可稍后运行 `bbsync sync`。使用环境变量或 `--stdin` 提供凭据时，只保存凭据并重置登录状态，脚本可继续调用 `whoami` 和 `sync`。

## 定时同步

`bbsync daemon` 在前台立即执行同步，每轮结束后默认等待 120 分钟，按 Ctrl+C 停止。同步期间和两轮之间都可以打开常驻看板，默认地址为 `http://127.0.0.1:8765/`。若端口被占用，以启动输出或 `bbsync.log` 中的地址为准。停止 daemon 时看板也会关闭。在 `~/.bbsync/config.toml` 调整同步间隔和看板端口（端口变更在重启后生效）：

```toml
[daemon]
interval_minutes = 120

[dashboard]
port = 8765
```

后台运行使用以下命令。安装会立即启动服务，随后由 macOS LaunchAgent、Linux systemd 用户服务或 Windows 登录任务在当前用户登录时拉起进程。请保留安装时使用的 Python 环境。

```sh
bbsync daemon install
bbsync daemon status
bbsync daemon restart
bbsync daemon uninstall
```

日志位于 `~/.bbsync/bbsync.log`。设置 `BBSYNC_HOME` 可以切换配置、日志与数据库目录，服务管理命令应使用安装时的同一目录。手动扫描或下载若遇到其他同步正在运行，等待该轮结束后再执行。

看板的「下载队列」会显示当前配置目录下 daemon、`bbsync sync` 和 `bbsync files pull` 发现的待处理附件。下载时显示已写入大小，能确定总大小时同时显示百分比。最近结束的 20 项会保留，方便查看失败或中断的文件。

## 按课程保存课件

在全局配置 `config.toml` 的 `[download]` 下设置 `dest = "~/Course"`，然后在课程目录中创建 `~/Course/ECE3200/rules.toml`。程序只查找下载目录的直接子目录，通过 `course_id` 匹配 Blackboard 标识，忽略大小写。完整标识优先，也支持英文冒号前的课程代码。

```toml
course_id = "ECE320026103682"

[[rules]]
filename_contains = "Lecture"
directory = "Lectures"
```

运行 `bbsync files pull ECE3200`，文件名包含 `Lecture` 的附件会直接保存到 `~/Course/ECE3200/Lectures/`。可重复添加 `[[rules]]`，按顺序取第一条命中的规则，匹配忽略大小写。未命中的附件保留 Blackboard 文件夹结构。考试资料也遵循同一规则；如需集中归档，请在该课程的 TOML 中配置目标目录。

例如 CSC3001 可写成 `filename_contains = ["assignment", "a2.pdf"]`，任一字面子串命中即归入该规则的目录。合并时保留规则优先级：ECE2810 中 Oscilloscope 在 Lab 编号规则之前，fx888d 在其后，两组 Instructions 应分别保留。

按编号归档时可用 Python 正则表达式。每条规则在 `filename_contains` 和 `filename_regex` 中任选一项。正则搜索文件名，`^` 表示开头。用 TOML 单引号保留反斜杠，目录里的 `{num}` 引用同一条正则的命名捕获组。

```toml
[[rules]]
filename_regex = '^[0-9]+-'
directory = "Lectures"

[[rules]]
filename_regex = '(?<![a-z0-9])Lab\s*(?P<num>[0-9]+)(?![a-z0-9])'
directory = "Labs/Lab{num}"
```

`rules` 可省略。手动下载未配置的课程时，以 Blackboard 标识命名课程子目录。`files pull --dest` 临时更换下载父目录，同时使用全局下载目录中找到的分类规则。

升级时，将旧 `courses/<标识>.toml` 移到原 `root` 指向的课程目录，更名为 `rules.toml`，并将 `root` 替换为 `course_id = "<标识>"`。将全局 `download.dest` 设为这些课程目录的父目录。

首次同步附件或已登记的本地文件丢失时，会在当前课程目录内按完整文件名查找，优先采用预定下载位置的同名文件。文件名匹配后，同步会直接使用本地文件并立即应用课程布局。文件已就位时跳过；位于其他目录时，将本地内容复制到目标位置，把原件移入课程根目录的 `archive/`，并将附件登记到新路径。探测会跳过课程根目录的 `archive/`、符号链接和已关联其他附件的文件。以后远端版本变化时，会更新目标位置的文件。

调整分类后，下次下载或同步会先把课件保存到新位置，再将已登记的旧文件移入课程根目录下的 `archive/`，保留旧相对路径。例如，`内容/Lecture/a.pdf` 改归 `Lectures/a.pdf` 后，可在 `archive/内容/Lecture/a.pdf` 找到原件。归档位置重名时使用 `a (2).pdf` 等空闲文件名。搜索结果指向新位置。

未更新的课件直接从本机复制。若 BB 同时更新附件，新位置保存新版，归档保留本机旧版。归档中断后，下次同步会继续处理。更换课程根目录或使用临时 `--dest` 时，原位置的文件保留。升级前的下载记录没有课程根目录信息；首次同步会登记根目录。若在首次同步前已改规则，只有能从 BB 原目录确认来源的旧文件才会自动归档。

## 本地看板

运行 `bbsync dashboard` 会打开当前数据目录已有的看板并返回终端。没有可用看板时会启动前台服务，按 Ctrl-C 关闭。浏览器未自动打开时可访问终端显示的本机地址，默认端口为 8765。看板支持手动扫描、标记完成、查看待批改任务和切换日夜主题。

<table>
  <tr>
    <th width="50%">日间 · Light</th>
    <th width="50%">夜间 · Dark</th>
  </tr>
  <tr>
    <td><a href="assets/dashboard-light.png"><img src="assets/dashboard-light.png" alt="日间主题：下一项截止、待完成清单与待批改分组" width="100%"></a></td>
    <td><a href="assets/dashboard-dark.png"><img src="assets/dashboard-dark.png" alt="夜间主题：同一任务清单的深色界面" width="100%"></a></td>
  </tr>
</table>

## 命令速查

| 命令 | 作用 |
| :--- | :--- |
| `bbsync setup` / `bbsync whoami` | 配置账号 / 验证学校登录 |
| `bbsync scan` | 扫描课程更新 |
| `bbsync tasks` / `bbsync pending` | 查看任务 / 查看待批改作业 |
| `bbsync done KEY` / `bbsync undone KEY` | 按 `tasks` 显示的稳定任务键标记完成 / 撤销 |
| `bbsync courses` | 查看在读课程及编号 |
| `bbsync files pull MAT3007` | 下载课程代码匹配的资料，也可使用课程编号 |
| `bbsync find slides` | 按关键词检索本地下载记录 |
| `bbsync dashboard` | 启动网页看板；可用 `--port 8766` 更换端口 |
| `bbsync config` / `bbsync doctor` | 查看配置 / 本地自检 |

## 排查同步问题

运行 `bbsync doctor` 检查凭据、会话和数据库。若账号密码已变更，重新运行 `bbsync setup` 和 `bbsync whoami`。手动执行 `bbsync sync` 可直接看到失败的课程与附件；后台运行时查看数据目录中的 `bbsync.log`。发现工作锁占用时，等待当前任务结束后重试。

默认数据目录是 `~/.bbsync`，默认课件目录是 `~/Downloads/bbsync`。运行 `bbsync config` 可生成默认配置。使用 `bbsync daemon uninstall` 注销服务；`bbsync uninstall` 用于清除账号凭据和会话。

运行 `bbsync repair-filenames` 可预览旧版下载文件名的清理结果。`bbsync repair-filenames --apply` 会备份数据库、保存路径与校验值清单并修复映射。内容一致的已有文件可以复用；内容不同或属于其他附件的同名文件使用 ` (2)` 等序号。迁移中断后可重复执行。

## 配置快照

运行 `bbsync config export backup.zip` 备份全局配置和下载目录下各门课的 `rules.toml`。
在目标机器运行 `bbsync config import backup.zip` 合并恢复。本机独有课程会保留，已有文件内容相同时跳过。
覆盖前会要求确认，脚本可在命令末尾加 `--yes`。导入按生效的 `download.dest` 恢复课程子目录，快照内的全局配置优先。支持导入旧版快照，旧 `root` 的末级目录名用作课程目录名。跨机器导入前请核对全局配置里的绝对路径。
看板端口变更需重启生效。账号、会话、数据库和下载内容均独立于快照。

## 离线预览与整理课件

修改本机规则或导入快照后，可先运行 `bbsync files preview MAT3007`，查看每份课件的现有位置、命中规则、目标位置与归档路径，再运行 `bbsync files apply MAT3007` 应用。两个命令均无需登录或连接 Blackboard。省略课程参数可处理所有有本地附件和课程 TOML 的课程。删除课程 TOML 后，也可显式指定课程，将附件放回全局下载目录下对应的 BB 目录。

同一课程根目录内修改规则会归档旧文件，更换根目录会保留原件。命令会列出缺失文件和无法确定原始位置的旧记录，有未处理项时返回非零退出码。升级后运行一次在线下载或同步，即使文件已经是最新版，也会补齐原始附件信息。

## 同步结果与更新时间

看板显示最近一次在线扫描、手动同步或定时同步的起止时间和结果。展开摘要可查看各课程作业与成绩、公告、课件目录的数据更新时间和本轮同步结果。某项读取失败时，会保留最近一次成功写入的数据和时间；从未成功的项目显示「暂无记录」。离线整理不会改变这些时间。

### 命令迁移与退出码

旧命令 `bbsync download REF --dest DIR` 迁移为 `bbsync files pull REF --dest DIR`。
原 `bbsync config preview [COURSE]` 和 `bbsync config apply [COURSE]` 改为
`bbsync files preview [COURSE]` 和 `bbsync files apply [COURSE]`。

`scan`、`sync` 与三个 `files` 命令返回 0 表示成功（包括空结果），3 表示部分完成，
1 表示失败或工作锁占用。参数用法错误返回 2。

升级到新版本前，请用旧版本完成待处理的附件归档和文件名修复。新版在同一配置目录创建
`state-v2.db`，首次扫描静默建立基线。旧 `state.db` 和下载目录保留。手动完成标记、
隐藏标记、通知历史和附件登记需要在新库重新建立。
