import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.js'

const MAX_EVENTS = 4000
const ACTIVE = new Set(['created', 'running', 'finalizing'])
const SYNC_EVENT_TYPES = new Set([
  'stage',
  'chunk',
  'model_call',
  'model_switch',
  'sandbox',
  'job_status',
  'benchmark',
  'error',
])
const IMMEDIATE_REFETCH_STAGES = new Set([2, 3, 4, 8, 9, 10])

/**
 * Immutably merge an incoming SSE event into the current Job object so the header badge,
 * model/token meter, 10-stage pipeline cards, and chunk status badges update immediately
 * without waiting for the debounced GET /api/jobs/{id} round-trip.
 */
function applyEventToJob(prev, ev) {
  if (!prev || !ev || typeof ev !== 'object') return prev
  const type = String(ev.type || '').toLowerCase()
  const data = ev.data || {}

  if (type === 'stage') {
    const stageId = data.stage_id ?? ev.stage
    if (stageId == null || !Array.isArray(prev.stages)) return prev
    let changed = false
    const stages = prev.stages.map((s) => {
      if (s.id !== stageId) return s
      changed = true
      return {
        ...s,
        status: data.status || s.status,
        detail: data.detail || s.detail,
      }
    })
    return changed ? { ...prev, stages } : prev
  }

  if (type === 'job_status') {
    if (!data.status || prev.status === data.status) return prev
    return { ...prev, status: data.status }
  }

  if (type === 'model_call') {
    const usage = prev.model_usage || {
      current_model: null,
      total_tokens: 0,
      total_cost_usd: 0,
      per_model: {},
      switch_events: [],
      calls: [],
    }
    const existingCalls = Array.isArray(usage.calls) ? usage.calls : []
    // Deduplicate by call_id so replay + GET never double-counts tokens/cost.
    if (data.call_id && existingCalls.some((c) => c.call_id === data.call_id)) {
      return prev
    }
    const model = data.model || usage.current_model
    const addTokens = Number(data.total_tokens || 0)
    const addPrompt = Number(data.prompt_tokens || 0)
    const addCand = Number(data.candidates_tokens || 0)
    const addCost = Number(data.cost_usd || 0)
    const addLatency = Number(data.latency_ms || 0)
    const prevPm = (usage.per_model && model && usage.per_model[model]) || {
      calls: 0,
      failures: 0,
      prompt_tokens: 0,
      candidates_tokens: 0,
      total_tokens: 0,
      cost_usd: 0,
      latency_ms_total: 0,
    }
    const nextPm = model
      ? {
          ...(usage.per_model || {}),
          [model]: {
            ...prevPm,
            calls: prevPm.calls + 1,
            failures: prevPm.failures + (data.ok === false ? 1 : 0),
            prompt_tokens: prevPm.prompt_tokens + addPrompt,
            candidates_tokens: prevPm.candidates_tokens + addCand,
            total_tokens: prevPm.total_tokens + addTokens,
            cost_usd: Number((prevPm.cost_usd + addCost).toFixed(6)),
            latency_ms_total: prevPm.latency_ms_total + addLatency,
          },
        }
      : usage.per_model || {}

    return {
      ...prev,
      model_usage: {
        ...usage,
        current_model: model || usage.current_model,
        total_tokens: Number(usage.total_tokens || 0) + addTokens,
        total_cost_usd: Number((Number(usage.total_cost_usd || 0) + addCost).toFixed(6)),
        per_model: nextPm,
        calls: [...existingCalls, data],
      },
    }
  }

  if (type === 'model_switch') {
    const usage = prev.model_usage || {
      current_model: null,
      total_tokens: 0,
      total_cost_usd: 0,
      per_model: {},
      switch_events: [],
      calls: [],
    }
    const existingSwitches = Array.isArray(usage.switch_events) ? usage.switch_events : []
    const already = existingSwitches.some(
      (s) => s.timestamp === data.timestamp && s.from_model === data.from_model && s.to_model === data.to_model,
    )
    return {
      ...prev,
      model_usage: {
        ...usage,
        current_model: data.to_model || usage.current_model,
        switch_events: already ? existingSwitches : [...existingSwitches, data],
      },
    }
  }

  if (type === 'chunk') {
    if (!data.chunk_id || !Array.isArray(prev.chunks)) return prev
    let changed = false
    const chunks = prev.chunks.map((c) => {
      if (c.id !== data.chunk_id) return c
      changed = true
      const nextReview =
        data.decision != null
          ? { ...(c.review || {}), decision: data.decision, decided_at: ev.ts || c.review?.decided_at }
          : c.review
      const nextStatus = data.decision || data.status || c.status
      return {
        ...c,
        status: nextStatus,
        review: nextReview,
        model_used: data.model_used !== undefined ? data.model_used : c.model_used,
        confidence_score: data.confidence_score !== undefined ? data.confidence_score : c.confidence_score,
        needs_human_review_reasons: Array.isArray(data.reasons) ? data.reasons : c.needs_human_review_reasons,
      }
    })
    return changed ? { ...prev, chunks } : prev
  }

  if (type === 'error') {
    if (!data?.code) return prev
    const nextStatus = data.code === 'ALL_MODELS_EXHAUSTED' ? 'paused' : 'failed'
    return {
      ...prev,
      status: nextStatus,
      error: data,
    }
  }

  return prev
}

