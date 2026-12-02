#!/usr/bin/env python3
"""Local deployment for the ark Obsidian plugin and its backend.

Two retro incidents (2026-11-21) came from deploying without restarting the running
`ark serve`, then diagnosing the old process as if it ran the new code. This script
makes the deployment checklist executable: build the plugin, copy it into the vault,
optionally restart the backend, and verify that the freshly started service reports
the git short hash of *this* repository on its startup line.

Usage:
    python scripts/deploy_local.py --vault <vault路径> [--restart] [--skip-build]

Steps:
    1. `npm run build` in packages/ark-obsidian (skipped with --skip-build).
    2. Copy dist/{main.js,manifest.json,styles.css} into <vault>/.obsidian/plugins/ark/
       (the vault's data.json is never touched; the plugin directory must already exist).
    3. With --restart: stop whatever listens on the vault's ark.toml port, start
       `pythonw -m ark_core serve --config <vault>/ark.toml` detached (stdout/stderr
       appended to <vault>/.ark/serve.log — the same log the Obsidian panel reads, so
       panel and script see one truth), wait for the port, and verify the startup line's
       `code <hash>` equals this repository's HEAD. A mismatch exits non-zero: the
       service is then *not* running the code you think it is.

stdlib only; exits 0 on success, 1 build failure, 2 deployment/copy failure,
3 restart failure, 4 code-identity mismatch, 64 usage/environment error.
"""

import argparse
import re
import shutil
import socket
import subprocess
import sys
import time
import tomllib
import os
from pathlib import Path

EXIT_BUILD = 1
EXIT_COPY = 2
EXIT_RESTART = 3
EXIT_VERIFY = 4
EXIT_USAGE = 64

DIST_FILES = ("main.js", "manifest.json", "styles.css")
DEFAULT_PORT = 8650
START_WAIT_SECONDS = 90
STOP_WAIT_SECONDS = 15
CODE_RE = re.compile(r"\bcode ([0-9a-f]{7}|unknown)\b")
STARTUP_LINE_RE = re.compile(r"^plugins:.*$", re.MULTILINE)

DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0)
NEW_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def out(message: str) -> None:
    print(f"[deploy] {message}", flush=True)


def reconfigure_streams() -> None:
    """Agent- and CI-friendly output: never crash on an unencodable console."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def find_repo_root(start: Path) -> Path | None:
    """The ark repository root: the closest directory above this script with a pyproject.toml."""
    for directory in (start, *start.parents):
        if (directory / "pyproject.toml").is_file():
            return directory
    return None


def git_head_hash(repo_root: Path) -> str:
    """Short hash of the repository HEAD, or `unknown` outside a git work tree."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True, encoding="utf-8",
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout.strip()[:7]
    except (OSError, subprocess.SubprocessError):
        pass
    return "unknown"


def ensure_frontend_deps(obsidian_dir: Path) -> bool:
    """Fresh checkouts (and the ark-ui package since Spec 3a) ship without node_modules; the
    esbuild failure then is 9 cryptic "Could not resolve: preact" lines. Install up front."""
    npm = shutil.which("npm")
    if npm is None:
        return True  # build_plugin reports the missing npm with its own clearer message
    ui_dir = obsidian_dir.parent / "ark-ui"
    probes = [
        (ui_dir / "node_modules" / "preact", ui_dir),
        (obsidian_dir / "node_modules" / "esbuild", obsidian_dir),
    ]
    for probe, pkg_dir in probes:
        if probe.exists():
            continue
        out(f"{pkg_dir.name} 依赖缺失，npm install 中（{pkg_dir}）...")
        result = subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=pkg_dir)
        if result.returncode != 0:
            out(f"错误：npm install 失败（{pkg_dir}），退出码 {result.returncode}。")
            return False
        out(f"{pkg_dir.name} 依赖就绪。")
    return True


