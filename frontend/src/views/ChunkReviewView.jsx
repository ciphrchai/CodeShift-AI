import React, { useEffect, useMemo, useRef, useState } from 'react'
import { diffLines } from 'diff'
import {
  AlertTriangle,
  Check,
  CheckCheck,
  CheckCircle2,
  Clock,
  Code2,
  Columns2,
  Edit3,
  FileCode2,
  FlaskConical,
  History,
  Link2,
  ListChecks,
  Play,
  Rows2,
  ShieldAlert,
  Terminal,
  X,
  XCircle,
} from 'lucide-react'
import { api } from '../api.js'
import { cx, fmtMs, fmtTokens, shortModel } from '../lib/format.js'
import { highlightLine, langFromPath } from '../lib/highlight.jsx'
import { chunkRiskBadges } from '../lib/status.js'
import {
  Banner,
  ChunkStatusBadge,
  ConfidenceBar,
  Empty,
  ModelBadge,
  Spinner,
  Tabs,
} from '../components/ui.jsx'

function splitLinesKeepContent(str) {
  if (!str) return []
  const arr = String(str).replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n')
  if (arr.length > 0 && arr[arr.length - 1] === '') arr.pop()
  return arr
}

/** Build aligned split rows and unified rows from diffLines.
 *  When a file is heavily modernized (or deletions/additions are separated only by blank lines),
 *  pair legacy and modernized lines side-by-side starting from row 1 so both panes are visible immediately.
 */
function buildDiffRows(legacyCode, modernCode) {
  const parts = diffLines(legacyCode || '', modernCode || '')
  const unified = []
  let uOld = 1
  let uNew = 1
  let changedLines = 0
  let unchangedNonEmpty = 0

  for (const p of parts) {
    const lines = splitLinesKeepContent(p.value)
    if (!p.added && !p.removed) {
      for (const line of lines) {
        if (line.trim() !== '') unchangedNonEmpty++
        unified.push({ oldNum: uOld++, newNum: uNew++, text: line, type: 'ctx' })
      }
    } else if (p.removed) {
      changedLines += lines.length
      for (const line of lines) unified.push({ oldNum: uOld++, newNum: null, text: line, type: 'del' })
    } else if (p.added) {
      changedLines += lines.length
      for (const line of lines) unified.push({ oldNum: null, newNum: uNew++, text: line, type: 'add' })
    }
  }

  const legLines = splitLinesKeepContent(legacyCode || '')
  const modLines = splitLinesKeepContent(modernCode || '')
  const totalLines = Math.max(1, legLines.length + modLines.length)

  // If most of the file changed (typical for legacy -> modern rewrites), align both columns from line 1
  // with per-line diff tinting so there are zero stacked blank rows at the top.
  if (changedLines / totalLines >= 0.5 || unchangedNonEmpty < 3) {
    const legUnchanged = new Set()
    const modUnchanged = new Set()
    let lNo = 1
    let mNo = 1
    for (const p of parts) {
      const lines = splitLinesKeepContent(p.value)
      if (!p.added && !p.removed) {
        for (let k = 0; k < lines.length; k++) {
          legUnchanged.add(lNo++)
          modUnchanged.add(mNo++)
        }
      } else if (p.removed) {
        lNo += lines.length
      } else if (p.added) {
        mNo += lines.length
      }
    }
    const maxLen = Math.max(legLines.length, modLines.length)
    const split = []
    for (let k = 0; k < maxLen; k++) {
      const hasL = k < legLines.length
      const hasR = k < modLines.length
      const ln = k + 1
      split.push({
        leftNum: hasL ? ln : null,
        leftText: hasL ? legLines[k] : null,
        leftType: !hasL ? 'empty' : legUnchanged.has(ln) ? 'ctx' : 'del',
        rightNum: hasR ? ln : null,
        rightText: hasR ? modLines[k] : null,
        rightType: !hasR ? 'empty' : modUnchanged.has(ln) ? 'ctx' : 'add',
      })
    }
    return { split, unified }
  }

  // Otherwise build hunk-paired split diff, coalescing removed/added chunks across whitespace-only dividers.
  const split = []
  let oldLine = 1
  let newLine = 1
  let i = 0
  while (i < parts.length) {
    const p = parts[i]
    if (!p.added && !p.removed) {
      const lines = splitLinesKeepContent(p.value)
      for (const line of lines) {
        split.push({ leftNum: oldLine, leftText: line, leftType: 'ctx', rightNum: newLine, rightText: line, rightType: 'ctx' })
        oldLine++
        newLine++
      }
      i++
      continue
    }
    // Collect a contiguous change group (removed + added, bridging blank-only context lines)
    const delBuf = []
    const addBuf = []
    while (i < parts.length) {
      const cur = parts[i]
      const lines = splitLinesKeepContent(cur.value)
      if (cur.removed) {
        for (const l of lines) delBuf.push({ num: oldLine++, text: l })
        i++
      } else if (cur.added) {
        for (const r of lines) addBuf.push({ num: newLine++, text: r })
        i++
      } else if (lines.every((l) => l.trim() === '') && i + 1 < parts.length && (parts[i + 1].added || parts[i + 1].removed)) {
        for (const l of lines) {
          delBuf.push({ num: oldLine++, text: l, ctx: true })
          addBuf.push({ num: newLine++, text: l, ctx: true })
        }
        i++
      } else {
        break
      }
    }
    const maxLen = Math.max(delBuf.length, addBuf.length)
    for (let k = 0; k < maxLen; k++) {
      const l = delBuf[k] || null
      const r = addBuf[k] || null
      split.push({
        leftNum: l ? l.num : null,
        leftText: l ? l.text : null,
        leftType: !l ? 'empty' : l.ctx ? 'ctx' : 'del',
        rightNum: r ? r.num : null,
        rightText: r ? r.text : null,
        rightType: !r ? 'empty' : r.ctx ? 'ctx' : 'add',
      })
    }
  }
  return { split, unified }
}

