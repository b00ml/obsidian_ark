# 部署与开机自启

`ark serve` 是前台进程，不自带守护进程、自动重启或进程管理。需要长期常驻运行时，建议交给操作系统的原生服务管理器（Task Scheduler / `launchd` / `systemd`）。

同一个知识库同一时间只能运行一个 `ark serve` 实例；若进程异常退出，下一次启动会自动接管，无需手动清理 `.ark/core.lock`，因此可以放心开启失败重启策略。

---

## 1. 开机自启配置

以下三种方式均运行同一条命令（建议将 `ark` 替换为绝对路径，Windows 用 `where ark`、macOS/Linux 用 `which ark` 查询）：

```text
<绝对路径/ark> serve --config <绝对路径/你的Vault/ark.toml>
```

### Windows 任务计划程序

在 PowerShell 中创建登录时自动触发的任务：

```powershell
$action  = New-ScheduledTaskAction -Execute "E:\path\to\obsidian_ark\.venv\Scripts\ark.exe" `
           -Argument 'serve --config "D:\Notes\MyVault\ark.toml"'
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Ark Core" -Action $action -Trigger $trigger -Settings $settings
```

常用管理命令：
```powershell
Start-ScheduledTask -TaskName "Ark Core"
Stop-ScheduledTask -TaskName "Ark Core"
```

### macOS `launchd`

保存为 `~/Library/LaunchAgents/com.ark.core.plist`：

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.ark.core</string>
  <key>ProgramArguments</key>
  <array>
    <string>/path/to/obsidian_ark/.venv/bin/ark</string>
    <string>serve</string>
    <string>--config</string>
    <string>/path/to/MyVault/ark.toml</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <dict>
    <key>SuccessfulExit</key>
    <false/>
  </dict>
  <key>StandardOutPath</key>
  <string>/tmp/ark-core.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/ark-core.log</string>
</dict>
</plist>
```

加载与卸载：
```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ark.core.plist
launchctl bootout gui/$(id -u)/com.ark.core
```

### Linux `systemd` 用户服务

保存为 `~/.config/systemd/user/ark-core.service`：

```ini
[Unit]
Description=Ark Core

[Service]
ExecStart=/path/to/obsidian_ark/.venv/bin/ark serve --config /path/to/MyVault/ark.toml
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

启用并立即启动：
```bash
systemctl --user daemon-reload
systemctl --user enable --now ark-core.service
# 如需未登录时也开机启动：
loginctl enable-linger $USER
# 查看日志：
journalctl --user -u ark-core -f
```

---

## 2. 远程访问与 `allowed_hosts`

默认情况下 `ark serve` 仅监听 `127.0.0.1:8650`，并拒绝非回环 Host 请求以防 DNS Rebinding 攻击。

如果你需要从另一台设备（例如通过 **Tailscale** 或可信内网）连接本机的 `ark serve`：

1. 修改知识库 `ark.toml` 的 `[core]` 段：
   ```toml
   [core]
   listen = "100.x.y.z:8650"                  # 绑定 Tailscale 网卡 IP（避免直接 0.0.0.0 暴露到公网）
   allowed_hosts = ["100.x.y.z:8650"]         # 显式放行对应 Host 头
   ```
2. 重启 `ark serve`。
3. 在远端设备的 Obsidian 插件或 MCP 客户端配置中填入 `http://100.x.y.z:8650` 与相同的 `ARK_TOKEN`。

> **安全提醒**：切勿将无 TLS 的 `ark serve` 直接暴露在公网 IP 或开放端口上；跨设备访问请务必走 Tailscale / WireGuard 等加密隧道，并妥善保管 `ARK_TOKEN`。