def build_plugin(obsidian_dir: Path) -> int:
    out(f"npm run build（{obsidian_dir}）...")
    npm = shutil.which("npm")  # Windows: CreateProcess finds .exe only, npm ships as npm.cmd
    if npm is None:
        out("错误：找不到 npm。请安装 Node.js 后重试，或用 --skip-build 跳过构建。")
        return EXIT_BUILD
    if not ensure_frontend_deps(obsidian_dir):
        return EXIT_BUILD
    try:
        result = subprocess.run([npm, "run", "build"], cwd=obsidian_dir)
    except FileNotFoundError:
        out("错误：找不到 npm。请安装 Node.js 后重试，或用 --skip-build 跳过构建。")
        return EXIT_BUILD
    if result.returncode != 0:
        out(f"错误：npm run build 失败，退出码 {result.returncode}。")
        return EXIT_BUILD
    out("build 完成。")
    return 0


def deploy_dist(obsidian_dir: Path, vault: Path) -> int:
    dist = obsidian_dir / "dist"
    plugin_dir = vault / ".obsidian" / "plugins" / "ark"
    if not plugin_dir.is_dir():
        out(f"错误：插件目录不存在：{plugin_dir}")
        out("请确认 --vault 指向正确的 vault，并且已在 Obsidian 中启用过 ark 插件"
            "（首次安装请手动把 dist/ 拷入 .obsidian/plugins/ark/ 后启用）。")
        return EXIT_COPY
    for name in DIST_FILES:
        source = dist / name
        if not source.is_file():
            out(f"错误：dist 缺少 {name}（build 是否真的成功？）。")
            return EXIT_COPY
        target = plugin_dir / name
        if target.exists() and target.read_bytes() == source.read_bytes():
            out(f"  {name}：内容未变化，跳过写入")
        else:
            shutil.copy2(source, target)
            out(f"  {name}：已拷贝")
    kept = "data.json 保留未动" if (plugin_dir / "data.json").exists() else "data.json 尚不存在（插件首次配置后生成）"
    out(f"插件已部署到 {plugin_dir}（{kept}）。")
    return 0


def parse_listen_port(listen: str) -> int | None:
    """Return a valid TCP port parsed from an ark listen address."""
    _, _, raw_port = listen.rpartition(":")
    if not raw_port.isdecimal() or not 0 < int(raw_port) < 65536:
        return None
    return int(raw_port)


