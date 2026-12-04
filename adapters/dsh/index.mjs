import { createServer } from 'node:http'
import { readFile, realpath } from 'node:fs/promises'
import { resolve, join, dirname } from 'node:path'
import { timingSafeEqual } from 'node:crypto'

export const name = 'student-handoff'
export const inject = ['connection', 'webServer']

async function readSettings() {
  const configFile = process.env.STUDENT_WORKBENCH_CONFIG ||
    join(process.env.LOCALAPPDATA, 'OneCompanyWorkbench', 'workbench.json')
  const config = JSON.parse((await readFile(configFile, 'utf8')).replace(/^\uFEFF/, ''))
  const settings = config.dsh
  if (!settings?.enabled) throw new Error('请在学员工作台的配置中启用 DSH')
  if (!settings.groupName?.trim()) throw new Error('请配置此学员的岗位群')
  const port = settings.bridgePort ?? 18647
  const desktopPort = config.port ?? 18646
  if (![port, desktopPort].every(p => Number.isInteger(p) && p > 0 && p <= 65535) || port === desktopPort)
    throw new Error('工作台和桥接端口必须为两个有效的不同端口')
  if (typeof config.vaultDir !== 'string' || !config.vaultDir.trim()) throw new Error('请配置业务知识库')
  return {
    port, host: '127.0.0.1:' + port, desktop: 'http://127.0.0.1:' + desktopPort,
    vault: resolve(dirname(configFile), config.vaultDir), group: settings.groupName.trim(),
    keyFile: join(dirname(configFile), '.state', 'bridge.key')
  }
}

const ROLE_NAMES = new Set(['项目经理','内容编导','剪辑专员','复盘顾问','社群运营','产品经理','直播运营'])
const rows = value => Array.isArray(value) ? value : Object.values(value ?? {})
const windowsPath = path => resolve(path).toLowerCase()

export function findRole(roster, role, settings) {
  const groups = rows(roster.rooms).filter(room => room.name === settings.group)
  if (groups.length !== 1 || !ROLE_NAMES.has(role)) return null
  const members = new Set(groups[0].members.map(member => typeof member === 'string' ? member : member.botId))
  const matches = rows(roster.bots).filter(bot => bot.name === role && members.has(bot.id) &&
    typeof bot.workDir === 'string' && windowsPath(bot.workDir) === windowsPath(settings.vault))
  return matches.length === 1 ? matches[0] : null
}

function sameSecret(expected, provided) {
  if (typeof provided !== 'string' || provided.length !== expected.length) return false
  const received = Buffer.from(provided)
  const original = Buffer.from(expected)
  return received.length === original.length && timingSafeEqual(received, original)
}

function respond(res, status, body) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' })
  res.end(JSON.stringify(body))
}

async function payload(req) {
  const chunks = []
  let bytes = 0
  for await (const chunk of req) {
    bytes += chunk.length
    if (bytes > 1024) return null
    chunks.push(chunk)
  }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')) } catch { return null }
}

async function taskPrompt(task, settings) {
  const file = join(settings.vault, '00-Inbox', '一人公司工作台', '任务', task.id, '任务.md')
  if (windowsPath(await realpath(file)) !== windowsPath(file)) throw new Error('任务路径不匹配')
  const edits = task.editing ? [
    '素材名称：' + task.editing.name,
    '对应文案：' + (task.editing.script || '未关联，请按原片与备注核对'),
    '开始时间（北京时间）：' + task.editing.timing + ' · ' + task.editing.runAt,
    '剪辑模板：' + task.editing.template,
    ...(task.editing.templateGuide ? ['模板说明：' + task.editing.templateGuide] : []),
    '额外要求：' + (task.editing.remarks || '无'),
    '接收原片（均已保存到电脑）：',
    ...task.editInputPaths.filter(path => /\.(mp4|mov)$/i.test(path)).map(path => '- ' + path),
    '成片回传目录：' + task.deliveryFolder,
  ] : []
  return [
    '一人公司工作台任务交接。指定岗位：' + task.role,
    '任务编号：' + task.id,
    '任务卡：' + file,
    ...edits,
    '先读任务卡及规则快照，按任务卡范围执行，把真实结果、交付文件路径和未完成项写入同目录的回执.md。',
    '只处理这张任务卡，使用学员 DS 知识库。如要求与岗位旧说明冲突，采用本次用户交办的范围和权限。工作台：' + settings.desktop + '/#tasks',
  ].join('\n')
}

