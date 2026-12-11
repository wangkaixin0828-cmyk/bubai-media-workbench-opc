import { randomUUID } from 'node:crypto'
import { lstat, mkdir, readFile, realpath, rename, rm, writeFile } from 'node:fs/promises'
import { isAbsolute, join } from 'node:path'

const workspaceName = '不白自媒体工作台'

async function checkedLocation(selected) {
  if (typeof selected !== 'string' || !isAbsolute(selected)) {
    throw new Error('请选择有效的资料文件夹。')
  }
  const folder = await realpath(selected)
  if (!(await lstat(folder)).isDirectory()) throw new Error('请选择一个文件夹。')
  return { folder, data: join(folder, workspaceName) }
}

async function checkedConfig(data) {
  if (!(await lstat(data)).isDirectory()) throw new Error('工作台资料目录已移动。')
  const path = join(data, 'workbench.json')
  if (!(await lstat(path)).isFile()) throw new Error('工作台配置文件已移动。')
  return path
}

export async function restoreWorkspace(root) {
  try {
    const record = JSON.parse(await readFile(join(root, 'location.json'), 'utf8'))
    if (typeof record?.folder !== 'string' || !isAbsolute(record.folder)) return null
    const { folder, data } = await checkedLocation(record.folder)
    if (folder !== record.folder) return null
    const path = join(data, 'workbench.json')
    if (!(await lstat(data)).isDirectory() || !(await lstat(path)).isFile()) return null
    return { path }
  } catch (error) {
    if (error.code === 'ENOENT' || error.code === 'ENOTDIR' || error instanceof SyntaxError) return null
    throw error
  }
}

export async function selectWorkspace(selected, seedDemo) {
  const { folder, data } = await checkedLocation(selected)
  await mkdir(data).catch(error => {
    if (error.code !== 'EEXIST') throw error
  })
  if (!(await lstat(data)).isDirectory()) throw new Error('资料位置被同名文件或链接占用，请另选资料文件夹。')
  const path = join(data, 'workbench.json')
  const config = {
    schemaVersion: 1,
    displayName: workspaceName,
    projectDir: '01-Projects/不白自媒体',
    vaultDir: 'workspace/project-vault',
    mediaDir: 'workspace/media',
    seedDemo,
  }
  await writeFile(path, JSON.stringify(config, null, 2) + '\n', { flag: 'wx' }).catch(error => {
    if (error.code !== 'EEXIST') throw error
  })
  return { folder, path: await checkedConfig(data) }
}

export async function rememberWorkspace(root, folder) {
  await mkdir(root, { recursive: true })
  const tmp = join(root, `location-${randomUUID()}.tmp`)
  try {
    await writeFile(tmp, JSON.stringify({ folder }), { flag: 'wx', mode: 0o600 })
    await rename(tmp, join(root, 'location.json'))
  } finally {
    await rm(tmp, { force: true })
  }
}
