import Schema from '@deepseek-ai/schemastery'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { request } from 'node:http'
import { Transform } from 'node:stream'
import { pipeline } from 'node:stream/promises'
import { createSidecar, supportedPlatform } from './sidecar.js'
import { rememberWorkspace, restoreWorkspace, selectWorkspace } from './workspace.js'

export const name = 'dsh-bubai-media-workbench'
export const inject = ['webServer', 'connection']
export const Config = Schema.object({ root: Schema.string().required() })

export const basePath = '/bubai-media-workbench'
const setupPath = basePath + '/_setup'
const loopback = new Set(['127.0.0.1', '::1', '::ffff:127.0.0.1'])
const maxJsonBytes = 4_000_000
const maxUploadBytes = 16 * 1024 ** 3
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
    const supplied = req.headers.origin
    if (site === 'none' || (supplied !== undefined && supplied !== origin)) return false
    // Desktop's custom scheme can omit Origin. The route still requires an
    // authenticated request and a server-issued CSRF token for every write.
    if (supplied === undefined && !req.headers['x-bubai-setup'] && !req.headers['x-workbench-token']) return false
  }
  if (peer) return true
  const connection = ctx.connection
  return typeof connection.requestRejection === 'function'
    && connection.requestRejection({
      headers: req.headers, url: req.url, method: req.method, socket: req.socket,
    }) === undefined
}

const isJson = req => /^application\/json(?:;|$)/i.test(req.headers['content-type'] ?? '')

async function readBody(req, limit) {
  const chunks = []
  let bytes = 0
  for await (const part of req) {
    bytes += part.length
    if (bytes > limit) return null
    chunks.push(part)
  }
  return Buffer.concat(chunks)
}

async function setupInput(req, token) {
  const supplied = req.headers['x-bubai-setup']
  if (!/^[0-9a-f]{64}$/.test(supplied ?? '') || !isJson(req)) return null
  if (!timingSafeEqual(Buffer.from(supplied, 'hex'), token)) return null
  const body = await readBody(req, 16_384)
  if (!body?.length) return null
  try {
    const data = JSON.parse(body.toString('utf8'))
    return typeof data?.folder === 'string' && typeof data?.seedDemo === 'boolean' ? data : null
  } catch {
    return null
  }
}

function uploadBody(expected) {
  let received = 0
  return new Transform({
    transform(chunk, encoding, done) {
      received += chunk.length
      if (received > expected) return done(new Error('上传的素材与声明大小不符。'))
      done(null, chunk)
    },
    flush(done) {
      done(received === expected ? null : new Error('上传的素材不完整。'))
    },
  })
}

async function proxy(req, res, target, { port, key }) {
  const origin = `http://127.0.0.1:${port}`
  const headers = { 'X-Bubai-Workbench-Proxy-Key': key }
  if (req.method === 'POST') headers.Origin = origin
  for (const name of ['content-type', 'content-length', 'range', 'x-workbench-token']) {
    if (req.headers[name] !== undefined) headers[name] = req.headers[name]
  }
  let body, expectedUploadBytes
  if (req.method === 'POST' && headers['content-length'] === undefined) {
    // The Desktop relay can forward a Fetch body as a chunked stream.
    if (isJson(req)) {
      body = await readBody(req, maxJsonBytes)
      if (!body?.length) return reply(res, 400, { error: '请求大小无效。' })
      headers['content-length'] = String(body.length)
    } else {
      const size = req.headers['x-bubai-upload-size']
      if (!target.startsWith('/api/editing/upload?') || !/^\d+$/.test(size ?? '')
        || Number(size) < 24 || Number(size) > maxUploadBytes) {
        return reply(res, 411, { error: '未收到素材大小，请重新选择文件。' })
      }
      expectedUploadBytes = Number(size)
      headers['content-length'] = String(expectedUploadBytes)
    }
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
    if (body) upstream.end(body)
    else if (expectedUploadBytes) pipeline(req, uploadBody(expectedUploadBytes), upstream).catch(reject)
    else if (req.method === 'POST') req.pipe(upstream)
    else upstream.end()
  })
}

export function apply(ctx, config) {
  const sidecar = createSidecar()
  const setupToken = randomBytes(32)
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
              const body = await setupInput(req, setupToken)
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
              ? reply(res, 200, { configured: false, setupToken: setupToken.toString('hex') })
              : reply(res, 409, { error: '请先在工作台里选择资料文件夹。' })
          }
          const backend = await sidecar.start(workspace.path)
          if (url.pathname === setupPath) return reply(res, 200, { configured: true })
          const target = url.pathname.slice(basePath.length)
          if (!['/', '/app.js', '/styles.css'].includes(target)
            && !target.startsWith('/api/')
            && !/^\/editing-previews\/0[1-6]\.jpg$/.test(target)) {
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