def vault_port(vault: Path) -> int | None:
    """The port ark.toml serves on (`[core] listen`, default 127.0.0.1:8650)."""
    config = vault / "ark.toml"
    if not config.is_file():
        out(f"错误：找不到 {config}；--restart 需要 vault 已初始化（含 ark.toml）。")
        return None
    try:
        data = tomllib.loads(config.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        out(f"错误：读取 {config} 失败：{error}")
        return None
    listen = str(data.get("core", {}).get("listen", f"127.0.0.1:{DEFAULT_PORT}"))
    port = parse_listen_port(listen)
    if port is None:
        out(f"错误：{config} 的 [core] listen 无法解析出端口：{listen!r}")
        return None
    return port


def port_pid(port: int) -> int | None:
    """The pid listening on the port (Windows: PowerShell, then netstat; POSIX: lsof)."""
    if os.name == "nt":
        script = (
            f"$c = Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | "
            "Select-Object -First 1; if ($c) { $c.OwningProcess }"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            owner = result.stdout.strip()
            if owner.isdigit():
                return int(owner)
            # PowerShell failed or answered nothing: fall back to netstat before giving up.
            # netstat prints in the console codepage (GBK on zh-CN Windows), which explodes
            # a UTF-8 text read mid-line and leaves stdout None - decode leniently instead.
            result = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=20)
            for line in result.stdout.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
                    return int(parts[4])
        except (OSError, subprocess.SubprocessError):
            return None
        return None
    try:
        result = subprocess.run(["lsof", "-ti", f"tcp:{port}", "-s", "TCP:LISTEN"],
                                capture_output=True, text=True, encoding="utf-8", timeout=20)
        owner = result.stdout.strip().splitlines()
        return int(owner[0]) if owner and owner[0].isdigit() else None
    except (OSError, subprocess.SubprocessError):
        return None


def stop_pid(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        return
    import signal
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            return
        time.sleep(1.5)
        try:
            os.kill(pid, 0)
        except OSError:
            return


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.4)
        return probe.connect_ex((host, port)) == 0


def wait_port(port: int, want_open: bool, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if port_open(port) == want_open:
            return True
        time.sleep(0.25 if not want_open else 0.5)
    return False


def venv_python(repo_root: Path) -> Path | None:
    """The venv interpreter to run serve with; pythonw first on Windows (no console flash)."""
    if os.name == "nt":
        for name in ("pythonw.exe", "python.exe"):
            candidate = repo_root / ".venv" / "Scripts" / name
            if candidate.is_file():
                return candidate
        return None
    candidate = repo_root / ".venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def serve_log_path(vault: Path) -> Path:
    return vault / ".ark" / "serve.log"


def startup_line_since(log_path: Path, offset: int) -> str | None:
    """The last `plugins:` startup line appended after `offset`, or None."""
    try:
        with log_path.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(offset)
            text = handle.read()
    except OSError:
        return None
    lines = STARTUP_LINE_RE.findall(text)
    return lines[-1] if lines else None


def startup_code(line: str) -> str | None:
    """Extract the repository identity from a service startup line."""
    match = CODE_RE.search(line)
    return match.group(1) if match else None


def restart_serve(vault: Path, repo_root: Path) -> int:
    port = vault_port(vault)
    if port is None:
        return EXIT_RESTART

    pid = port_pid(port)
    if pid is not None:
        out(f"端口 {port} 上的现有实例 pid={pid}，停止中（taskkill /T /F）...")
        stop_pid(pid)
        if not wait_port(port, want_open=False, timeout=STOP_WAIT_SECONDS):
            out(f"错误：端口 {port} 在 {STOP_WAIT_SECONDS}s 后仍被占用，无法安全重启。")
            return EXIT_RESTART
        out("旧实例已停止，端口已释放。")
    elif port_open(port):
        out(f"错误：端口 {port} 有监听但拿不到进程 PID，无法安全停止。请手动处理。")
        return EXIT_RESTART
    else:
        out(f"端口 {port} 当前空闲，无需停止旧实例。")

    python = venv_python(repo_root)
    if python is None:
        out(f"错误：未找到 venv 解释器 {repo_root / '.venv'}。请先 `python -m uv sync` 创建，或手动重启：")
        out(f"  pythonw -m ark_core serve --config {vault / 'ark.toml'}")
        return EXIT_RESTART
    if python.name != "pythonw.exe":
        out(f"警告：未找到 pythonw.exe，退回 {python.name}（控制台子系统，可能闪出窗口）。")

    log_path = serve_log_path(vault)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    offset = log_path.stat().st_size if log_path.exists() else 0
    command = [str(python), "-m", "ark_core", "serve", "--config", str(vault / "ark.toml")]
    out(f"启动 serve：{' '.join(command)}")
    with log_path.open("ab") as log:
        subprocess.Popen(
            command,
            cwd=repo_root,
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            creationflags=DETACHED | NEW_GROUP if os.name == "nt" else 0,
            **({"start_new_session": True} if os.name != "nt" else {}),
        )

    if not wait_port(port, want_open=True, timeout=START_WAIT_SECONDS):
        out(f"错误：serve 在 {START_WAIT_SECONDS}s 内未监听端口 {port}。日志末尾：")
        out("    " + startup_line_since(log_path, offset) or "")
        out(f"    完整日志：{log_path}")
        return EXIT_RESTART
    out(f"端口 {port} 已就绪。")

    line = startup_line_since(log_path, offset)
    if line is None:
        out(f"错误：启动日志中找不到 plugins: 启动行，无法校验代码身份（日志：{log_path}）。")
        return EXIT_VERIFY
    running = startup_code(line)
    if running is None:
        out(f"错误：启动行未携带代码身份（应为 `code <hash>`），疑似旧版本代码。启动行：{line.strip()}")
        return EXIT_VERIFY
    expected = git_head_hash(repo_root)
    if running == expected:
        out(f"代码身份校验通过：code {running} == 仓库 HEAD {expected}。")
    elif running == "unknown" and expected == "unknown":
        out("警告：运行中服务与仓库都无法确定 git 身份（非 git 源码树），跳过哈希比对。")
    else:
        out(f"错误：运行中服务 code {running} != 仓库 HEAD {expected}——部署或重启未生效！")
        out(f"启动行：{line.strip()}")
        return EXIT_VERIFY
    return 0


def is_linked_worktree(repo_root: Path) -> bool:
    """Linked git worktrees have a `.git` file pointing back to the main repo, not a `.git/` dir.

    Starting a long-lived `ark serve` from a linked worktree binds the live vault to that
    worktree's `.venv`, locking `.pyd` files on Windows so `git worktree remove` fails later.
    """
    return (repo_root / ".git").is_file()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="deploy_local.py",
        description="本地部署：build ark-obsidian → 拷贝插件到 vault → 可选重启 ark serve 并校验代码身份。",
    )
    parser.add_argument("--vault", required=True, help="目标 vault 根目录（含 .obsidian/ 与 ark.toml）")
    parser.add_argument("--restart", action="store_true", help="重启该 vault 的 ark serve 并校验启动行哈希与本仓库 HEAD 一致")
    parser.add_argument("--skip-build", action="store_true", help="跳过 npm run build，直接使用已有 dist 产物")
    parser.add_argument(
        "--allow-worktree",
        action="store_true",
        help="允许从临时 git worktree 触发 --restart（默认拒绝，防止常驻服务锁死 worktree 的 .venv）",
    )
    args = parser.parse_args(argv)

    repo_root = find_repo_root(Path(__file__).resolve())
    if repo_root is None:
        out("错误：无法从脚本位置向上定位仓库根（未找到 pyproject.toml）。")
        return EXIT_USAGE
    if args.restart and is_linked_worktree(repo_root) and not args.allow_worktree:
        out(f"错误：当前位于临时 git worktree（{repo_root}），默认拒绝 --restart。")
        out("常驻 ark serve 会锁住该 worktree 的 .venv，导致后续清理失败；请切回主仓库部署，或显式加 --allow-worktree。")
        return EXIT_USAGE
    vault = Path(args.vault).expanduser().resolve()
    if not vault.is_dir():
        out(f"错误：vault 目录不存在：{vault}")
        return EXIT_USAGE

    out(f"仓库根：{repo_root}")
    out(f"仓库 HEAD：{git_head_hash(repo_root)}")
    out(f"目标 vault：{vault}")

    if not args.skip_build:
        failed = build_plugin(repo_root / "packages" / "ark-obsidian")
        if failed:
            return failed
    else:
        out("跳过 build（--skip-build）。")

    failed = deploy_dist(repo_root / "packages" / "ark-obsidian", vault)
    if failed:
        return failed

    if not args.restart:
        out("提醒：后端代码（Python 侧）若有改动，必须重启服务才会生效——部署插件不影响已运行的进程。")
        out(f"重启命令：python scripts/deploy_local.py --vault {vault} --restart")
        out("校验：重启后脚本会核对 serve 启动行的 `code <hash>` 与仓库 HEAD。")
        return 0

    return restart_serve(vault, repo_root)


if __name__ == "__main__":
    reconfigure_streams()
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        out("中断。")
        sys.exit(130)