/**
 * Safely merge a fetched Job payload with existing state for the same job ID,
 * ensuring a lighter/earlier payload never overwrites non-empty chunks, graph nodes,
 * or topological build order with undefined or [].
 */
function mergeJobPayload(prev, incoming) {
  if (!incoming) return prev
  if (!prev || prev.id !== incoming.id) return incoming

  const next = { ...prev, ...incoming }

  if ((!Array.isArray(incoming.chunks) || incoming.chunks.length === 0) && Array.isArray(prev.chunks) && prev.chunks.length > 0) {
    next.chunks = prev.chunks
  }

  const prevNodes = prev.graph?.nodes
  const incNodes = incoming.graph?.nodes
  if ((!Array.isArray(incNodes) || incNodes.length === 0) && Array.isArray(prevNodes) && prevNodes.length > 0) {
    next.graph = prev.graph
  } else if (incoming.graph && prev.graph) {
    const prevOrder = prev.graph.topological_order
    const incOrder = incoming.graph.topological_order
    if ((!Array.isArray(incOrder) || incOrder.length === 0) && Array.isArray(prevOrder) && prevOrder.length > 0) {
      next.graph = { ...incoming.graph, topological_order: prevOrder }
    }
  }

  const prevMods = prev.analysis?.modules
  const incMods = incoming.analysis?.modules
  if ((!Array.isArray(incMods) || incMods.length === 0) && Array.isArray(prevMods) && prevMods.length > 0) {
    next.analysis = prev.analysis
  }

  return next
}

/**
 * Loads a job, streams its SSE events, merges live updates immediately into React state,
 * and keeps the full job snapshot (including AST graph, chunks, integration, and report)
 * synchronized via debounced/throttled GET /api/jobs/{id}.
 */
