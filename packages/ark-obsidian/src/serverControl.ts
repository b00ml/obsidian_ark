// Obsidian plugin environment — must use require() for Node.js built-ins
import { Notice } from 'obsidian';

declare const require: (id: string) => any;
const { spawn, execFile } = require('child_process') as typeof import('child_process');
const { closeSync, mkdirSync, openSync, readFileSync, writeFileSync, existsSync, unlinkSync } = require('fs') as typeof import('fs');
const { join } = require('path') as typeof import('path');

export interface ServeLaunch {
  /** Directory of the ark project (where `uv run` finds the workspace). */
  projectDir: string;
  /** Python used to run uv; blank means `python` from PATH. */
  python: string;
  /** Vault root; ark.toml is read from here. */
  vaultPath: string;
  /** Token to ensure is set in .env; if blank, one is generated. */
  token: string;
  /** The address the panel expects serve on; its port is how an existing instance is recognised. */
  serverUrl: string;
}

/** What the plugin recorded about the process it started, so a stop can prove what it kills. */
interface ServeIdentity {
  pid: number;
  /** Executable path of the child we spawned. */
  exe: string;
  /** Vault the process serves; a second vault's serve is never ours. */
  vaultPath: string;
  port: number;
  startedAt: string;
  /** True when the instance was already running and only taken over, not spawned here. */
  adopted: boolean;
}

export type StartOutcome =
  | { status: 'started'; token: string; pid: number }
  | { status: 'already-running'; token: string; pid: number | null; adopted: boolean }
  | { status: 'failed'; reason: StartFailure; detail: string };

export type StartFailure = 'not-ready' | 'foreign-token' | 'port-conflict' | 'spawn-failed';

export type StopOutcome =
  | { status: 'stopped'; pid: number }
  | { status: 'not-running' }
  | { status: 'refused'; reason: 'identity-unverified' | 'identity-mismatch'; detail: string };

let child: ReturnType<typeof spawn> | null = null;
let lastLogPath: string | null = null;
let lastFailure: string | null = null;

const START_WAIT_MS = 90_000;
const HEALTH_POLL_MS = 500;

/**
 * Lifecycle calls are serialized: two clicks must not produce two managers racing for the same
 * port and pidfile. The dashboard, the ribbon and the settings panel all share this tail.
 */
let lifecycleTail: Promise<unknown> = Promise.resolve();

export function enqueueServeLifecycle<T>(task: () => Promise<T>): Promise<T> {
  const run = lifecycleTail.then(task, task);
  lifecycleTail = run.then(() => undefined, () => undefined);
  return run;
}

const arkDir = (vaultPath: string) => join(vaultPath, '.ark');
const pidFilePath = (vaultPath: string) => join(arkDir(vaultPath), 'serve.pid');
const identityFilePath = (vaultPath: string) => join(arkDir(vaultPath), 'serve.identity.json');
const coreLockPath = (vaultPath: string) => join(arkDir(vaultPath), 'core.lock');
const logFilePath = (vaultPath: string) => join(arkDir(vaultPath), 'serve.log');

function portOf(serverUrl: string): number {
  try {
    const url = new URL(serverUrl.trim());
    return url.port ? Number(url.port) : url.protocol === 'https:' ? 443 : 80;
  } catch {
    return 8650;
  }
}

export function isRunningHere(): boolean {
  return child !== null && child.exitCode === null;
}

function readPid(vaultPath: string): number | null {
  const pf = pidFilePath(vaultPath);
  if (!existsSync(pf)) return null;
  try {
    const pid = parseInt(readFileSync(pf, 'utf-8').trim(), 10);
    return Number.isNaN(pid) ? null : pid;
  } catch {
    return null;
  }
}

function readCoreLockPid(vaultPath: string): number | null {
  const path = coreLockPath(vaultPath);
  if (!existsSync(path)) return null;
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf-8')) as { pid?: unknown };
    return typeof parsed.pid === 'number' && Number.isInteger(parsed.pid) && parsed.pid > 0 ? parsed.pid : null;
  } catch {
    return null;
  }
}

function isArkServeCommand(commandLine: string): boolean {
  return /(ark_core|\bark(?:\.exe)?)\b.*\bserve\b/i.test(commandLine);
}

