# bbsync

bbsync 在本机同步香港中文大学（深圳）的 Blackboard 作业、公告、成绩与课件。可以手动同步，也可以让后台服务定时运行。

## 安装

需要 Git、Python 3.11 或更新版本，以及可用的系统凭据存储。先克隆仓库：

```sh
git clone https://github.com/5ext9fca/cuhksz_bbsync.git
cd cuhksz_bbsync
```

日常使用推荐用 [uv](https://docs.astral.sh/uv/getting-started/installation/) 安装到当前用户的工具目录。安装 uv 后，在仓库根目录运行：

```sh
uv tool install .
uv tool update-shell
```

新开终端，在任意目录运行 `bbsync --help` 验证。更新源码后，在仓库根目录运行 `uv tool install --reinstall .`。如果后台服务已使用这个工具环境，再运行 `bbsync daemon restart` 载入新版同步程序和看板。若原先用项目虚拟环境安装过后台服务，在原来的 `BBSYNC_HOME` 下用新命令运行 `bbsync daemon install` 重新注册。

开发时也可以使用仓库内的虚拟环境。在 macOS 或 Linux 上运行：

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
```

在 Windows PowerShell 中运行：

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

## 首次同步

```sh
bbsync setup
```

`setup` 将凭据保存到当前用户的系统钥匙串。交互式设置会验证账号，按回车即可同步并打开看板。首次同步会扫描在读课程；为需要自动下载课件的课程添加配置后，再运行同步即可归档课件。运行 `bbsync dashboard` 打开本地看板，或用 `bbsync daemon install` 启用定时同步和常驻看板（默认地址 `http://127.0.0.1:8765/`）。

[配置、命令和故障排查](docs/usage.md) · [架构说明](docs/architecture.md)
