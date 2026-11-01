# 测试

## 命令

在仓库根目录运行：

```bash
python -m uv run --package ark-core pytest packages -q --no-header -p no:cacheprovider
```

- 必须带 `--package ark-core`，否则找不到依赖。
- 全量约 11 分钟：每个用例都启动真实的 `ark serve` 子进程，并通过 MCP 客户端调用。放到后台运行，不要等。
- 单个文件约 1 到 2 分钟，改动一处时只跑相关文件。
- Bash 工具每次调用都会重置工作目录，用绝对路径，或在同一条命令里先 `cd`。

## 约定

- 测试只通过 MCP 工具和 vault 文件、`git log` 观察结果，不导入 `ark_core` 内部。
- 夹具在 `packages/ark-core/tests/conftest.py`：`ark_server`（`.call`、`.text`、`.tools`、`.vault`、`.token`）和 `start_ark`（可传 `core_toml`）。
- `test_path_guard_all_tools.py` 对服务器发布的每个工具的每个路径参数（`path`、`src`、`dst`）尝试隐藏路径。新增带路径参数的工具会被自动覆盖；新增没有路径参数的工具要把名字加进该文件的 `NO_PATH_PARAMS`，否则测试失败。

## 在 Windows 上被跳过的测试

创建符号链接需要权限（WinError 1314），相关用例用 `pytest.skip` 跳过：`test_path_guard.py`、`test_path_guard_hidden.py`、`test_review_fixes_low.py`。它们只在 CI 的 ubuntu 和 macos 上真正执行（`.github/workflows/test.yml`）。Windows 文件系统不区分大小写，`readonly` 的大小写测试在这里无论修复与否都通过，同样依赖 macOS 的 CI。