function readIdentity(vaultPath: string): ServeIdentity | null {
  const path = identityFilePath(vaultPath);
  if (!existsSync(path)) return null;
  try {
    const parsed = JSON.parse(readFileSync(path, 'utf-8')) as Partial<ServeIdentity>;
    if (typeof parsed.pid !== 'number') return null;
    return {
      pid: parsed.pid,
      exe: String(parsed.exe ?? ''),
      vaultPath: String(parsed.vaultPath ?? ''),
      port: Number(parsed.port ?? 0),
      startedAt: String(parsed.startedAt ?? ''),
      adopted: parsed.adopted === true,
    };
  } catch {
    return null;
  }
}

function writeIdentity(vaultPath: string, identity: ServeIdentity): void {
  mkdirSync(arkDir(vaultPath), { recursive: true });
  writeFileSync(identityFilePath(vaultPath), `${JSON.stringify(identity, null, 2)}\n`, 'utf-8');
  writeFileSync(pidFilePath(vaultPath), String(identity.pid), 'utf-8');
}

/** Drop both records; the pidfile without an identity would block the next stop as unverified. */
function forgetIdentity(vaultPath: string): void {
  for (const path of [pidFilePath(vaultPath), identityFilePath(vaultPath)]) {
    if (existsSync(path)) unlinkSync(path);
  }
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

/** Executable path and command line of a live pid; null when it is gone or cannot be read. */
interface LiveProcess {
  exe: string;
  commandLine: string;
}

function queryProcess(pid: number): Promise<LiveProcess | null> {
  return new Promise((resolve) => {
    if (process.platform !== 'win32') {
      execFile('ps', ['-p', String(pid), '-o', 'command='], { timeout: 5_000, encoding: 'utf-8' }, (error, stdout) => {
        if (error || !stdout || !String(stdout).trim()) {
          resolve(null);
          return;
        }
        resolve({ exe: '', commandLine: String(stdout).trim() });
      });
      return;
    }
    const script =
      `$p = Get-CimInstance Win32_Process -Filter "ProcessId=${pid}" -ErrorAction SilentlyContinue; ` +
      'if ($p) { [pscustomobject]@{ exe = $p.ExecutablePath; commandLine = $p.CommandLine } | ConvertTo-Json -Compress }';
    execFile(
      'powershell',
      ['-NoProfile', '-NonInteractive', '-Command', script],
      { windowsHide: true, timeout: 10_000, encoding: 'utf-8' },
      (error, stdout) => {
        if (error || !stdout || !String(stdout).trim()) {
          resolve(null);
          return;
        }
        try {
          const parsed = JSON.parse(String(stdout)) as { exe?: string; commandLine?: string };
          resolve({ exe: String(parsed.exe ?? ''), commandLine: String(parsed.commandLine ?? '') });
        } catch {
          resolve(null);
        }
      },
    );
  });
}

/** The pid that owns a listening TCP port, or null when nothing is listening. */
function queryPortOwner(port: number): Promise<number | null> {
  return new Promise((resolve) => {
    if (process.platform !== 'win32') {
      resolve(null);
      return;
    }
    const script =
      `$c = Get-NetTCPConnection -LocalPort ${port} -State Listen -ErrorAction SilentlyContinue | ` +
      'Select-Object -First 1; if ($c) { $c.OwningProcess }';
    execFile(
      'powershell',
      ['-NoProfile', '-NonInteractive', '-Command', script],
      { windowsHide: true, timeout: 10_000, encoding: 'utf-8' },
      (error, stdout) => {
        if (error || !stdout) {
          resolve(null);
          return;
        }
        const pid = parseInt(String(stdout).trim(), 10);
        resolve(Number.isNaN(pid) ? null : pid);
      },
    );
  });
}

function killTree(pid: number): Promise<void> {
  return new Promise((resolve) => {
    if (process.platform === 'win32') {
      execFile('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true }, () => resolve());
      return;
    }
    try {
      process.kill(-pid);
    } catch {
      try {
        process.kill(pid);
      } catch {
        /* already gone */
      }
    }
    resolve();
  });
}

/** Check if a serve process is running (by pidfile, this plugin's child, or core.lock). */
export function isServeRunning(vaultPath: string): boolean {
  if (child !== null && child.exitCode === null) return true;
  const pid = readPid(vaultPath);
  if (pid !== null) {
    if (alive(pid)) return true;
    forgetIdentity(vaultPath); // stale record: the holder is gone
  }
  const lockPid = readCoreLockPid(vaultPath);
  return lockPid !== null && alive(lockPid);
}

/** The last lines of `.ark/serve.log`, for reporting why a start failed. */
export function readLogTail(vaultPath: string, lines = 12): string {
  try {
    const text = readFileSync(logFilePath(vaultPath), 'utf-8');
    return text.split(/\r?\n/).filter((line) => line.trim()).slice(-lines).join('\n');
  } catch {
    return '';
  }
}

/**
 * The command that runs `ark serve`.
 *
 * The project venv is preferred over `uv run`: `uv run` inserts an `uv` process whose child does
 * not inherit the log descriptor under `detached: true`, so serve.log stayed empty and a startup
 * failure (the instance lock, for one) looked like a silent exit instead of a message.
 *
 * On Windows the venv's `pythonw.exe` is preferred over `python.exe`. `python.exe` is a console
 * binary, and a detached console child gets its own console window — `windowsHide` does not
 * prevent that, so every start flashed a terminal. `pythonw.exe` is the GUI-subsystem twin: same
 * interpreter, no console allocated, which is also what keeps it out of the taskbar.
 */
function serveCommand(l: ServeLaunch): { exe: string; args: string[] } {
  const args = ['-m', 'ark_core', 'serve', '--config', join(l.vaultPath, 'ark.toml')];
  if (l.projectDir.trim()) {
    const candidates =
      process.platform === 'win32'
        ? [join(l.projectDir, '.venv', 'Scripts', 'pythonw.exe'), join(l.projectDir, '.venv', 'Scripts', 'python.exe')]
        : [join(l.projectDir, '.venv', 'bin', 'python')];
    const found = candidates.find((path) => existsSync(path));
    if (found) return { exe: found, args };
  }
  return { exe: l.python.trim() || 'python', args: ['-m', 'uv', 'run', '--all-packages', 'python', ...args] };
}

function tokenFromEnv(vaultPath: string): string {
  try {
    const match = /^ARK_TOKEN\s*=\s*(.+)$/m.exec(readFileSync(join(vaultPath, '.env'), 'utf-8'));
    return match ? match[1].trim() : '';
  } catch {
    return '';
  }
}

/** Ensure `ARK_TOKEN` is set in the vault `.env`; returns the token now in effect. */
function ensureToken(vaultPath: string, requested: string): string {
  const envPath = join(vaultPath, '.env');
  let envText = '';
  try {
    envText = readFileSync(envPath, 'utf-8');
  } catch {
    // create new
  }
  let token = requested.trim() || tokenFromEnv(vaultPath);
  if (!token) {
    token = `ark_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
  }
  const next = /^ARK_TOKEN\s*=/m.test(envText)
    ? envText.replace(/^ARK_TOKEN\s*=.*$/m, `ARK_TOKEN=${token}`)
    : `${envText}\nARK_TOKEN=${token}\n`;
  writeFileSync(envPath, next, 'utf-8');
  return token;
}

/** Is anything listening on the port, and does it answer like an ark serve? */
type PortOccupancy = 'free' | 'ark-serve' | 'other';

async function portOccupancy(serverUrl: string): Promise<PortOccupancy> {
  const base = serverUrl.trim().replace(/\/+$/, '');
  try {
    const r = await fetch(`${base}/v1/models`, { signal: AbortSignal.timeout(2000) });
    // ark serve answers /v1/models (200 lists models, 401 when the token is missing or wrong).
    return r.status === 200 || r.status === 401 || r.status === 403 ? 'ark-serve' : 'other';
  } catch {
    try {
      await fetch(base, { method: 'HEAD', signal: AbortSignal.timeout(2000) });
      return 'other';
    } catch {
      return 'free';
    }
  }
}

/**
 * Start (or take over) `ark serve`, then wait until it is healthy.
 *
 * Order matters: an instance that is already healthy is adopted rather than duplicated, because a
 * second `ark serve` on the same vault dies on the instance lock — which the user sees as "it
 * said started, then vanished". And a start that never becomes healthy is torn down here, so a
 * pidfile never survives a process that failed to listen.
 */
export function startServe(l: ServeLaunch): Promise<StartOutcome> {
  return enqueueServeLifecycle(async () => {
    lastFailure = null;
    lastLogPath = logFilePath(l.vaultPath);
    const port = portOf(l.serverUrl);

    // An instance already serving with the token currently in .env is ours: adopt it unchanged.
    const envToken = tokenFromEnv(l.vaultPath);
    if (envToken && (await serveHealthy(l.serverUrl, envToken))) {
      return adopt(l, envToken, port);
    }

    const token = ensureToken(l.vaultPath, l.token);
    if (await serveHealthy(l.serverUrl, token)) return adopt(l, token, port);

    // Something is listening that does not accept our key. Starting would only die on the lock.
    const occupancy = await portOccupancy(l.serverUrl);
    if (occupancy !== 'free') {
      return {
        status: 'failed',
        reason: 'foreign-token',
        detail:
          occupancy === 'ark-serve'
            ? `端口 ${port} 上已有一个 ark serve，但它不接受当前的 token。` +
              '它可能是用另一把钥匙启动的；请先停掉它，或把那个 token 填进设置后重启服务器。'
            : `端口 ${port} 被另一个程序占用（它不响应 /v1/models）。请先关掉那个程序，或改用别的端口。`,
      };
    }

    const existing = readPid(l.vaultPath);
    if (existing !== null && alive(existing)) {
      const live = await queryProcess(existing);
      return {
        status: 'failed',
        reason: 'port-conflict',
        detail:
          `pidfile 里记录的进程 pid=${existing} 仍在运行，但端口 ${port} 上没有响应它的服务。` +
          `它可能是卡住的旧实例${live?.commandLine ? `（${live.commandLine}）` : ''}；请先停止它。`,
      };
    }

    const spawned = spawnServe(l, port);
    if (spawned === null) {
      return { status: 'failed', reason: 'spawn-failed', detail: lastFailure ?? '无法启动子进程' };
    }

    const ready = await waitForHealth(l.serverUrl, token, spawned.pid);
    if (!ready) {
      // Tear the attempt down: a pidfile and identity pointing at a process that never listened
      // is what makes the next start refuse to run.
      await killTree(spawned.pid);
      forgetIdentity(l.vaultPath);
      lastFailure = readLogTail(l.vaultPath) || lastFailure;
      return {
        status: 'failed',
        reason: 'not-ready',
        detail: lastFailure
          ? `ark serve 未就绪，已停止该进程。日志末尾：\n${lastFailure}`
          : `ark serve 在 ${START_WAIT_MS / 1000}s 内未就绪，已停止该进程；详见 ${logFilePath(l.vaultPath)}`,
      };
    }
    return { status: 'started', token, pid: spawned.pid };
  });
}

/** Record an already-healthy instance so `stop` can verify and manage it. */
async function adopt(l: ServeLaunch, token: string, port: number): Promise<StartOutcome> {
  const owner = await queryPortOwner(port);
  if (owner !== null) {
    writeIdentity(l.vaultPath, {
      pid: owner,
      exe: '',
      vaultPath: l.vaultPath,
      port,
      startedAt: new Date().toISOString(),
      adopted: true,
    });
  }
  // Adoption deliberately keeps the old process. Two retro incidents came from treating
  // "started OK" as "runs the new code", so say out loud that nothing was replaced.
  new Notice('已接管运行中的实例，未替换进程——若刚更新代码请重启服务。');
  return { status: 'already-running', token, pid: owner, adopted: true };
}

/** Spawn the child; null when Node refused outright (reported in `lastFailure`). */
function spawnServe(l: ServeLaunch, port: number): { pid: number } | null {
  mkdirSync(arkDir(l.vaultPath), { recursive: true });
  const log = openSync(logFilePath(l.vaultPath), 'a');
  const { exe, args } = serveCommand(l);  try {
    child = spawn(exe, args, {
      cwd: l.projectDir,
      detached: true,
      stdio: ['ignore', log, log],
      windowsHide: true,
      shell: false,
      env: {
        ...process.env,
        // LiteLLM fetches its model price table from GitHub on first use, retrying for ~30s when
        // the network is slow or blocked — which made every start look hung and unready. The
        // bundled copy is enough to run a turn (prices only feed the cost display).
        LITELLM_LOCAL_MODEL_COST_MAP: 'true',
      },
    });
  } catch (error) {
    lastFailure = error instanceof Error ? error.message : String(error);
    return null;
  } finally {
    closeSync(log);
  }
  if (!child.pid) return null;

  const pid = child.pid;
  writeIdentity(l.vaultPath, {
    pid,
    exe,
    vaultPath: l.vaultPath,
    port,
    startedAt: new Date().toISOString(),
    adopted: false,
  });
  const spawnedFor = child;
  child.on('exit', () => {
    if (child === spawnedFor) child = null;
  });
  child.on('error', (error) => {
    lastFailure = error.message;
    if (child === spawnedFor) child = null;
  });
  child.unref();
  return { pid };
}

async function waitForHealth(serverUrl: string, token: string, pid: number): Promise<boolean> {
  const deadline = Date.now() + START_WAIT_MS;
  while (Date.now() < deadline) {
    if (await serveHealthy(serverUrl, token)) return true;
    // The child is gone and nothing took its place: waiting out the deadline only delays the report.
    if (!alive(pid)) return false;
    await new Promise((resolve) => setTimeout(resolve, HEALTH_POLL_MS));
  }
  return false;
}

/**
 * Stop the serve process, but only one this plugin can prove is its own.
 *
 * Killing by pidfile alone can hit an unrelated process once the pid is reused. So the recorded
 * identity is checked against the live process (executable and command line) and any mismatch
 * refuses the stop with a diagnostic instead of terminating something unknown.
 */
export function stopServe(vaultPath: string): Promise<StopOutcome> {
  return enqueueServeLifecycle(async () => {
    const identity = readIdentity(vaultPath);
    const pid = readPid(vaultPath) ?? identity?.pid ?? null;

    if (pid === null) {
      // Fallback for CLI / Agent / autostart-launched `ark serve`: read `.ark/core.lock`
      // and verify the live process command line before terminating.
      const lockPid = readCoreLockPid(vaultPath);
      if (lockPid === null || !alive(lockPid)) return { status: 'not-running' };
      const live = await queryProcess(lockPid);
      if (live === null) {
        return {
          status: 'refused',
          reason: 'identity-unverified',
          detail: `无法读取 pid=${lockPid} 的命令行，不能确认它是 ark serve，没有终止任何进程。`,
        };
      }
      if (!isArkServeCommand(live.commandLine)) {
        return {
          status: 'refused',
          reason: 'identity-mismatch',
          detail: `pid=${lockPid} 的命令行是「${live.commandLine || '(不可读)'}」，与 ark serve 不符，没有终止任何进程。`,
        };
      }
      await killTree(lockPid);
      return { status: 'stopped', pid: lockPid };
    }

    if (!alive(pid)) {
      forgetIdentity(vaultPath);
      return { status: 'not-running' };
    }

    // A child this plugin spawned in this session is proof enough; anything else needs the record.
    const ours = child !== null && child.pid === pid;
    if (!ours) {
      if (identity === null) {
        return {
          status: 'refused',
          reason: 'identity-unverified',
          detail:
            `pid=${pid} 在运行，但没有身份记录（serve.identity.json 缺失），无法确认它是本仓库的 ark serve，` +
            '因此没有终止任何进程。请手工核对后停止它。',
        };
      }
      const live = await queryProcess(pid);
      if (live === null) {
        return {
          status: 'refused',
          reason: 'identity-unverified',
          detail: `无法读取 pid=${pid} 的可执行路径与命令行，不能确认身份，没有终止任何进程。`,
        };
      }
      const exeOk = !identity.exe || live.exe.toLowerCase() === identity.exe.toLowerCase();
      const isArkServe = isArkServeCommand(live.commandLine);
      if (!exeOk || !isArkServe) {
        return {
          status: 'refused',
          reason: 'identity-mismatch',
          detail:
            `pid=${pid} 的命令行是「${live.commandLine || '(不可读)'}」，与本仓库记录的 ark serve 不符，` +
            '没有终止任何进程。',
        };
      }
    }

    child = null;
    await killTree(pid);
    forgetIdentity(vaultPath);
    return { status: 'stopped', pid };
  });
}

/** Why the last start failed, as the child reported it. */
export function lastStartFailure(): string | null {
  return lastFailure;
}

/** The log file the last start wrote to. */
export function lastStartLogPath(): string | null {
  return lastLogPath;
}

/**
 * The copy a "nothing to stop" outcome deserves, given whether the service is actually alive.
 *
 * A script-started instance has no pid/identity record, so `stopServe` reports not-running
 * even while the vault is being served - the panel only ever stops what it started. Saying
 * "not running" there sent the user hunting a service that was up; the alive probe tells the
 * two situations apart.
 */
export function stopNotRunningCopy(portAlive: boolean): string {
  return portAlive
    ? '服务在运行，但不归本面板管理（缺少 pid/身份记录，通常由部署脚本启动）：请用部署脚本停止，或从面板重启一次以接管。'
    : 'ark serve 未在运行。';
}

export async function serveHealthy(serverUrl: string, token: string): Promise<boolean> {
  try {
    const headers: Record<string, string> = {};
    if (token.trim()) headers.Authorization = `Bearer ${token}`;
    const r = await fetch(`${serverUrl.trim().replace(/\/+$/, '')}/v1/models`, {
      headers,
      signal: AbortSignal.timeout(2000),
    });
    return r.ok || r.status === 401; // 401 means serve is up but needs a token
  } catch {
    return false;
  }
}