export function useJob(jobId) {
  const [job, setJobState] = useState(null)
  const [events, setEvents] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [connected, setConnected] = useState(false)
  const [lastSwitch, setLastSwitch] = useState(null)

  const lastSeq = useRef(0)
  const seen = useRef(new Set())
  const esRef = useRef(null)
  const reconnectTimer = useRef(null)
  const refetchTimer = useRef(null)
  const fetchAbortRef = useRef(null)
  const lastFetchAt = useRef(0)
  const currentId = useRef(jobId)
  const reqCounter = useRef(0)
  const appliedReq = useRef(0)

  const fetchJob = useCallback(async () => {
    const id = currentId.current
    if (!id) return
    if (fetchAbortRef.current) {
      fetchAbortRef.current.abort()
    }
    const controller = new AbortController()
    fetchAbortRef.current = controller
    const my = ++reqCounter.current
    lastFetchAt.current = Date.now()
    try {
      const j = await api.getJob(id, { signal: controller.signal })
      if (currentId.current === id && my >= appliedReq.current) {
        appliedReq.current = my
        setJobState((prev) => mergeJobPayload(prev, j))
        setError(null)
      }
    } catch (e) {
      if (e?.name === 'AbortError') return
      if (currentId.current === id) setError(e)
    } finally {
      if (fetchAbortRef.current === controller) {
        fetchAbortRef.current = null
      }
    }
  }, [])

  const scheduleRefetch = useCallback(
    (immediate = false) => {
      if (immediate) {
        if (refetchTimer.current) {
          clearTimeout(refetchTimer.current)
          refetchTimer.current = null
        }
        fetchJob()
        return
      }
      // Leading throttle + trailing debounce: never starve refetches during rapid SSE bursts.
      const elapsed = Date.now() - lastFetchAt.current
      if (elapsed >= 500) {
        if (refetchTimer.current) {
          clearTimeout(refetchTimer.current)
          refetchTimer.current = null
        }
        fetchJob()
        return
      }
      if (refetchTimer.current) clearTimeout(refetchTimer.current)
      refetchTimer.current = setTimeout(() => {
        refetchTimer.current = null
        fetchJob()
      }, 250)
    },
    [fetchJob],
  )

  /** Apply a Job returned by a mutation endpoint immediately. */
  const setJob = useCallback((j) => {
    if (!j) return
    currentId.current = j.id
    appliedReq.current = ++reqCounter.current
    setJobState((prev) => mergeJobPayload(prev, j))
  }, [])

  /** Patch a single chunk returned by rerun/review endpoints. */
  const patchChunk = useCallback((chunk) => {
    if (!chunk) return
    appliedReq.current = ++reqCounter.current
    setJobState((prev) => {
      if (!prev) return prev
      return { ...prev, chunks: (prev.chunks || []).map((c) => (c.id === chunk.id ? chunk : c)) }
    })
  }, [])

  // Reset + initial load when the job id changes.
  useEffect(() => {
    currentId.current = jobId
    lastSeq.current = 0
    seen.current = new Set()
    appliedReq.current = 0
    lastFetchAt.current = 0
    if (fetchAbortRef.current) {
      fetchAbortRef.current.abort()
      fetchAbortRef.current = null
    }
    setEvents([])
    setError(null)
    setLastSwitch(null)
    setJobState((prev) => (prev?.id === jobId ? prev : null))
    if (!jobId) {
      return
    }
    setLoading(true)
    fetchJob().finally(() => setLoading(false))
  }, [jobId, fetchJob])

  // SSE stream with manual reconnect (so we can resume from lastSeq).
  useEffect(() => {
    if (!jobId) return undefined
    let closed = false
    let attempt = 0

    const connect = () => {
      if (closed) return
      const es = new EventSource(api.eventsUrl(jobId, lastSeq.current))
      esRef.current = es
      es.onopen = () => {
        attempt = 0
        setConnected(true)
        fetchJob()
      }
      es.onmessage = (msg) => {
        let ev
        try {
          ev = JSON.parse(msg.data)
        } catch {
          return
        }
        if (!ev || typeof ev !== 'object') return
        if (typeof ev.seq === 'number') {
          if (seen.current.has(ev.seq)) return
          seen.current.add(ev.seq)
          if (ev.seq > lastSeq.current) lastSeq.current = ev.seq
        }

        setEvents((prev) => {
          const next = prev.length >= MAX_EVENTS ? prev.slice(prev.length - MAX_EVENTS + 1) : prev.slice()
          next.push(ev)
          return next
        })

        // 1. Immediately merge structured event keys into job state for instant UI updates.
        setJobState((prev) => applyEventToJob(prev, ev))

        const evType = String(ev.type || '').toLowerCase()
        if (evType === 'model_switch') {
          const t = Date.parse(ev.ts)
          if (Number.isNaN(t) || Date.now() - t < 15000) setLastSwitch({ ev, at: Date.now() })
        }

        // 2. Refresh full job snapshot (graph, chunks, integration, report) via throttled/debounced GET.
        if (SYNC_EVENT_TYPES.has(evType)) {
          const isTerminalChunk =
            evType === 'chunk' &&
            (ev.data?.status === 'verified' ||
              ev.data?.status === 'needs_human_review' ||
              ev.data?.status === 'failed')
          const isMilestone =
            evType === 'job_status' ||
            evType === 'error' ||
            evType === 'benchmark' ||
            isTerminalChunk ||
            (evType === 'stage' &&
              IMMEDIATE_REFETCH_STAGES.has(ev.data?.stage_id ?? ev.stage) &&
              ev.data?.status !== 'running')
          scheduleRefetch(isMilestone)
        }
      }
      es.onerror = () => {
        setConnected(false)
        es.close()
        if (closed) return
        // Refresh full job state whenever the SSE stream closes or errors.
        fetchJob()
        attempt += 1
        const delay = Math.min(10000, 1000 * Math.pow(1.6, attempt))
        reconnectTimer.current = setTimeout(() => {
          fetchJob()
          connect()
        }, delay)
      }
    }
    connect()

    return () => {
      closed = true
      setConnected(false)
      if (esRef.current) esRef.current.close()
      if (reconnectTimer.current) clearTimeout(reconnectTimer.current)
      if (refetchTimer.current) clearTimeout(refetchTimer.current)
    }
  }, [jobId, fetchJob, scheduleRefetch])

  // Safety-net polling while the job (or its benchmark) is actively running,
  // OR if SSE reported awaiting_review/completed before chunks/graph were hydrated via GET.
  const status = job?.status
  const benchRunning = job?.benchmark?.status === 'running'
  const needsHydration = Boolean(
    job &&
      (status === 'awaiting_review' || status === 'completed' || status === 'finalizing') &&
      (!(job.chunks && job.chunks.length > 0) || !(job.graph?.nodes && job.graph.nodes.length > 0)),
  )
  useEffect(() => {
    if (!jobId) return undefined
    if (needsHydration) {
      fetchJob()
      const t = setInterval(fetchJob, 1200)
      return () => clearInterval(t)
    }
    if (!ACTIVE.has(status) && !benchRunning) return undefined
    const t = setInterval(fetchJob, 3000)
    return () => clearInterval(t)
  }, [jobId, status, benchRunning, needsHydration, fetchJob])

  return { job, events, loading, error, connected, lastSwitch, refresh: fetchJob, setJob, patchChunk }
}
