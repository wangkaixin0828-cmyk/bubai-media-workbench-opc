import Schema from '@deepseek-ai/schemastery'
import { request } from 'node:http'
import { pipeline } from 'node:stream/promises'
import { createSidecar, supportedPlatform } from './sidecar.js'
import { rememberWorkspace, restoreWorkspace, selectWorkspace } from './workspace.js'

export const name = 'dsh-bubai-media-workbench'
export const inject = ['webServer', 'connection']
export const Config = Schema.object({ root: Schema.string().required() })

export const basePath = '/bubai-media-workbench'
const setupPath = basePath + '/_setup'
const loopback = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
const responseHeaders = [
  'accept-ranges', 'cache-control', 'content-disposition', 'content-length', 'content-range',
  'content-security-policy', 'content-type', 'referrer-policy', 'x-content-type-options', 'x-frame-options',
]

function reply(res, status, body) {
  res.writeHead(status, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Content-Type-Options': 'nosniff',
  })
  res.end(JSON.stringify(body))
}

function trusted(ctx, req, peer) {
  if (!loopback.has(req.socket?.remoteAddress)) return false
  const site = req.headers['sec-fetch-site']
  if (site && site !== 'same-origin' && site !== 'none') return false
  if (req.method === 'POST') {
    const origin = `${ctx.webServer.protocol}//${req.headers.host}`
    if (req.headers.origin !== origin || site === 'none') return false
  }
  if (peer) return true
  const connection = ctx.connection
  return typeof connection.requestRejection === 'function'
    && connection.requestRejection({
      headers: req.headers, url: req.url, method: req.method, socket: req.socket,
    }) === undefined
}

async function setupInput(req) {
  if (req.headers['x-bubai-setup'] !== '1'
    || !/^application\/json(?:;|$)/i.test(req.headers['content-type'] ?? '')) {
    return null
  }
  const chunks = []
  let bytes = 0
  for await (const part of req) {
    bytes += part.length
    if (bytes > 16_384) return null
    chunks.push(part)
  }
  try {
    const body = JSON.parse(Buffer.concat(chunks).toString('utf8'))
    return typeof body?.folder === 'string' && typeof body?.seedDemo === 'boolean' ? body : null
  } catch {
    return null
  }
}

function proxy(req, res, target, { port, key }) {
  const origin = `http://127.0.0.1:${port}`
  const headers = { 'X-Bubai-Workbench-Proxy-Key': key }
  if (req.method === 'POST') headers.Origin = origin
  for (const name of ['content-type', 'content-length', 'range', 'x-workbench-token']) {
    if (req.headers[name] !== undefined) headers[name] = req.headers[name]
  }
  return new Promise((resolve, reject) => {
    const upstream = request({
      hostname: '127.0.0.1', port, method: req.method, path: target, headers,
    }, response => {
      const headers = Object.fromEntries(responseHeaders
        .filter(name => response.headers[name] !== undefined)
        .map(name => [name, response.headers[name]]))
      res.writeHead(response.statusCode, headers)
      pipeline(response, res).then(resolve, reject)
    })
    upstream.on('error', reject)
    upstream.setTimeout(180_000, () => upstream.destroy(new Error('工作台请求超时。')))
    res.on('close', () => {
      if (!res.writableFinished) upstream.destroy()
    })
    if (req.method === 'POST') req.pipe(upstream)
    else upstream.end()
  })
}

export function apply(ctx, config) {
  const sidecar = createSidecar()
  let choosing = false
  ctx.effect(() => {
    const unregister = ctx.webServer.register({
      kind: 'prefix',
      path: basePath,
      auth: 'required',
      async handler(req, res, peer) {
        try {
          if (!trusted(ctx, req, peer)) return reply(res, 403, { error: '请在本机 DSH Desktop 打开工作台。' })
          if (req.method !== 'GET' && req.method !== 'POST') {
            return reply(res, 405, { error: '请求方式不受支持。' })
          }
          const url = new URL(req.url, 'http://127.0.0.1')
          if (url.pathname === basePath && req.method === 'GET') {
            res.writeHead(307, { Location: basePath + '/', 'Cache-Control': 'no-store' })
            return res.end()
          }
          if (!supportedPlatform) return reply(res, 503, { error: '此版本适用于 Windows 64 位（x64）。' })
          if (url.pathname === setupPath && req.method === 'POST') {
            if (choosing) return reply(res, 409, { error: '正在设置资料位置。' })
            choosing = true
            try {
              const body = await setupInput(req)
              if (!body) return reply(res, 400, { error: '未收到有效的资料文件夹。' })
              if (await restoreWorkspace(config.root)) {
                return reply(res, 409, { error: '已设置资料文件夹，请刷新工作台。' })
              }
              const workspace = await selectWorkspace(body.folder, body.seedDemo)
              await sidecar.start(workspace.path)
              await rememberWorkspace(config.root, workspace.folder)
              return reply(res, 200, { configured: true })
            } finally {
              choosing = false
            }
          }
          const workspace = await restoreWorkspace(config.root)
          if (!workspace) {
            return url.pathname === setupPath
              ? reply(res, 200, { configured: false })
              : reply(res, 409, { error: '请先在工作台里选择资料文件夹。' })
          }
          const backend = await sidecar.start(workspace.path)
          if (url.pathname === setupPath) return reply(res, 200, { configured: true })
          const target = url.pathname.slice(basePath.length)
          if (!['/', '/app.js', '/styles.css'].includes(target) && !target.startsWith('/api/')) {
            return reply(res, 404, { error: '页面不存在。' })
          }
          await proxy(req, res, target + url.search, backend)
        } catch (error) {
          if (res.destroyed) return
          if (res.headersSent) return res.destroy()
          const message = error.code
            ? '工作台暂时无法访问资料，请检查文件夹权限后重试。'
            : error.message
          reply(res, 503, { error: message || '工作台暂时无法启动。' })
        }
      },
    })
    return () => {
      unregister()
      sidecar.stop()
    }
  }, '不白自媒体工作台')
}
