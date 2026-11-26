# bbsync

bbsync 在本机同步香港中文大学（深圳）的 Blackboard 作业、公告、成绩与课件。可以手动同步，也可以让后台服务定时运行。

## 安装

需要 Git、Python 3.11 或更新版本，以及可用的系统凭据存储。先克隆仓库：

```sh
git clone https://github.com/5ext9fca/cuhksz_bbsync.git
cd cuhksz_bbsync
```

在 macOS 或 Linux 上运行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
```

在 Windows PowerShell 中运行：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install .
```

## 首次同步

```sh
bbsync setup
bbsync whoami
bbsync sync
bbsync tasks
```

`setup` 将凭据保存到当前用户的系统钥匙串。首次同步会扫描在读课程；为需要自动下载课件的课程添加配置后，再运行同步即可归档课件。运行 `bbsync dashboard` 打开本地看板，或用 `bbsync daemon install` 启用定时同步和常驻看板（默认地址 `http://127.0.0.1:8765/`）。

[配置、命令和故障排查](docs/usage.md) · [架构说明](docs/architecture.md)