export default function ChunkReviewView({ job, selectedChunkId, onSelectChunk, onJob, onPatchChunk, onFinalized }) {
  const chunks = job?.chunks || []
  const activeId = selectedChunkId && chunks.some((c) => c.id === selectedChunkId)
    ? selectedChunkId
    : chunks[0]?.id || null
  const chunk = chunks.find((c) => c.id === activeId) || null

  const [diffMode, setDiffMode] = useState('split')
  const [detailTab, setDetailTab] = useState('tests')
  const [editMode, setEditMode] = useState(false)
  const [editCode, setEditCode] = useState('')
  const [editTests, setEditTests] = useState('')
  const [reviewNote, setReviewNote] = useState('')
  const [highlightedRange, setHighlightedRange] = useState(null)

  const [decidingChunkId, setDecidingChunkId] = useState(null) // `${chunkId}:${decision}` | null
  const [isAcceptingAll, setIsAcceptingAll] = useState(false)
  const [isRerunningSandbox, setIsRerunningSandbox] = useState(false)
  const [isFinalizing, setIsFinalizing] = useState(false)
  const [actionError, setActionError] = useState(null)
  const diffContainerRef = useRef(null)

  const originalCode = chunk?.original_code ?? chunk?.legacy_code ?? ''
  const modernizedCode = chunk?.modernized_code ?? chunk?.converted_code ?? chunk?.code ?? ''

  useEffect(() => {
    setEditMode(false)
    setEditCode(chunk?.modernized_code ?? chunk?.converted_code ?? chunk?.code ?? '')
    setEditTests(chunk?.unit_tests || '')
    setReviewNote(chunk?.review?.note || '')
    setHighlightedRange(null)
    setActionError(null)
  }, [chunk?.id])

  const isPipelineRunning = job?.status === 'running' || job?.status === 'created' || job?.status === 'finalizing'
  const acceptDisabled = isPipelineRunning || !modernizedCode
  const rejectDisabled =
    isPipelineRunning || ['pending', 'converting', 'verifying', 'repairing'].includes(chunk?.status)
  const reviewTooltip = isPipelineRunning ? 'Wait for pipeline to finish' : undefined
  const legacyLang = langFromPath(chunk?.source_file || '')
  const modernLang = langFromPath(chunk?.target_file || (job?.target === 'typescript' ? 'index.ts' : 'index.py'))

  const { split, unified } = useMemo(
    () => buildDiffRows(originalCode, modernizedCode),
    [originalCode, modernizedCode],
  )

  const reviewedCount = chunks.filter((c) => c.review?.decision === 'accepted' || c.review?.decision === 'rejected').length
  const allReviewed = chunks.length > 0 && reviewedCount === chunks.length
  const verifiedUnaccepted = chunks.filter((c) => c.status === 'verified' && !c.review?.decision).length

  const jumpToLegacyLines = (mapping) => {
    setHighlightedRange({
      start: mapping.start_line,
      end: mapping.end_line,
      symbol: mapping.generated_symbol,
      note: mapping.note,
    })
    requestAnimationFrame(() => {
      const el = diffContainerRef.current?.querySelector(`[data-legacy-line="${mapping.start_line}"]`)
      if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    })
  }

  const handleRerun = async () => {
    if (!job || !chunk) return
    setActionError(null)
    setIsRerunningSandbox(true)
    try {
      const payload = editMode
        ? { modernized_code: editCode, unit_tests: editTests }
        : { modernized_code: null, unit_tests: null }
      const updated = await api.rerunChunk(job.id, chunk.id, payload)
      onPatchChunk(updated)
      setEditCode(updated.modernized_code || '')
      setEditTests(updated.unit_tests || '')
      setEditMode(false)
      setDetailTab('sandbox')
    } catch (e) {
      setActionError(e.message || 'Sandbox re-run failed')
    } finally {
      setIsRerunningSandbox(false)
    }
  }

  const handleReview = async (decision) => {
    if (!job || !chunk) return
    setActionError(null)
    const key = `${chunk.id}:${decision}`
    setDecidingChunkId(key)
    try {
      const updated = await api.reviewChunk(job.id, chunk.id, decision, reviewNote)
      onPatchChunk(updated)
    } catch (e) {
      setActionError(e.message || 'Review submission failed')
    } finally {
      setDecidingChunkId((cur) => (cur === key ? null : cur))
    }
  }

  const handleAcceptAllVerified = async () => {
    if (!job) return
    setActionError(null)
    setIsAcceptingAll(true)
    try {
      const updatedJob = await api.acceptAll(job.id, false)
      onJob(updatedJob)
    } catch (e) {
      setActionError(e.message || 'Accept All Verified failed')
    } finally {
      setIsAcceptingAll(false)
    }
  }

  const handleFinalize = async () => {
    if (!job) return
    setActionError(null)
    setIsFinalizing(true)
    try {
      const updatedJob = await api.finalize(job.id)
      onJob(updatedJob)
      onFinalized?.()
    } catch (e) {
      setActionError(e.message || 'Finalization failed')
    } finally {
      setIsFinalizing(false)
    }
  }

  if (!job || chunks.length === 0) {
    return (
      <Empty icon={ListChecks} title="No chunks ready for review yet">
        Once Stages 01–06 finish chunking and converting modules, you can review diffs, source line traceability, and sandbox logs here.
      </Empty>
    )
  }

  const sb = chunk?.sandbox
  const inHighlight = (lineNum) =>
    highlightedRange && lineNum != null && lineNum >= highlightedRange.start && lineNum <= highlightedRange.end

  return (
    <div className="space-y-4">
      {/* Top action bar */}
      <div className="card-pad !py-3.5 flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-sm font-semibold text-[#111827]">
            Human-in-the-Loop Chunk Review · <span className="font-mono">{reviewedCount}/{chunks.length}</span> decided
          </div>
          <div className="text-xs text-[#6B7280] mt-0.5">
            Every chunk must be Accepted or Rejected before Stage 08 Assembly &amp; Stage 09 Parity Verification can run.
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {isPipelineRunning && (
            <span className="text-xs text-[#6B7280] mr-1">
              Review actions unlock once conversion finishes
            </span>
          )}
          <button
            type="button"
            className="btn-ghost text-xs"
            disabled={isPipelineRunning || isAcceptingAll || verifiedUnaccepted === 0}
            onClick={handleAcceptAllVerified}
            title={isPipelineRunning ? 'Wait for pipeline to finish' : 'Accept all chunks that passed sandbox verification'}
          >
            {isAcceptingAll ? <Spinner className="h-3.5 w-3.5" /> : <CheckCheck strokeWidth={1.5} className="h-4 w-4 text-[#065F46]" />}
            Accept All Verified {verifiedUnaccepted > 0 ? `(${verifiedUnaccepted})` : ''}
          </button>
          <button
            type="button"
            className="btn-primary text-xs"
            disabled={isFinalizing || !allReviewed || job.status === 'finalizing'}
            onClick={handleFinalize}
            title={allReviewed ? 'Assemble repo, run integration parity & generate report' : 'Review every chunk first'}
          >
            {isFinalizing ? <Spinner className="h-3.5 w-3.5" /> : <Play strokeWidth={1.5} className="h-3.5 w-3.5" />}
            Finalize &amp; Assemble (Stages 08–10)
          </button>
        </div>
      </div>

      {actionError && (
        <Banner
          tone="crimson"
          icon={ShieldAlert}
          title="Action failed"
          right={
            <button type="button" className="btn-ghost !px-2 !py-1 text-xs" onClick={() => setActionError(null)}>
              Dismiss
            </button>
          }
        >
          <div className="text-xs mt-0.5">{actionError}</div>
        </Banner>
      )}

      {/* Main Split: Left Sidebar + Right Detail Pane */}
      <div className="grid gap-5 lg:grid-cols-12 items-start">
        {/* Left Sidebar: Chunk List */}
        <aside className="lg:col-span-4 xl:col-span-3 space-y-2 lg:sticky lg:top-28 max-h-[calc(100vh-140px)] overflow-y-auto pr-1">
          {chunks.map((c) => {
            const selected = c.id === chunk?.id
            const badges = chunkRiskBadges(c)
            return (
              <button
                key={c.id}
                type="button"
                onClick={() => onSelectChunk(c.id)}
                className={cx(
                  'w-full text-left rounded-lg border p-3 transition-colors space-y-2',
                  selected
                    ? 'border-[#111827] bg-white'
                    : 'border-[#E5E7EB] bg-white hover:border-[#D1D5DB] hover:bg-[#F9FAFB]',
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-[#111827]">{c.id}</span>
                  <ChunkStatusBadge status={c.status} />
                </div>

                <div className="flex items-center gap-1.5 text-xs font-mono text-[#374151] truncate" title={c.source_file}>
                  <FileCode2 strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280] shrink-0" />
                  <span className="truncate">{c.source_file}</span>
                </div>

                <div className="flex items-center justify-between gap-2">
                  <ConfidenceBar value={c.confidence_score ?? c.confidence} />
                  {c.review?.decision && (
                    <span
                      className={cx(
                        'chip !text-[10px] uppercase',
                        c.review.decision === 'accepted'
                          ? 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]'
                          : 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
                      )}
                    >
                      {c.review.decision}
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap gap-1">
                  {c.model_used && <ModelBadge model={c.model_used} className="!text-[10px]" />}
                  {badges.map((b) => (
                    <span key={b.key} className={cx('chip !text-[10px]', b.cls)}>
                      {b.label}
                    </span>
                  ))}
                </div>
              </button>
            )
          })}
        </aside>

        {/* Right Detail Pane */}
        {chunk && (
          <div className="lg:col-span-8 xl:col-span-9 space-y-5 min-w-0">
            {/* Persistent Warm Human Sign-Off Banner */}
            <Banner tone="amber" icon={AlertTriangle}>
              <span className="font-medium text-[#92400E]">
                AI-generated code is a verified proposal, not guaranteed equivalent. Human sign-off required before merge.
              </span>
            </Banner>

            {/* Chunk Header + Needs Human Review Reasons */}
            <div className="card-pad space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-sm font-semibold text-[#111827]">{chunk.id}</span>
                    <span className="font-mono text-sm text-[#374151]">
                      {chunk.source_file} → {chunk.target_file || chunk.source_file}
                    </span>
                    <ChunkStatusBadge status={chunk.status} />
                    {chunk.model_used && <ModelBadge model={chunk.model_used} />}
                  </div>
                  <div className="text-xs text-[#6B7280] mt-1 font-mono">
                    Lines {chunk.start_line}–{chunk.end_line} · Risk: <span className="text-[#111827]">{chunk.risk_category}</span>
                    {chunk.depends_on?.length > 0 && ` · Depends on ${chunk.depends_on.join(', ')}`}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 shrink-0">
                  <ConfidenceBar value={chunk.confidence_score ?? chunk.confidence} />
                  <button
                    type="button"
                    disabled={rejectDisabled || decidingChunkId === `${chunk.id}:rejected`}
                    title={reviewTooltip}
                    onClick={() => handleReview('rejected')}
                    className="btn-danger !px-2.5 !py-1 text-xs"
                  >
                    {decidingChunkId === `${chunk.id}:rejected` ? <Spinner className="h-3.5 w-3.5" /> : <X strokeWidth={1.5} className="h-3.5 w-3.5" />}
                    Reject
                  </button>
                  <button
                    type="button"
                    disabled={acceptDisabled || decidingChunkId === `${chunk.id}:accepted`}
                    title={reviewTooltip}
                    onClick={() => handleReview('accepted')}
                    className="btn-success !px-2.5 !py-1 text-xs"
                  >
                    {decidingChunkId === `${chunk.id}:accepted` ? <Spinner className="h-3.5 w-3.5" /> : <Check strokeWidth={1.5} className="h-3.5 w-3.5" />}
                    Accept
                  </button>
                </div>
              </div>

              {chunk.needs_human_review_reasons?.length > 0 && (
                <div className="rounded-md border border-[#FDE68A] bg-[#FFFBEB] px-3.5 py-2.5 space-y-1">
                  <div className="text-xs font-semibold text-[#92400E] flex items-center gap-1.5">
                    <ShieldAlert strokeWidth={1.5} className="h-4 w-4 text-[#92400E]" />
                    Flagged for Human Review
                  </div>
                  <ul className="list-disc list-inside text-xs text-[#92400E] space-y-0.5">
                    {chunk.needs_human_review_reasons.map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Attempt History Timeline */}
              {chunk.attempts?.length > 0 && (
                <div>
                  <div className="label flex items-center gap-1.5 mb-2">
                    <History strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" /> Attempt History ({chunk.attempts.length})
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {chunk.attempts.map((a, idx) => {
                      const ok = a.outcome === 'passed'
                      return (
                        <div
                          key={idx}
                          className={cx(
                            'rounded-md border px-3 py-2 text-xs min-w-[200px] flex-1 bg-[#F9FAFB]',
                            ok ? 'border-[#A7F3D0]' : 'border-[#FECACA]',
                          )}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-semibold text-[#111827]">
                              #{a.attempt} · {a.kind}
                            </span>
                            <span
                              className={cx(
                                'chip !text-[10px]',
                                ok
                                  ? 'border-[#A7F3D0] bg-[#ECFDF5] text-[#065F46]'
                                  : 'border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]',
                              )}
                            >
                              {a.outcome}
                            </span>
                          </div>
                          <div className="flex flex-wrap items-center gap-2 text-[11px] text-[#6B7280] mt-1 font-mono">
                            {a.model && <span className="text-[#374151]">{shortModel(a.model)}</span>}
                            <span className="inline-flex items-center gap-0.5">
                              <Clock strokeWidth={1.5} className="h-3 w-3" /> {fmtMs(a.latency_ms)}
                            </span>
                            <span>{fmtTokens(a.total_tokens)} tok</span>
                          </div>
                          {a.error && (
                            <div className="text-[11px] text-[#991B1B] mt-1 line-clamp-2 font-mono" title={a.error}>
                              {a.error}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                </div>
              )}
            </div>

            {/* Source Line Traceability Badges */}
            {chunk.source_line_mapping?.length > 0 && (
              <div className="card-pad !py-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                  <div className="label flex items-center gap-1.5">
                    <Link2 strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" /> Source Line Traceability (click to highlight legacy lines)
                  </div>
                  {highlightedRange && (
                    <button
                      type="button"
                      className="text-xs text-[#6B7280] hover:text-[#111827]"
                      onClick={() => setHighlightedRange(null)}
                    >
                      Clear highlight
                    </button>
                  )}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {chunk.source_line_mapping.map((m, idx) => {
                    const active =
                      highlightedRange &&
                      highlightedRange.start === m.start_line &&
                      highlightedRange.end === m.end_line &&
                      highlightedRange.symbol === m.generated_symbol
                    return (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => jumpToLegacyLines(m)}
                        title={m.note || `Jump to ${m.source_file}:${m.start_line}-${m.end_line}`}
                        className={cx(
                          'chip font-mono cursor-pointer transition-colors',
                          active
                            ? 'border-[#111827] bg-[#111827] text-white'
                            : 'border-[#E5E7EB] bg-[#F9FAFB] text-[#374151] hover:border-[#D1D5DB] hover:text-[#111827]',
                        )}
                      >
                        <span className="font-semibold">{m.generated_symbol}</span>
                        <span className="opacity-60">→</span>
                        <span>
                          {m.source_file || chunk.source_file}:{m.start_line}-{m.end_line}
                        </span>
                      </button>
                    )
                  })}
                </div>
                {highlightedRange?.note && (
                  <div className="text-xs text-[#4B5563] mt-2">
                    <span className="font-mono font-semibold text-[#111827]">{highlightedRange.symbol}:</span> {highlightedRange.note}
                  </div>
                )}
              </div>
            )}

            {/* GitHub-Style Light Diff Viewer / Editable Code Mode */}
            <div className="card overflow-hidden">
              <div className="px-4 py-2.5 border-b border-[#E5E7EB] flex flex-wrap items-center justify-between gap-2 bg-[#F9FAFB]">
                <div className="flex items-center gap-2">
                  <Code2 strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
                  <span className="text-xs font-semibold text-[#111827]">
                    {editMode ? 'Edit Modernized Code & Unit Tests' : 'Legacy vs. Modernized Diff'}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  {!editMode && (
                    <Tabs
                      value={diffMode}
                      onChange={setDiffMode}
                      tabs={[
                        { id: 'split', label: 'Split', icon: Columns2 },
                        { id: 'unified', label: 'Unified', icon: Rows2 },
                      ]}
                    />
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      if (!editMode) {
                        setEditCode(modernizedCode)
                        setEditTests(chunk.unit_tests || '')
                      }
                      setEditMode((m) => !m)
                    }}
                    className={cx('btn-ghost !px-2.5 !py-1 text-xs', editMode && '!border-[#111827]')}
                  >
                    <Edit3 strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
                    {editMode ? 'Cancel Edit' : 'Edit Code'}
                  </button>
                  <button
                    type="button"
                    disabled={isPipelineRunning || isRerunningSandbox}
                    title={reviewTooltip}
                    onClick={handleRerun}
                    className="btn-primary !px-2.5 !py-1 text-xs"
                  >
                    {isRerunningSandbox ? <Spinner className="h-3.5 w-3.5" /> : <Play strokeWidth={1.5} className="h-3.5 w-3.5" />}
                    Re-run Sandbox Test
                  </button>
                </div>
              </div>

              {editMode ? (
                <div className="p-4 grid gap-4 lg:grid-cols-2 bg-[#F9FAFB]">
                  <div className="space-y-1.5">
                    <label className="label">Modernized Code ({chunk.target_file || chunk.source_file})</label>
                    <textarea
                      value={editCode}
                      onChange={(e) => setEditCode(e.target.value)}
                      rows={18}
                      spellCheck={false}
                      className="input w-full code-font resize-y bg-white"
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="label">Unit Tests</label>
                    <textarea
                      value={editTests}
                      onChange={(e) => setEditTests(e.target.value)}
                      rows={18}
                      spellCheck={false}
                      className="input w-full code-font resize-y bg-white"
                    />
                  </div>
                </div>
              ) : (
                <div ref={diffContainerRef} className="max-h-[460px] overflow-auto bg-white code-font text-[#111827]">
                  {diffMode === 'split' ? (
                    <table className="w-full border-collapse table-fixed">
                      <colgroup>
                        <col style={{ width: '44px' }} />
                        <col style={{ width: 'calc(50% - 44px)' }} />
                        <col style={{ width: '44px' }} />
                        <col style={{ width: 'calc(50% - 44px)' }} />
                      </colgroup>
                      <thead>
                        <tr className="border-b border-[#E5E7EB] bg-[#F9FAFB] text-[11px] text-[#6B7280] sticky top-0 z-10">
                          <th className="py-1.5 px-2 text-right font-normal">#</th>
                          <th className="py-1.5 px-3 text-left font-medium border-r border-[#E5E7EB]">
                            Legacy ({chunk.source_file})
                          </th>
                          <th className="py-1.5 px-2 text-right font-normal">#</th>
                          <th className="py-1.5 px-3 text-left font-medium">
                            Modernized ({chunk.target_file || chunk.source_file})
                            {!modernizedCode && (
                              <span className="ml-2 font-normal text-[#92400E]">
                                ({isPipelineRunning ? 'converting…' : 'not yet generated'})
                              </span>
                            )}
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {split.map((row, idx) => {
                          const hl = inHighlight(row.leftNum)
                          return (
                            <tr key={idx} className="border-b border-[#F3F4F6]">
                              <td
                                data-legacy-line={row.leftNum ?? undefined}
                                className={cx(
                                  'px-2 py-0.5 text-right select-none text-[11px] align-top',
                                  hl ? 'bg-[#FFFBEB] text-[#92400E] font-semibold' : 'text-[#9CA3AF]',
                                  row.leftType === 'del' && !hl && 'bg-[#FEF2F2] text-[#991B1B]',
                                )}
                              >
                                {row.leftNum ?? ''}
                              </td>
                              <td
                                className={cx(
                                  'px-3 py-0.5 whitespace-pre-wrap break-all border-r border-[#E5E7EB] align-top',
                                  hl && 'bg-[#FFFBEB]',
                                  !hl && row.leftType === 'del' && 'bg-[#FEF2F2]',
                                  row.leftType === 'empty' && 'bg-[#F9FAFB]',
                                )}
                              >
                                {row.leftText !== null ? highlightLine(row.leftText, legacyLang) : '\u00a0'}
                              </td>
                              <td
                                className={cx(
                                  'px-2 py-0.5 text-right select-none text-[11px] align-top',
                                  row.rightType === 'add' ? 'bg-[#ECFDF5] text-[#065F46]' : 'text-[#9CA3AF]',
                                )}
                              >
                                {row.rightNum ?? ''}
                              </td>
                              <td
                                className={cx(
                                  'px-3 py-0.5 whitespace-pre-wrap break-all align-top',
                                  row.rightType === 'add' && 'bg-[#ECFDF5]',
                                  row.rightType === 'empty' && 'bg-[#F9FAFB]',
                                )}
                              >
                                {row.rightText !== null ? highlightLine(row.rightText, modernLang) : '\u00a0'}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  ) : (
                    <table className="w-full border-collapse">
                      <tbody>
                        {unified.map((row, idx) => {
                          const hl = inHighlight(row.oldNum)
                          const lang = row.type === 'del' ? legacyLang : modernLang
                          return (
                            <tr
                              key={idx}
                              className={cx(
                                'border-b border-[#F3F4F6]',
                                hl && 'bg-[#FFFBEB]',
                                !hl && row.type === 'del' && 'bg-[#FEF2F2]',
                                !hl && row.type === 'add' && 'bg-[#ECFDF5]',
                              )}
                            >
                              <td
                                data-legacy-line={row.oldNum ?? undefined}
                                className="w-10 px-2 py-0.5 text-right text-[11px] text-[#9CA3AF] select-none"
                              >
                                {row.oldNum ?? ''}
                              </td>
                              <td className="w-10 px-2 py-0.5 text-right text-[11px] text-[#9CA3AF] select-none border-r border-[#E5E7EB]">
                                {row.newNum ?? ''}
                              </td>
                              <td className="w-6 px-1.5 py-0.5 text-center select-none font-bold">
                                {row.type === 'add' ? (
                                  <span className="text-[#065F46]">+</span>
                                ) : row.type === 'del' ? (
                                  <span className="text-[#991B1B]">-</span>
                                ) : (
                                  ' '
                                )}
                              </td>
                              <td className="px-2 py-0.5 whitespace-pre-wrap break-all">
                                {highlightLine(row.text, lang)}
                              </td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </div>

            {/* Rationale, Risk Flags & Exported Signatures */}
            <div className="grid gap-4 md:grid-cols-2">
              <div className="card-pad space-y-3">
                <div className="label">Engineering Rationale</div>
                <p className="text-xs text-[#374151] leading-relaxed whitespace-pre-wrap">
                  {chunk.rationale || 'No rationale provided yet.'}
                </p>

                {chunk.exported_signatures?.length > 0 && (
                  <div className="pt-3 border-t border-[#E5E7EB]">
                    <div className="label mb-1.5">Exported Signatures</div>
                    <div className="space-y-1">
                      {chunk.exported_signatures.map((sig, i) => (
                        <div key={i} className="font-mono text-[11px] text-[#111827] bg-[#F9FAFB] border border-[#E5E7EB] rounded px-2 py-1 break-all">
                          {sig}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              <div className="card-pad space-y-2.5">
                <div className="label">Risk Flags ({chunk.risk_flags?.length || 0})</div>
                {!chunk.risk_flags?.length ? (
                  <div className="text-xs text-[#6B7280]">No risk flags reported for this chunk.</div>
                ) : (
                  <div className="space-y-2">
                    {chunk.risk_flags.map((rf, i) => (
                      <div key={i} className="rounded-md border border-[#E5E7EB] bg-[#F9FAFB] p-2.5 text-xs space-y-1">
                        <div className="flex items-center gap-1.5">
                          <span className="chip border-[#E5E7EB] bg-white text-[#374151] uppercase !text-[10px]">{rf.category}</span>
                          <span
                            className={cx(
                              'chip uppercase !text-[10px]',
                              rf.severity === 'high'
                                ? 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]'
                                : rf.severity === 'medium'
                                  ? 'border-[#FDE68A] text-[#92400E] bg-[#FFFBEB]'
                                  : 'border-[#E5E7EB] text-[#374151] bg-[#F3F4F6]',
                            )}
                          >
                            {rf.severity}
                          </span>
                        </div>
                        <div className="text-[#374151] leading-relaxed">{rf.description}</div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>

            {/* Unit Tests & Sandbox Log Tabs */}
            <div className="card overflow-hidden">
              <div className="px-4 py-2.5 border-b border-[#E5E7EB] flex flex-wrap items-center justify-between gap-2 bg-[#F9FAFB]">
                <Tabs
                  value={detailTab}
                  onChange={setDetailTab}
                  tabs={[
                    { id: 'tests', label: 'Unit Tests', icon: FlaskConical },
                    { id: 'sandbox', label: 'Sandbox Log', icon: Terminal },
                  ]}
                />
                {sb && (
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span
                      className={cx(
                        'chip',
                        sb.passed
                          ? 'border-[#A7F3D0] text-[#065F46] bg-[#ECFDF5]'
                          : 'border-[#FECACA] text-[#991B1B] bg-[#FEF2F2]',
                      )}
                    >
                      {sb.passed ? <CheckCircle2 strokeWidth={1.5} className="h-3 w-3" /> : <XCircle strokeWidth={1.5} className="h-3 w-3" />}
                      {sb.passed ? 'Passed' : 'Failed'} (exit {sb.exit_code})
                    </span>
                    <span className="text-[#6B7280] font-mono">
                      {sb.tests_passed}/{sb.tests_total} tests · {fmtMs(sb.duration_ms)}
                    </span>
                  </div>
                )}
              </div>

              {detailTab === 'tests' ? (
                <div className="p-4 max-h-80 overflow-auto bg-white code-font text-[#111827]">
                  {chunk.unit_tests ? (
                    splitLinesKeepContent(chunk.unit_tests).map((line, i) => (
                      <div key={i} className="flex gap-3">
                        <span className="w-8 text-right text-[#9CA3AF] select-none text-[11px]">{i + 1}</span>
                        <span className="whitespace-pre-wrap break-all">{highlightLine(line, modernLang)}</span>
                      </div>
                    ))
                  ) : (
                    <div className="text-xs text-[#6B7280]">No unit tests generated for this chunk yet.</div>
                  )}
                </div>
              ) : (
                <div className="p-4 space-y-3 bg-[#F9FAFB] text-xs font-mono text-[#111827]">
                  {!sb ? (
                    <div className="text-[#6B7280]">Sandbox has not executed for this chunk yet.</div>
                  ) : (
                    <>
                      {sb.command && <div className="text-[#6B7280]">$ {sb.command}</div>}
                      {sb.policy_violations?.length > 0 && (
                        <div className="rounded-md border border-[#FECACA] bg-[#FEF2F2] p-3 text-[#991B1B] space-y-1">
                          <div className="font-semibold">Policy Violations</div>
                          {sb.policy_violations.map((v, i) => (
                            <div key={i}>• {v}</div>
                          ))}
                        </div>
                      )}
                      {sb.stdout && (
                        <div>
                          <div className="label mb-1">stdout</div>
                          <pre className="whitespace-pre-wrap text-[#111827] bg-white border border-[#E5E7EB] rounded-md p-3 max-h-60 overflow-auto">
                            {sb.stdout}
                          </pre>
                        </div>
                      )}
                      {sb.stderr && (
                        <div>
                          <div className="label mb-1 text-[#991B1B]">stderr</div>
                          <pre className="whitespace-pre-wrap text-[#991B1B] bg-[#FEF2F2] border border-[#FECACA] rounded-md p-3 max-h-60 overflow-auto">
                            {sb.stderr}
                          </pre>
                        </div>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>

            {/* Human Sign-off Decision Bar */}
            <div className="card-pad flex flex-col sm:flex-row sm:items-end gap-3">
              <div className="flex-1">
                <label className="label block mb-1.5" htmlFor="review-note">
                  Reviewer Note (optional)
                </label>
                <input
                  id="review-note"
                  type="text"
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  placeholder="e.g., Verified Decimal rounding fix against payroll spec"
                  className="input w-full"
                />
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  disabled={rejectDisabled || decidingChunkId === `${chunk.id}:rejected`}
                  title={reviewTooltip}
                  onClick={() => handleReview('rejected')}
                  className="btn-danger"
                >
                  {decidingChunkId === `${chunk.id}:rejected` ? <Spinner /> : <X strokeWidth={1.5} className="h-4 w-4" />}
                  Reject
                </button>
                <button
                  type="button"
                  disabled={acceptDisabled || decidingChunkId === `${chunk.id}:accepted`}
                  title={reviewTooltip}
                  onClick={() => handleReview('accepted')}
                  className="btn-success"
                >
                  {decidingChunkId === `${chunk.id}:accepted` ? <Spinner /> : <Check strokeWidth={1.5} className="h-4 w-4" />}
                  Accept
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
