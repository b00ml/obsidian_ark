# 开机自启

`ark serve` 是前台进程，不自带守护、重启或进程管理（见 [design.md](design.md) §3.3）。要让 Core 随开机或登录常驻，交给操作系统。下面三种方式都只是启动同一条命令：

```
ark serve --config <知识库>/ark.toml
```

`--config` 用绝对路径。把 `ark` 换成它的完整路径（Windows 用 `where ark`，macOS 和 Linux 用 `which ark`），因为开机任务的 `PATH` 通常比交互终端短。

同一个知识库只能有一个 Core。已有 Core 在运行时再启动，会以非零状态退出，并报出占用者的进程号和端口。Core 被杀或崩溃后，下一次启动会直接接管，不需要清理 `.ark/core.lock`。所以下面的"失败后重启"设置可以放心打开。

## Windows 任务计划程序

在 PowerShell 中创建登录时触发的任务：

```powershell
$action  = New-ScheduledTaskAction -Execute "C:\path\to\ark.exe" `
           -Argument "serve --config D:\vault\ark.toml"
$trigger = New-ScheduledTaskTrigger -AtLogOn
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "Ark Core" -Action $action -Trigger $trigger -Settings $settings
```

`-ExecutionTimeLimit ([TimeSpan]::Zero)` 取消默认的 72 小时终止。手动启动、停止用 `Start-ScheduledTask -TaskName "Ark Core"` 和 `Stop-ScheduledTask -TaskName "Ark Core"`。

## macOS launchd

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
    <string>/path/to/ark</string>
    <string>serve</string>
    <string>--config</string>
    <string>/path/to/vault/ark.toml</string>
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

`SuccessfulExit=false` 表示只在异常退出时重启。加载和卸载：

```
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.ark.core.plist
launchctl bootout gui/$(id -u)/com.ark.core
```

## Linux systemd 用户服务

保存为 `~/.config/systemd/user/ark-core.service`：

```ini
[Unit]
Description=Ark Core

[Service]
ExecStart=/path/to/ark serve --config /path/to/vault/ark.toml
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

启用并立即启动：

```
systemctl --user daemon-reload
systemctl --user enable --now ark-core.service
```

默认情况下用户服务只在登录后运行。要在未登录时也开机启动，执行一次 `loginctl enable-linger $USER`。查看日志用 `journalctl --user -u ark-core`。
