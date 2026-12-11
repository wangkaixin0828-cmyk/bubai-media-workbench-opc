import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { access, cp, mkdtemp, realpath, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

export const supportedPlatform = process.platform === 'win32' && process.arch === 'x64'
const packageRoot = fileURLToPath(new URL('../', import.meta.url))
const pythonPath = root => join(root, 'runtime-dsh', 'win32-x64', 'python.exe')
const stagePrefix = 'bubai-wb-'

async function removeExecutionRoot(parent, root) {
  // Delete only the unique temp directory this process staged, never the
  // installed package or the folder containing user workbench data.
  try {
    const checked = await realpath(root)
    if (checked === root && dirname(checked) === parent && basename(checked).startsWith(stagePrefix)) {
      await rm(checked, { recursive: true, force: true, maxRetries: 4, retryDelay: 150 })
    }
  } catch {
    // The OS can temporarily hold DLLs open. Only package code was staged.
  }
}

async function executionFiles() {
  if (pythonPath(packageRoot).length <= 200) return { root: packageRoot, cleanup: async () => {} }
  // Deep pnpm profile paths can exceed the DLL loader's limit even when
  // CreateProcess accepts an extended-length path for python.exe.
  const parent = await realpath(tmpdir())
  const root = await mkdtemp(join(parent, stagePrefix))
  const cleanup = () => removeExecutionRoot(parent, root)
  try {
    for (const dir of ['core', 'runtime-dsh']) {
      await cp(join(packageRoot, dir), join(root, dir), { recursive: true })
    }
    return { root, cleanup }
  } catch (error) {
    await cleanup()
    throw error
  }
}

export function createSidecar() {
  let active
  let disposed = false

  function close(run) {
    const child = run?.child
    if (!child) return
    child.stdin.end()
    const force = setTimeout(() => child.kill(), 5000)
    force.unref()
    child.once('exit', () => clearTimeout(force))
  }

  async function start(path) {
    if (disposed) throw new Error('工作台已停用。')
    if (!supportedPlatform) throw new Error('此版本适用于 Windows 64 位（x64）。')
    if (active?.path === path) return active.ready
    close(active)
    const run = { path }
    active = run
    run.ready = launch(run)
    try {
      return await run.ready
    } catch (error) {
      if (active === run) active = undefined
      close(run)
      throw error
    }
  }

  async function launch(run) {
    try {
      await access(pythonPath(packageRoot))
    } catch {
      throw new Error('安装包缺少 Windows 运行组件，请重新安装工作台。')
    }
    let files
    try {
      files = await executionFiles()
    } catch {
      throw new Error('无法准备工作台运行组件，请检查 Windows 临时文件夹是否可写。')
    }
    if (disposed || active !== run) {
      await files.cleanup()
      throw new Error('工作台已关闭或资料位置已更新。')
    }
    const entry = join(files.root, 'core', 'server.py')
    const key = randomBytes(32).toString('hex')
    const needed = new Set(['systemroot', 'windir', 'temp', 'tmp', 'path', 'appdata', 'localappdata', 'userprofile', 'comspec'])
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => needed.has(name.toLowerCase())))
    let server
    try {
      server = spawn(pythonPath(files.root), ['-B', '-u', entry, '--config', run.path, '--dsh-hosted'], {
        cwd: dirname(entry),
        windowsHide: true,
        stdio: ['pipe', 'pipe', 'pipe'],
        env: { ...env, BUBAI_WORKBENCH_PROXY_KEY: key, PYTHONIOENCODING: 'utf-8' },
      })
    } catch (error) {
      await files.cleanup()
      throw error
    }
    run.child = server
    for (const stream of [server.stdin, server.stdout, server.stderr]) stream.on('error', () => {})
    server.stderr.resume()
    const lines = createInterface({ input: server.stdout })
    lines.on('error', () => {})
    return new Promise((resolve, reject) => {
      const timeout = setTimeout(() => {
        clear()
        reject(new Error('工作台启动超时，请重试，并检查资料文件夹的访问权限。'))
      }, 15000)
      function clear() {
        clearTimeout(timeout)
        lines.close()
        server.stdout.resume()
      }
      lines.on('line', (line) => {
        const match = /^BUBAI_WORKBENCH_PORT=(\d{1,5})$/.exec(line)
        const port = match && Number(match[1])
        if (port && port <= 65535) {
          clear()
          resolve({ port, key })
        }
      })
      server.once('error', () => {
        clear()
        if (!server.pid) void files.cleanup()
        reject(new Error('无法启动工作台运行组件，请重新安装后重试。'))
      })
      server.once('exit', () => {
        clear()
        void files.cleanup()
        run.child = undefined
        if (active === run) active = undefined
        reject(new Error('无法读取或初始化工作台资料，请检查该文件夹及配置的访问权限。'))
      })
    })
  }

  return {
    start,
    stop() {
      disposed = true
      close(active)
    },
  }
}
