import React, { useEffect, useMemo, useRef, useState } from 'react'
import ReactFlow, {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  useReactFlow,
} from 'reactflow'
import 'reactflow/dist/style.css'
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Circle,
  FileText,
  GitBranch,
  ListChecks,
  Loader2,
  RefreshCw,
  Scale,
  Shuffle,
  Terminal,
  Workflow,
  XCircle,
} from 'lucide-react'
import { cx, fmtTime, shortModel } from '../lib/format.js'
import { CHUNK_STYLES, LAYER_ORDER, STAGE_STYLES } from '../lib/status.js'
import { Banner, Empty, SectionTitle, Tabs } from '../components/ui.jsx'

function StageIcon({ status }) {
  switch (status) {
    case 'passed':
      return <CheckCircle2 strokeWidth={1.5} className="h-4 w-4 text-[#065F46] shrink-0" />
    case 'running':
      return <Loader2 strokeWidth={1.5} className="h-4 w-4 text-[#92400E] animate-spin shrink-0" />
    case 'retrying':
      return <RefreshCw strokeWidth={1.5} className="h-4 w-4 text-[#92400E] animate-spin shrink-0" />
    case 'flagged':
      return <AlertTriangle strokeWidth={1.5} className="h-4 w-4 text-[#92400E] shrink-0" />
    case 'failed':
      return <XCircle strokeWidth={1.5} className="h-4 w-4 text-[#991B1B] shrink-0" />
    default:
      return <Circle strokeWidth={1.5} className="h-3.5 w-3.5 text-[#9CA3AF] shrink-0" />
  }
}

function ModuleNode({ data }) {
  const chunkStyle = CHUNK_STYLES[data.status] || CHUNK_STYLES.pending
  return (
    <div
      onClick={() => data.onSelect?.(data.chunk_id)}
      className="w-[215px] rounded-lg border border-[#111827] bg-white px-3 py-2.5 transition-colors cursor-pointer hover:bg-[#F9FAFB]"
    >
      <Handle type="target" position={Position.Left} className="!bg-[#4B5563] !w-2 !h-2 !border-white" />
      <div className="flex items-center justify-between gap-2 mb-1">
        <span className="font-mono text-[11px] font-semibold text-[#111827] bg-[#F3F4F6] border border-[#E5E7EB] rounded px-1.5 py-0.5">
          #{String(data.order ?? 0).padStart(2, '0')}
        </span>
        <span className="font-mono text-[11px] text-[#6B7280]">{data.chunk_id || data.id}</span>
      </div>

      <div className="flex items-center gap-1.5 text-xs font-mono font-semibold text-[#111827] truncate" title={data.label}>
        <span className="h-2 w-2 rounded-full shrink-0" style={{ backgroundColor: chunkStyle.color }} />
        <span className="truncate">{data.label}</span>
        {data.is_entrypoint && (
          <span className="text-[10px] font-sans font-normal text-[#6B7280] shrink-0">(entry)</span>
        )}
      </div>

      <div className="mt-2 flex items-center justify-between gap-2">
        <span className="text-[11px] text-[#6B7280]">{data.symbols ?? 0} {data.symbols === 1 ? 'symbol' : 'symbols'}</span>
        <span className={cx('chip !text-[10px]', chunkStyle.cls)}>{chunkStyle.label}</span>
      </div>
      <Handle type="source" position={Position.Right} className="!bg-[#4B5563] !w-2 !h-2 !border-white" />
    </div>
  )
}

const nodeTypes = { moduleNode: ModuleNode }

function FlowViewportSync({ nodesKey }) {
  const { fitView } = useReactFlow()
  useEffect(() => {
    if (!nodesKey) return undefined
    const raf = requestAnimationFrame(() => {
      fitView({ padding: 0.22, duration: 150 })
    })
    const timer = setTimeout(() => {
      fitView({ padding: 0.22, duration: 150 })
    }, 180)
    return () => {
      cancelAnimationFrame(raf)
      clearTimeout(timer)
    }
  }, [nodesKey, fitView])
  return null
}

function computeLevels(nodes, edges) {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const incoming = new Map(nodes.map((n) => [n.id, []]))
  for (const e of edges || []) {
    if (byId.has(e.source) && byId.has(e.target) && e.source !== e.target) {
      incoming.get(e.target).push(e.source)
    }
  }
  const memo = new Map()
  const visiting = new Set()
  const levelOf = (id) => {
    if (memo.has(id)) return memo.get(id)
    if (visiting.has(id)) return 0
    visiting.add(id)
    const deps = incoming.get(id) || []
    let lvl = 0
    for (const d of deps) {
      lvl = Math.max(lvl, levelOf(d) + 1)
    }
    visiting.delete(id)
    memo.set(id, lvl)
    return lvl
  }
  const levels = new Map()
  for (const n of nodes) {
    levels.set(n.id, levelOf(n.id))
  }
  return levels
}

