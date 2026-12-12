import React, { useMemo } from 'react'
import { marked } from 'marked'
import {
  ArrowRight,
  Cpu,
  Download,
  FileArchive,
  FileJson,
  FileText,
  Shuffle,
} from 'lucide-react'
import { api } from '../api.js'
import {
  cx,
  fmtCost,
  fmtDateTime,
  fmtInt,
  fmtMs,
  fmtTime,
  fmtTokens,
  shortModel,
} from '../lib/format.js'
import { Empty, ModelBadge, SectionTitle } from '../components/ui.jsx'

marked.setOptions({ gfm: true, breaks: false })

export default function ReportView({ job }) {
  const reportHtml = useMemo(() => {
    const md = job?.report?.markdown
    if (!md) return ''
    try {
      return marked.parse(md)
    } catch {
      return `<pre>${md}</pre>`
    }
  }, [job?.report?.markdown])

  if (!job) {
    return (
      <Empty icon={FileText} title="No active modernization job">
        Complete a modernization job to inspect the Model Usage Audit, executive Migration Report, and downloadable artifacts.
      </Empty>
    )
  }

  const usage = job.model_usage || {}
  const perModelEntries = Object.entries(usage.per_model || {})
  const switchEvents = usage.switch_events || []
  const canDownloadZip = job.status === 'completed'

  return (
    <div className="max-w-4xl mx-auto space-y-6">
      {/* Header & Download Actions */}
      <div className="flex flex-wrap items-center justify-between gap-4 pb-5 border-b border-[#E5E7EB]">
        <div>
          <h1 className="text-xl font-semibold text-[#111827] tracking-tight">
            Migration Audit Report
          </h1>
          <p className="text-xs text-[#6B7280] mt-1 font-mono">
            {job.source?.name || job.id} → {job.target_label || job.target}
            {job.report?.generated_at && ` · Generated ${fmtDateTime(job.report.generated_at)}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={api.zipUrl(job.id)}
            download
            className={cx('btn-primary text-xs', !canDownloadZip && 'pointer-events-none opacity-40')}
            title={canDownloadZip ? 'Download assembled modernized repository' : 'Finalize Stages 08–10 first'}
          >
            <FileArchive strokeWidth={1.5} className="h-3.5 w-3.5" />
            Download Repo (.zip)
          </a>
          <a
            href={api.reportMdUrl(job.id)}
            download
            className="btn-ghost text-xs"
          >
            <Download strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
            Report (.md)
          </a>
          <a
            href={api.reportJsonUrl(job.id)}
            download
            className="btn-ghost text-xs"
          >
            <FileJson strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
            Report (.json)
          </a>
        </div>
      </div>

      {/* Model Usage & Fallback Audit */}
      <div className="card-pad space-y-5">
        <div>
          <SectionTitle
            icon={Cpu}
            title="Model Usage & Fallback Audit"
            subtitle={`Total: ${fmtTokens(usage.total_tokens ?? 0)} tokens · Est. cost ${fmtCost(usage.total_cost_usd ?? 0)}`}
          />
          {perModelEntries.length === 0 ? (
            <div className="text-xs text-[#6B7280] py-2">No model calls recorded for this job yet.</div>
          ) : (
            <div className="overflow-x-auto border border-[#E5E7EB] rounded-md">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-[#6B7280] border-b border-[#E5E7EB] bg-[#F9FAFB]">
                    <th className="py-2 px-3 font-medium">Model</th>
                    <th className="py-2 px-2 font-medium text-right">Calls</th>
                    <th className="py-2 px-2 font-medium text-right">Failures</th>
                    <th className="py-2 px-2 font-medium text-right">Prompt / Output</th>
                    <th className="py-2 px-2 font-medium text-right">Total Tokens</th>
                    <th className="py-2 px-2 font-medium text-right">Cost</th>
                    <th className="py-2 px-3 font-medium text-right">Latency</th>
                  </tr>
                </thead>
                <tbody>
                  {perModelEntries.map(([model, stats]) => (
                    <tr key={model} className="border-t border-[#E5E7EB] bg-white">
                      <td className="py-2 px-3 font-mono text-[#111827] whitespace-nowrap">
                        {shortModel(model)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-[#374151]">{fmtInt(stats.calls)}</td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums">
                        <span className={stats.failures > 0 ? 'text-[#991B1B] font-semibold' : 'text-[#6B7280]'}>
                          {fmtInt(stats.failures)}
                        </span>
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-[#6B7280]">
                        {fmtTokens(stats.prompt_tokens)} / {fmtTokens(stats.candidates_tokens)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums font-semibold text-[#111827]">
                        {fmtTokens(stats.total_tokens)}
                      </td>
                      <td className="py-2 px-2 text-right font-mono tabular-nums text-[#374151]">
                        {fmtCost(stats.cost_usd)}
                      </td>
                      <td className="py-2 px-3 text-right font-mono tabular-nums text-[#6B7280]">
                        {fmtMs(stats.latency_ms_total)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* Model Switch Events */}
        <div className="pt-4 border-t border-[#E5E7EB]">
          <SectionTitle
            icon={Shuffle}
            title="Model Switch Events"
            subtitle={`${switchEvents.length} automatic failover event${switchEvents.length === 1 ? '' : 's'}`}
          />
          {switchEvents.length === 0 ? (
            <div className="text-xs text-[#6B7280]">
              No model switches occurred — primary model handled all calls cleanly.
            </div>
          ) : (
            <div className="overflow-x-auto border border-[#E5E7EB] rounded-md">
              <table className="w-full text-xs">
                <thead>
                  <tr className="text-left text-[#6B7280] border-b border-[#E5E7EB] bg-[#F9FAFB]">
                    <th className="py-2 px-3 font-medium">Time</th>
                    <th className="py-2 px-2 font-medium">Transition</th>
                    <th className="py-2 px-2 font-medium">Reason</th>
                    <th className="py-2 px-3 font-medium">Context</th>
                  </tr>
                </thead>
                <tbody>
                  {switchEvents.map((ev, i) => (
                    <tr key={i} className="border-t border-[#E5E7EB] bg-white">
                      <td className="py-2 px-3 font-mono text-[#6B7280] whitespace-nowrap align-top">
                        {fmtTime(ev.timestamp)}
                      </td>
                      <td className="py-2 px-2 font-mono whitespace-nowrap align-top">
                        <span className="text-[#4B5563]">{shortModel(ev.from_model)}</span>
                        <ArrowRight strokeWidth={1.5} className="inline h-3 w-3 mx-1 text-[#6B7280]" />
                        <span className="text-[#111827] font-semibold">{ev.to_model ? shortModel(ev.to_model) : 'none'}</span>
                      </td>
                      <td className="py-2 px-2 align-top">
                        <div className="flex flex-wrap gap-1">
                          <span className="chip border-[#FDE68A] bg-[#FFFBEB] text-[#92400E] !text-[10px]">{ev.reason}</span>
                          {ev.simulated && (
                            <span className="chip border-[#E5E7EB] bg-[#F3F4F6] text-[#374151] !text-[10px]">simulated</span>
                          )}
                        </div>
                      </td>
                      <td className="py-2 px-3 text-[#6B7280] align-top">
                        <div className="font-mono text-[11px] text-[#374151]">
                          {[ev.chunk_id, ev.purpose].filter(Boolean).join(' · ') || '—'}
                        </div>
                        {ev.detail && (
                          <div className="text-[11px] text-[#6B7280] line-clamp-2 mt-0.5" title={ev.detail}>
                            {ev.detail}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Editorial Document-Style Executive Migration Report */}
      <div className="card-pad">
        <SectionTitle
          icon={FileText}
          title="Executive Migration Report"
          subtitle={job.report ? 'Generated at Stage 10 from verified chunks, parity proof, and model audit logs' : 'Awaiting Stage 10 finalization'}
          right={job.report?.summary_model && <ModelBadge model={job.report.summary_model} />}
        />

        {job.report?.markdown ? (
          <article
            className="md pt-2"
            dangerouslySetInnerHTML={{ __html: reportHtml }}
          />
        ) : (
          <div className="rounded-md border border-[#E5E7EB] bg-[#F9FAFB] p-8 text-center text-sm text-[#6B7280]">
            Finalize Chunk Review (Stages 08–10) to generate the executive Migration Report.
          </div>
        )}
      </div>
    </div>
  )
}