function nativeApi(ctx) {
  let cookie = ''
  return async (endpoint, payload) => {
    const base = `${ctx.webServer.protocol}//127.0.0.1:${ctx.webServer.port}`
    if (!cookie) {
      const auth = await fetch(ctx.connection.authenticatedUrl(base + '/'), {
        redirect: 'manual', signal: AbortSignal.timeout(6000),
      })
      const header = auth.headers.getSetCookie()[0]
      await auth.body?.cancel()
      if (auth.status !== 303 || !header) throw new Error('DSH 认证尚未就绪')
      cookie = header.split(';', 1)[0]
    }
    const response = await fetch(base + '/api/bot', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(35000),
      headers: { Cookie: cookie, Origin: base, 'Content-Type': 'application/json' },
      body: JSON.stringify({endpoint, payload}),
    })
    if (!response.ok) {
      if (response.status === 401) cookie = ''
      await response.body?.cancel()
      throw new Error('DS Bot 接口未接受请求')
    }
    return response.json()
  }
}

export async function apply(ctx) {
  const settings = await readSettings()
  const secret = (await readFile(settings.keyFile, 'utf8')).trim()
  if (!/^[0-9a-f]{64}$/.test(secret)) throw new Error('学员交接密钥无效')
  ctx.effect(() => {
    const call = nativeApi(ctx)
    const server = createServer(async (req, res) => {
      if (req.headers.host !== settings.host || req.headers.origin || !sameSecret(secret, req.headers['x-workbench-key'])) {
        return respond(res, 403, {error:'仅接受本机学员工作台'})
      }
      if (req.method === 'GET' && req.url === '/health') return respond(res, 200, {app:name})
      if (req.method === 'GET' && req.url === '/editor-ready') {
        try {
          const result = await call('state', {})
          const connected = Boolean(result.ok === true && findRole(result.value, '剪辑专员', settings))
          return respond(res, 200, {app:name, editorConnected:connected})
        } catch {
          return respond(res, 503, {app:name, editorConnected:false})
        }
      }
      if (req.method !== 'POST' || req.url !== '/dispatch') return respond(res, 404, {error:'入口不存在'})
      let handing = false
      try {
        const input = await payload(req)
        if (typeof input?.id !== 'string' || !/^WA-\d{8}-[0-9a-f]{8}$/.test(input.id)) {
          return respond(res, 400, {error:'任务编号无效'})
        }
        const response = await fetch(settings.desktop + '/api/tasks?paths=library', {signal:AbortSignal.timeout(5000)})
        if (!response.ok) return respond(res, 503, {error:'工作台任务列表无法读取'})
        const task = (await response.json()).find(task => task.id === input.id)
        if (!task || task.status !== '待交接' || !ROLE_NAMES.has(task.role)) {
          return respond(res, 409, {error:'该任务不处于可发送状态'})
        }
        if (task.editing && Date.parse(task.editing.runAt) > Date.now()) {
          return respond(res, 409, {error:'未到预约剪辑时间'})
        }
        const result = await call('state', {})
        const bot = result.ok === true && findRole(result.value, task.role, settings)
        if (!bot) return respond(res, 409, {error:'未在学员工作群确认同名岗位及 DS 知识库'})
        const text = await taskPrompt(task, settings)
        handing = true
        const reply = await call('send', {sessionId:bot.id, text})
        if (reply.ok !== true || reply.value !== true) return respond(res, 502, {uncertain:true,error:'DS Bot 未确认收到，请先查看对应岗位对话'})
        return respond(res, 200, {accepted:true, role:task.role})
      } catch {
        return respond(res, 502, {uncertain:handing,error:handing ?
          '发送结果待核对，请先查看对应岗位对话' : 'DS Bot 原生连接暂时不可用'})
      }
    })
    server.requestTimeout = 45000
    server.listen(settings.port, '127.0.0.1')
    server.on('error', () => ctx.logger(name).warn('学员交接服务无法监听配置中的本机端口'))
    return () => server.close()
  }, '学员工作台交接')
}