export default function PipelineView({ job, events, connected, onGoReview, onGoBenchmark, onGoReport, onOpenChunk }) {
  const [logFilter, setLogFilter] = useState('all')
  const [autoScroll, setAutoScroll] = useState(true)
  const logEndRef = useRef(null)

  const chunkById = useMemo(() => {
    const map = new Map()
    for (const c of job?.chunks || []) {
      map.set(c.id, c)
      if (c.module) map.set(c.module, c)
    }
    return map
  }, [job?.chunks])

  const stageGroups = useMemo(() => {
    const stages = job?.stages || []
    const byLayer = new Map()
    for (const layer of LAYER_ORDER) byLayer.set(layer, [])
    for (const s of stages) {
      const l = s.layer || 'Ingestion'
      if (!byLayer.has(l)) byLayer.set(l, [])
      byLayer.get(l).push(s)
    }
    return Array.from(byLayer.entries()).filter(([, list]) => list.length > 0)
  }, [job?.stages])

  const { rfNodes, rfEdges, orderedNodes } = useMemo(() => {
    const g = job?.graph
    if (!g?.nodes?.length) return { rfNodes: [], rfEdges: [], orderedNodes: [] }

    const sorted = [...g.nodes].sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
    const levels = computeLevels(sorted, g.edges || [])

    const buckets = new Map()
    for (const n of sorted) {
      const lvl = levels.get(n.id) ?? 0
      if (!buckets.has(lvl)) buckets.set(lvl, [])
      buckets.get(lvl).push(n)
    }

    const rfNodesList = []
    for (const [lvl, list] of buckets.entries()) {
      list.forEach((n, idx) => {
        const chunk = chunkById.get(n.chunk_id) || chunkById.get(n.id)
        rfNodesList.push({
          id: String(n.id),
          type: 'moduleNode',
          position: { x: Number(lvl) * 280 + 40, y: Number(idx) * 135 + 40 },
          style: { width: 220 },
          data: {
            ...n,
            status: chunk?.status || 'pending',
            onSelect: (cid) => cid && onOpenChunk?.(cid),
          },
        })
      })
    }

    const rfEdgesList = (g.edges || []).map((e, i) => ({
      id: `${e.source}->${e.target}-${i}`,
      source: e.source,
      target: e.target,
      animated: false,
      style: { stroke: '#9CA3AF', strokeWidth: 1.5 },
      markerEnd: { type: MarkerType.ArrowClosed, color: '#6B7280' },
      label: e.symbols?.length ? e.symbols.slice(0, 2).join(', ') + (e.symbols.length > 2 ? '…' : '') : undefined,
      labelStyle: { fill: '#4B5563', fontSize: 10, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace' },
      labelBgStyle: { fill: '#FFFFFF', fillOpacity: 0.95, stroke: '#E5E7EB', strokeWidth: 1 },
      labelBgPadding: [4, 2],
    }))

    return { rfNodes: rfNodesList, rfEdges: rfEdgesList, orderedNodes: sorted }
  }, [job?.graph, chunkById, onOpenChunk])

  const filteredEvents = useMemo(() => {
    const list = events || []
    if (logFilter === 'all') return list
    if (logFilter === 'sandbox') {
      return list.filter(
        (ev) => ev.type === 'sandbox' || /sandbox|pytest|node --test|test/i.test(ev.message || ''),
      )
    }
    if (logFilter === 'router') {
      return list.filter((ev) => ev.type === 'model_call' || ev.type === 'model_switch')
    }
    if (logFilter === 'errors') {
      return list.filter((ev) => ev.type === 'error' || ev.level === 'error' || ev.level === 'warn')
    }
    return list
  }, [events, logFilter])

  useEffect(() => {
    if (autoScroll && logEndRef.current) {
      logEndRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
    }
  }, [filteredEvents.length, autoScroll])

  if (!job) {
    return (
      <Empty icon={Workflow} title="No active modernization job">
        Load a demo or upload a repository on Upload &amp; Configure to watch the 10-stage pipeline and dependency graph live.
      </Empty>
    )
  }

  return (
    <div className="space-y-6">
      {job.status === 'awaiting_review' && (
        <Banner
          tone="amber"
          icon={ListChecks}
          title="Conversion & sandbox verification complete — awaiting human review"
          right={
            <button type="button" className="btn-primary text-xs shrink-0" onClick={onGoReview}>
              Open Chunk Review <ArrowRight strokeWidth={1.5} className="h-3.5 w-3.5" />
            </button>
          }
        >
          <p className="text-xs text-[#92400E] mt-0.5">
            Inspect diffs, source line mappings, and sandbox logs for all {job.chunks?.length || 0} chunks before assembling Stages 08–10.
          </p>
        </Banner>
      )}

      {job.status === 'completed' && (
        <Banner
          tone="emerald"
          icon={CheckCircle2}
          title="Modernization pipeline completed (Stages 01–10)"
          right={
            <div className="flex flex-wrap gap-2 shrink-0">
              <button type="button" className="btn-ghost text-xs" onClick={onGoBenchmark}>
                <Scale strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" /> Baseline &amp; Parity
              </button>
              <button type="button" className="btn-primary text-xs" onClick={onGoReport}>
                <FileText strokeWidth={1.5} className="h-3.5 w-3.5" /> Migration Report
              </button>
            </div>
          }
        >
          <p className="text-xs text-[#065F46] mt-0.5">
            Assembled repository, parity proof, and executive audit report are ready.
          </p>
        </Banner>
      )}

      {/* 10-Stage Horizontal Stepper */}
      <div className="card-pad">
        <SectionTitle
          icon={Workflow}
          title="10-Stage Modernization Pipeline"
          subtitle={`${job.source?.name || job.id} → ${job.target_label || job.target}`}
          right={
            <div className="flex items-center gap-1.5 text-xs text-[#6B7280] font-mono">
              <span className={cx('h-2 w-2 rounded-full', connected ? 'bg-[#065F46]' : 'bg-[#92400E]')} />
              {connected ? 'SSE connected' : 'Reconnecting…'}
            </div>
          }
        />

        <div className="overflow-x-auto pb-1">
          <div className="flex gap-3 min-w-[980px]">
            {stageGroups.map(([layer, stages]) => (
              <div
                key={layer}
                className="flex-1 rounded-lg border border-[#E5E7EB] bg-[#F9FAFB] p-2.5 flex flex-col gap-2"
              >
                <div className="label !text-[10px] px-1">{layer}</div>
                <div className="flex gap-2 flex-1">
                  {stages.map((st) => {
                    const style = STAGE_STYLES[st.status] || STAGE_STYLES.pending
                    return (
                      <div
                        key={st.id}
                        className={cx(
                          'flex-1 min-w-[108px] rounded-md border px-2.5 py-2 flex flex-col justify-between transition-colors',
                          style.cls,
                        )}
                        title={st.detail || st.name}
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="font-mono text-[10px] opacity-75">
                            {String(st.id).padStart(2, '0')}
                          </span>
                          <StageIcon status={st.status} />
                        </div>
                        <div className="text-xs font-medium leading-snug mt-1.5">{st.name}</div>
                        <div className="text-[10px] opacity-80 mt-1 line-clamp-2 min-h-[24px]">
                          {st.detail || style.label}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Interactive Light Dependency Graph */}
      <div className="card-pad">
        <SectionTitle
          icon={GitBranch}
          title="AST Dependency Graph & Topological Build Order"
          subtitle="Leaf utilities convert first so callers inherit verified exported signatures. Click any node to open its chunk."
          right={
            job.graph?.cycles_broken?.length > 0 && (
              <span className="chip border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]">
                {job.graph.cycles_broken.length} cycle{job.graph.cycles_broken.length === 1 ? '' : 's'} broken
              </span>
            )
          }
        />

        {orderedNodes.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 mb-4 rounded-md border border-[#E5E7EB] bg-[#F9FAFB] px-3 py-2">
            <span className="label mr-1">Build Order:</span>
            {orderedNodes.map((n, idx) => {
              const chunk = chunkById.get(n.chunk_id) || chunkById.get(n.id)
              const st = CHUNK_STYLES[chunk?.status || 'pending'] || CHUNK_STYLES.pending
              return (
                <React.Fragment key={n.id}>
                  {idx > 0 && <ArrowRight strokeWidth={1.5} className="h-3.5 w-3.5 text-[#9CA3AF]" />}
                  <button
                    type="button"
                    onClick={() => n.chunk_id && onOpenChunk?.(n.chunk_id)}
                    className="inline-flex items-center gap-1.5 rounded border border-[#E5E7EB] bg-white px-2 py-0.5 text-xs hover:border-[#111827] transition-colors"
                  >
                    <span className="font-mono text-[#6B7280]">#{String(n.order ?? idx + 1).padStart(2, '0')}</span>
                    <span className="font-mono text-[#111827]">{n.id}</span>
                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: st.color }} />
                  </button>
                </React.Fragment>
              )
            })}
          </div>
        )}

        <div className="h-[380px] w-full rounded-lg border border-[#E5E7EB] bg-white overflow-hidden" style={{ width: '100%', height: 380 }}>
          {rfNodes.length === 0 ? (
            <div className="h-full flex items-center justify-center text-xs text-[#6B7280]">
              Waiting for Stage 02 (AST Analysis &amp; Dependency Graph)…
            </div>
          ) : (
            <ReactFlow
              key={`${job.id}-${rfNodes.map((n) => n.id).join(',')}`}
              nodes={rfNodes}
              edges={rfEdges}
              nodeTypes={nodeTypes}
              fitView
              fitViewOptions={{ padding: 0.22 }}
              minZoom={0.25}
              maxZoom={1.5}
              proOptions={{ hideAttribution: true }}
            >
              <FlowViewportSync nodesKey={`${job.id}:${rfNodes.map((n) => n.id).join(',')}`} />
              <Background color="#E5E7EB" gap={18} size={1} />
              <Controls showInteractive={false} />
              <MiniMap
                nodeColor={(n) => CHUNK_STYLES[n.data?.status]?.color || '#9CA3AF'}
                maskColor="rgba(249, 250, 251, 0.75)"
              />
            </ReactFlow>
          )}
        </div>
      </div>

      {/* Clean Light Monospace Sandbox & Model Router Log */}
      <div className="card-pad">
        <SectionTitle
          icon={Terminal}
          title="Sandbox & Model Router Log"
          subtitle={`${filteredEvents.length} of ${events?.length || 0} SSE events`}
          right={
            <div className="flex flex-wrap items-center gap-2">
              <Tabs
                value={logFilter}
                onChange={setLogFilter}
                tabs={[
                  { id: 'all', label: 'All' },
                  { id: 'sandbox', label: 'Sandbox' },
                  { id: 'router', label: 'Model Router' },
                  { id: 'errors', label: 'Errors' },
                ]}
              />
              <button
                type="button"
                onClick={() => setAutoScroll((a) => !a)}
                className={cx('btn-ghost !px-2.5 !py-1 text-xs', autoScroll && '!border-[#111827]')}
              >
                Auto-scroll: {autoScroll ? 'ON' : 'OFF'}
              </button>
            </div>
          }
        />

        <div className="rounded-md border border-[#E5E7EB] bg-[#F9FAFB] p-3 h-[300px] overflow-y-auto font-mono text-xs text-[#111827] space-y-1">
          {filteredEvents.length === 0 ? (
            <div className="text-[#6B7280] py-8 text-center">No matching events yet.</div>
          ) : (
            filteredEvents.map((ev, i) => {
              const isSwitch = ev.type === 'model_switch'
              const isErr = ev.type === 'error' || ev.level === 'error'
              const isWarn = ev.level === 'warn'
              const isSuccess = ev.level === 'success'
              return (
                <div
                  key={ev.seq ?? i}
                  className={cx(
                    'flex items-start gap-2.5 rounded px-2.5 py-1.5 leading-relaxed',
                    isSwitch && 'border border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]',
                    !isSwitch && isErr && 'border border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]',
                    !isSwitch && isWarn && 'bg-[#FFFBEB] text-[#92400E]',
                    !isSwitch && !isErr && !isWarn && 'hover:bg-white text-[#111827]',
                  )}
                >
                  <span className="text-[#6B7280] shrink-0 select-none">{fmtTime(ev.ts)}</span>
                  <span
                    className={cx(
                      'shrink-0 uppercase text-[10px] px-1.5 py-0.5 rounded border',
                      isSwitch
                        ? 'border-[#FDE68A] bg-white text-[#92400E] font-semibold'
                        : isErr
                          ? 'border-[#FECACA] bg-white text-[#991B1B]'
                          : isSuccess
                            ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]'
                            : 'border-[#E5E7EB] bg-white text-[#4B5563]',
                    )}
                  >
                    {isSwitch ? (
                      <span className="inline-flex items-center gap-1">
                        <Shuffle strokeWidth={1.5} className="h-2.5 w-2.5" /> switch
                      </span>
                    ) : (
                      ev.type || 'log'
                    )}
                  </span>
                  {ev.stage != null && (
                    <span className="text-[#6B7280] shrink-0">[S{String(ev.stage).padStart(2, '0')}]</span>
                  )}
                  <span className="flex-1 break-words">
                    {ev.message}
                    {isSwitch && ev.data?.to_model && (
                      <span className="ml-2 font-semibold">
                        ({shortModel(ev.data.from_model)} → {shortModel(ev.data.to_model)})
                      </span>
                    )}
                  </span>
                </div>
              )
            })
          )}
          <div ref={logEndRef} />
        </div>
      </div>
    </div>
  )
}
