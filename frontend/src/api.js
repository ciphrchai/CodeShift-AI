// Thin fetch helpers for the CodeShift AI backend (see docs/API_CONTRACT.md).
// All requests go through the Vite proxy at /api -> http://localhost:8000.

export class ApiError extends Error {
  constructor(status, code, message, detail) {
    super(message || code || `HTTP ${status}`)
    this.status = status
    this.code = code
    this.detail = detail
  }
  get offline() {
    return this.code === 'OFFLINE'
  }
}

async function request(path, { method = 'GET', body, form, signal, timeoutMs = 20000 } = {}) {
  const controller = new AbortController()
  const onExternalAbort = () => controller.abort()
  if (signal) {
    if (signal.aborted) controller.abort()
    else signal.addEventListener('abort', onExternalAbort, { once: true })
  }
  const timer = timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null
  const init = { method, signal: controller.signal, headers: {}, cache: 'no-store' }
  if (form) {
    init.body = form
  } else if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(path, init)
  } catch (e) {
    if (e?.name === 'AbortError') {
      if (signal?.aborted) throw e
      throw new ApiError(408, 'TIMEOUT', `Request timed out after ${Math.round(timeoutMs / 1000)}s — please retry.`)
    }
    throw new ApiError(0, 'OFFLINE', 'Backend offline — cannot reach http://localhost:8000')
  } finally {
    if (timer) clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', onExternalAbort)
  }
  const ct = res.headers.get('content-type') || ''
  const isJson = ct.includes('application/json')
  let payload = null
  if (isJson) {
    try { payload = await res.json() } catch { payload = null }
  } else {
    try { payload = await res.text() } catch { payload = null }
  }
  if (!res.ok) {
    // The Vite proxy answers 500/502/504 with a non-JSON body when the backend is down.
    if (!isJson && [500, 502, 503, 504].includes(res.status)) {
      throw new ApiError(res.status, 'OFFLINE', 'Backend offline — cannot reach http://localhost:8000')
    }
    const d = payload && typeof payload === 'object' ? payload.detail : null
    let code = 'HTTP_' + res.status
    let message = typeof payload === 'string' && payload ? payload.slice(0, 300) : `Request failed (${res.status})`
    if (d && typeof d === 'object' && !Array.isArray(d)) {
      code = d.code || code
      message = d.message || message
    } else if (typeof d === 'string') {
      message = d
    } else if (Array.isArray(d)) {
      // FastAPI request validation errors
      code = 'VALIDATION_ERROR'
      message = d.map((x) => `${(x.loc || []).join('.')}: ${x.msg}`).join('; ')
    }
    throw new ApiError(res.status, code, message, d)
  }
  return payload
}

export const api = {
  health: (opts) => request('/api/health', opts),
  config: (opts) => request('/api/config', opts),
  routerStatus: (opts) => request('/api/router/status', opts),
  listJobs: (opts) => request('/api/jobs', opts),
  getJob: (id, opts) => request(`/api/jobs/${encodeURIComponent(id)}`, opts),

  createDemoJob: (sampleId, target, settings) =>
    request('/api/jobs/demo', { method: 'POST', body: { sample_id: sampleId, target, settings }, timeoutMs: 120000 }),

  uploadJob: (files, target, settings) => {
    const form = new FormData()
    for (const f of files) form.append('files', f, f.name)
    form.append('target', target)
    form.append('settings', JSON.stringify(settings))
    return request('/api/jobs/upload', { method: 'POST', form, timeoutMs: 120000 })
  },

  resume: (id) => request(`/api/jobs/${encodeURIComponent(id)}/resume`, { method: 'POST', timeoutMs: 120000 }),

  rerunChunk: (id, chunkId, { modernized_code = null, unit_tests = null } = {}) =>
    request(`/api/jobs/${encodeURIComponent(id)}/chunks/${encodeURIComponent(chunkId)}/rerun`, {
      method: 'POST',
      body: { modernized_code, unit_tests },
      timeoutMs: 120000,
    }),

  reviewChunk: (id, chunkId, decision, note = '') =>
    request(`/api/jobs/${encodeURIComponent(id)}/chunks/${encodeURIComponent(chunkId)}/review`, {
      method: 'POST',
      body: { decision, note },
      timeoutMs: 20000,
    }),

  acceptAll: (id, includeFlagged = false) =>
    request(`/api/jobs/${encodeURIComponent(id)}/review/accept-all`, {
      method: 'POST',
      body: { include_flagged: includeFlagged },
      timeoutMs: 20000,
    }),

  finalize: (id) => request(`/api/jobs/${encodeURIComponent(id)}/finalize`, { method: 'POST', timeoutMs: 120000 }),
  benchmark: (id) => request(`/api/jobs/${encodeURIComponent(id)}/benchmark`, { method: 'POST', timeoutMs: 120000 }),

  eventsUrl: (id, since = 0) => `/api/jobs/${encodeURIComponent(id)}/events?since=${since}`,
  reportMdUrl: (id) => `/api/jobs/${encodeURIComponent(id)}/report.md`,
  reportJsonUrl: (id) => `/api/jobs/${encodeURIComponent(id)}/report.json`,
  zipUrl: (id) => `/api/jobs/${encodeURIComponent(id)}/download.zip`,
}
