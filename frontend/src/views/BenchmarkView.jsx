import React, { useState } from 'react'
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  FileCode2,
  FlaskConical,
  Play,
  Scale,
  ShieldCheck,
  ShieldQuestion,
  XCircle,
} from 'lucide-react'
import { api } from '../api.js'
import { cx, fmtCost, fmtPct, fmtSec, fmtTokens, shortModel, toPercent } from '../lib/format.js'
import { RECORD_STATUS_STYLES } from '../lib/status.js'
import { Banner, Empty, SectionTitle, Spinner } from '../components/ui.jsx'

function CompareBar({ label, leftVal, rightVal, leftDisplay, rightDisplay, maxVal, lowerIsBetter = false }) {
  const max = maxVal || Math.max(leftVal || 0, rightVal || 0, 1)
  const lPct = Math.min(100, Math.max(2, ((leftVal || 0) / max) * 100))
  const rPct = Math.min(100, Math.max(2, ((rightVal || 0) / max) * 100))
  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between text-xs">
        <span className="text-[#111827] font-medium">{label}</span>
        {lowerIsBetter && <span className="text-[11px] text-[#6B7280]">lower is better</span>}
      </div>
      <div className="space-y-1.5">
        <div className="flex items-center gap-2.5 text-[11px]">
          <span className="w-24 text-[#6B7280] shrink-0">Naive AI</span>
          <div className="flex-1 h-2 rounded bg-[#F3F4F6] overflow-hidden">
            <div className="h-full rounded bg-[#9CA3AF] transition-all duration-300" style={{ width: `${lPct}%` }} />
          </div>
          <span className="w-16 text-right font-mono text-[#4B5563] tabular-nums">{leftDisplay}</span>
        </div>
        <div className="flex items-center gap-2.5 text-[11px]">
          <span className="w-24 text-[#111827] font-medium shrink-0">CodeShift AI</span>
          <div className="flex-1 h-2 rounded bg-[#F3F4F6] overflow-hidden">
            <div className="h-full rounded bg-[#111827] transition-all duration-300" style={{ width: `${rPct}%` }} />
          </div>
          <span className="w-16 text-right font-mono text-[#111827] font-semibold tabular-nums">{rightDisplay}</span>
        </div>
      </div>
    </div>
  )
}

function MetricCard({ title, baselineText, codeshiftText, baselineSub, codeshiftSub }) {
  return (
    <div className="card-pad !p-4 space-y-2.5">
      <div className="label">{title}</div>
      <div className="grid grid-cols-2 gap-2.5 pt-0.5">
        <div className="rounded-md bg-[#F9FAFB] border border-[#E5E7EB] p-2.5">
          <div className="text-[10px] uppercase tracking-wider text-[#6B7280]">Naive AI</div>
          <div className="text-base font-semibold text-[#4B5563] mt-0.5 font-mono tabular-nums">{baselineText}</div>
          {baselineSub && <div className="text-[11px] text-[#6B7280] mt-0.5 truncate" title={baselineSub}>{baselineSub}</div>}
        </div>
        <div className="rounded-md bg-white border border-[#111827] p-2.5">
          <div className="text-[10px] uppercase tracking-wider text-[#111827] font-medium">CodeShift AI</div>
          <div className="text-base font-semibold text-[#111827] mt-0.5 font-mono tabular-nums">{codeshiftText}</div>
          {codeshiftSub && <div className="text-[11px] text-[#4B5563] mt-0.5 truncate" title={codeshiftSub}>{codeshiftSub}</div>}
        </div>
      </div>
    </div>
  )
}

export default function BenchmarkView({ job, onJob }) {
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [showBaselineDetails, setShowBaselineDetails] = useState(false)
  const [showSuiteOut, setShowSuiteOut] = useState(false)

  if (!job) {
    return (
      <Empty icon={Scale} title="No active job">
        Create and finalize a modernization job first to run the Naive Baseline vs. CodeShift AI benchmark and inspect parity proof.
      </Empty>
    )
  }

  const bench = job.benchmark
  const base = bench?.baseline
  const cs = bench?.codeshift
  const integration = job.integration || cs?.integration || null
  const isRunning = bench?.status === 'running' || busy

  const runBenchmark = async () => {
    setErr(null)
    setBusy(true)
    try {
      const updated = await api.benchmark(job.id)
      onJob(updated)
    } catch (e) {
      setErr(e.message || 'Failed to start benchmark')
    } finally {
      setBusy(false)
    }
  }

  const basePassPct = toPercent(base?.test_pass_rate)
  const csPassPct = toPercent(cs?.test_pass_rate)

  return (
    <div className="space-y-6">
      {/* Header / Trigger */}
      <div className="card-pad flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-base font-semibold text-[#111827] flex items-center gap-2">
            <Scale strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
            Fair Baseline Comparison &amp; Output Parity Proof
          </h2>
          <p className="text-xs text-[#6B7280] mt-1 max-w-2xl">
            Runs a single-shot Naive Full-Repo Gemini conversion on the exact same files and target stack, evaluating both outputs with identical golden test cases.
          </p>
        </div>
        <button
          type="button"
          className="btn-primary text-xs"
          disabled={isRunning}
          onClick={runBenchmark}
        >
          {isRunning ? <Spinner /> : <Play strokeWidth={1.5} className="h-3.5 w-3.5" />}
          {isRunning ? 'Running Fair Baseline…' : bench?.status === 'completed' ? 'Re-run Fair Baseline Comparison' : 'Run Fair Baseline Comparison'}
        </button>
      </div>

      {err && (
        <Banner tone="crimson" icon={AlertTriangle} title="Benchmark request failed">
          <div className="text-xs mt-0.5">{err}</div>
        </Banner>
      )}

      {bench?.status === 'failed' && bench.error && (
        <Banner tone="crimson" icon={AlertTriangle} title="Benchmark failed">
          <div className="text-xs mt-0.5">{bench.error}</div>
        </Banner>
      )}

      {bench?.status === 'running' && (
        <Banner tone="amber" icon={FlaskConical} title="Benchmark in progress">
          <div className="text-xs mt-0.5">
            Running single-shot Naive Full-Repo Gemini conversion and evaluating both outputs in the sandbox — updates automatically.
          </div>
        </Banner>
      )}

      {/* Side-by-side Metric Cards & Bar Charts */}
      {base && cs && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            <MetricCard
              title="Compilation & Execution"
              baselineText={base.compiled && base.executed ? 'Pass' : base.compiled ? 'Compiled' : 'Failed'}
              baselineSub={`Compiled: ${base.compiled ? 'Yes' : 'No'} · Ran: ${base.executed ? 'Yes' : 'No'}`}
              codeshiftText={cs.compiled && cs.executed ? 'Pass' : cs.compiled ? 'Compiled' : 'Failed'}
              codeshiftSub={`Compiled: ${cs.compiled ? 'Yes' : 'No'} · Ran: ${cs.executed ? 'Yes' : 'No'}`}
            />
            <MetricCard
              title="Output Parity %"
              baselineText={fmtPct(base.parity_percent)}
              baselineSub={`${base.records_matched ?? 0}/${base.records_total ?? 0} records matched`}
              codeshiftText={fmtPct(cs.parity_percent)}
              codeshiftSub={`${cs.records_matched ?? 0}/${cs.records_total ?? 0} records matched`}
            />
            <MetricCard
              title="Test Pass Rate"
              baselineText={fmtPct(basePassPct)}
              baselineSub={`Int ${base.integration_tests?.passed ?? 0}/${base.integration_tests?.total ?? 0} · Unit ${base.unit_tests?.passed ?? 0}/${base.unit_tests?.total ?? 0}`}
              codeshiftText={fmtPct(csPassPct)}
              codeshiftSub={`Int ${cs.integration_tests?.passed ?? 0}/${cs.integration_tests?.total ?? 0} · Unit ${cs.unit_tests?.passed ?? 0}/${cs.unit_tests?.total ?? 0}`}
            />
            <MetricCard
              title="Wall-Clock Time"
              baselineText={fmtSec(base.wall_clock_s)}
              baselineSub="Single-shot prompt"
              codeshiftText={fmtSec(cs.wall_clock_s)}
              codeshiftSub="AST + sandbox pipeline"
            />
            <MetricCard
              title="Total Tokens & Models"
              baselineText={fmtTokens(base.total_tokens)}
              baselineSub={(base.models_used || []).map(shortModel).join(', ') || '—'}
              codeshiftText={fmtTokens(cs.total_tokens)}
              codeshiftSub={(cs.models_used || []).map(shortModel).join(', ') || '—'}
            />
            <MetricCard
              title="Estimated Cost"
              baselineText={fmtCost(base.cost_usd)}
              codeshiftText={fmtCost(cs.cost_usd)}
            />
            <MetricCard
              title="Repair Loops / Manual Fixes"
              baselineText={`${base.manual_fixes_needed ?? 0} manual`}
              baselineSub={`${base.repair_loops ?? 0} auto repair loops`}
              codeshiftText={`${cs.manual_fixes_needed ?? 0} manual`}
              codeshiftSub={`${cs.repair_loops ?? 0} auto repair loops`}
            />
          </div>

          {/* Horizontal Bar Charts */}
          <div className="card-pad">
            <SectionTitle
              icon={BarChart3}
              title="Benchmark Comparison"
              subtitle="CodeShift AI (charcoal) vs. Naive Single-Shot Baseline (slate)"
            />
            <div className="grid gap-6 md:grid-cols-2">
              <CompareBar
                label="Output Parity (%)"
                leftVal={base.parity_percent ?? 0}
                rightVal={cs.parity_percent ?? 0}
                leftDisplay={fmtPct(base.parity_percent)}
                rightDisplay={fmtPct(cs.parity_percent)}
                maxVal={100}
              />
              <CompareBar
                label="Test Pass Rate (%)"
                leftVal={basePassPct ?? 0}
                rightVal={csPassPct ?? 0}
                leftDisplay={fmtPct(basePassPct)}
                rightDisplay={fmtPct(csPassPct)}
                maxVal={100}
              />
              <CompareBar
                label="Total Tokens Consumed"
                leftVal={base.total_tokens ?? 0}
                rightVal={cs.total_tokens ?? 0}
                leftDisplay={fmtTokens(base.total_tokens)}
                rightDisplay={fmtTokens(cs.total_tokens)}
                lowerIsBetter
              />
              <CompareBar
                label="Wall-Clock Time (s)"
                leftVal={base.wall_clock_s ?? 0}
                rightVal={cs.wall_clock_s ?? 0}
                leftDisplay={fmtSec(base.wall_clock_s)}
                rightDisplay={fmtSec(cs.wall_clock_s)}
                lowerIsBetter
              />
            </div>
          </div>

          {/* Collapsible Baseline Errors & Generated Files */}
          <div className="card overflow-hidden">
            <button
              type="button"
              onClick={() => setShowBaselineDetails((s) => !s)}
              className="w-full px-5 py-3.5 flex items-center justify-between text-left hover:bg-[#F9FAFB] transition-colors"
            >
              <div className="flex items-center gap-2.5">
                {showBaselineDetails ? (
                  <ChevronDown strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
                ) : (
                  <ChevronRight strokeWidth={1.5} className="h-4 w-4 text-[#6B7280]" />
                )}
                <span className="text-sm font-semibold text-[#111827]">Naive Baseline Transparency: Errors &amp; Generated Files</span>
                <span className="chip border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]">{base.errors?.length || 0} errors</span>
                <span className="chip border-[#E5E7EB] bg-[#F3F4F6] text-[#374151]">{base.files?.length || 0} files</span>
              </div>
              <span className="text-xs text-[#6B7280]">{showBaselineDetails ? 'Hide' : 'Inspect'}</span>
            </button>
            {showBaselineDetails && (
              <div className="border-t border-[#E5E7EB] p-5 space-y-4 bg-[#F9FAFB]">
                {base.errors?.length > 0 && (
                  <div className="space-y-1.5">
                    <div className="label text-[#991B1B]">Baseline Errors</div>
                    <div className="rounded-md border border-[#FECACA] bg-[#FEF2F2] p-3 font-mono text-xs text-[#991B1B] space-y-1">
                      {base.errors.map((e, i) => (
                        <div key={i}>• {e}</div>
                      ))}
                    </div>
                  </div>
                )}
                {base.files?.length > 0 && (
                  <div className="space-y-2">
                    <div className="label">Baseline Generated Files</div>
                    <div className="space-y-2">
                      {base.files.map((f, i) => (
                        <details key={i} className="rounded-md border border-[#E5E7EB] bg-white overflow-hidden">
                          <summary className="px-3 py-2 text-xs font-mono text-[#111827] cursor-pointer hover:bg-[#F9FAFB] flex items-center gap-2">
                            <FileCode2 strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" /> {f.path}
                          </summary>
                          <pre className="p-3 text-xs font-mono text-[#111827] overflow-x-auto max-h-72 border-t border-[#E5E7EB] bg-[#F9FAFB]">
                            {f.content}
                          </pre>
                        </details>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </>
      )}

      {/* Integration & Parity Proof Section */}
      {integration ? (
        <div className="card-pad space-y-5">
          <SectionTitle
            icon={ShieldCheck}
            title="Integration & Output Parity Proof"
            subtitle={`Mode: ${integration.comparison_mode || 'records'} · Legacy runnable: ${integration.legacy_runnable ? 'Yes' : 'No'} · Modern runnable: ${integration.modern_runnable ? 'Yes' : 'No'}`}
          />

          {/* KPI Strip */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-lg border border-[#A7F3D0] bg-[#ECFDF5] p-4">
              <div className="label !text-[#065F46]">Output Parity</div>
              <div className="text-2xl font-semibold text-[#065F46] mt-1 font-mono tabular-nums">
                {fmtPct(integration.parity_percent)}
              </div>
              {integration.parity_percent_with_tolerated_fixes != null && (
                <div className="text-[11px] text-[#065F46] mt-1">
                  {fmtPct(integration.parity_percent_with_tolerated_fixes)} incl. intentional fixes
                </div>
              )}
            </div>

            <div className="rounded-lg border border-[#E5E7EB] bg-[#F9FAFB] p-4">
              <div className="label">Records Matched</div>
              <div className="text-2xl font-semibold text-[#111827] mt-1 font-mono tabular-nums">
                {integration.records_matched ?? 0} / {integration.records_total ?? 0}
              </div>
              <div className="text-[11px] text-[#6B7280] mt-1">
                {integration.intentional_fixes ?? 0} intentional fixes · {integration.regressions ?? 0} regressions
              </div>
            </div>

            <div className="rounded-lg border border-[#E5E7EB] bg-[#F9FAFB] p-4">
              <div className="label">Characterization Suite</div>
              <div className="text-2xl font-semibold text-[#111827] mt-1 font-mono tabular-nums">
                {integration.suite ? `${integration.suite.passed}/${integration.suite.total}` : '—'}
              </div>
              <div className="text-[11px] text-[#6B7280] mt-1 font-mono">
                {integration.suite?.name || 'No suite attached'}
              </div>
            </div>

            <div className="rounded-lg border border-[#E5E7EB] bg-[#F9FAFB] p-4">
              <div className="label">Unit Tests</div>
              <div className="text-2xl font-semibold text-[#111827] mt-1 font-mono tabular-nums">
                {integration.unit_tests ? `${integration.unit_tests.passed}/${integration.unit_tests.total}` : '—'}
              </div>
              <div className="text-[11px] text-[#6B7280] mt-1">
                {integration.unit_tests?.failed ?? 0} failed
              </div>
            </div>
          </div>

          {/* Record-by-record Legacy vs Modernized Diff Table */}
          {(integration.cases || []).map((tc) => (
            <div key={tc.case_id} className="rounded-lg border border-[#E5E7EB] bg-white overflow-hidden">
              <div className="px-4 py-2.5 border-b border-[#E5E7EB] flex flex-wrap items-center justify-between gap-2 bg-[#F9FAFB]">
                <div className="flex items-center gap-2">
                  {tc.passed ? (
                    <CheckCircle2 strokeWidth={1.5} className="h-4 w-4 text-[#065F46]" />
                  ) : (
                    <XCircle strokeWidth={1.5} className="h-4 w-4 text-[#991B1B]" />
                  )}
                  <span className="font-mono text-xs font-semibold text-[#111827]">{tc.case_id}</span>
                  {tc.description && <span className="text-xs text-[#6B7280]">— {tc.description}</span>}
                </div>
                <div className="text-xs text-[#6B7280] font-mono">
                  {tc.records_matched}/{tc.records_total} matched · legacy exit {tc.legacy?.exit_code ?? '—'} · modern exit {tc.modern?.exit_code ?? '—'}
                </div>
              </div>

              {tc.record_diffs?.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="text-left text-[#6B7280] border-b border-[#E5E7EB] bg-[#F9FAFB]">
                        <th className="py-2 px-3 font-medium">Record Key</th>
                        <th className="py-2 px-3 font-medium">Status</th>
                        <th className="py-2 px-3 font-medium">Field-Level Comparison (Legacy vs. Modernized)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tc.record_diffs.map((rd, idx) => (
                        <tr key={idx} className="border-t border-[#E5E7EB]">
                          <td className="py-2 px-3 font-mono text-[#111827] align-top whitespace-nowrap">{rd.key}</td>
                          <td className="py-2 px-3 align-top">
                            <span className={cx('chip uppercase !text-[10px]', RECORD_STATUS_STYLES[rd.status] || 'border-[#E5E7EB] text-[#6B7280]')}>
                              {String(rd.status || '').replace('_', ' ')}
                            </span>
                          </td>
                          <td className="py-2 px-3">
                            {rd.fields?.length > 0 ? (
                              <div className="flex flex-wrap gap-1.5">
                                {rd.fields.map((f, fi) => (
                                  <span
                                    key={fi}
                                    className={cx(
                                      'inline-flex items-center gap-1 rounded border px-2 py-0.5 font-mono text-[11px]',
                                      f.classification === 'regression'
                                        ? 'border-[#FECACA] bg-[#FEF2F2] text-[#991B1B]'
                                        : f.classification === 'rounding'
                                          ? 'border-[#FDE68A] bg-[#FFFBEB] text-[#92400E]'
                                          : 'border-[#E5E7EB] bg-[#F9FAFB] text-[#374151]',
                                    )}
                                  >
                                    <span className="opacity-75">{f.field}:</span>
                                    <span>{JSON.stringify(f.legacy)}</span>
                                    <span>→</span>
                                    <span className="font-semibold">{JSON.stringify(f.modern)}</span>
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span className="text-[#6B7280]">Exact match</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="p-3 text-xs text-[#6B7280]">No record diffs recorded for this case.</div>
              )}
            </div>
          ))}

          {/* Characterization suite output */}
          {integration.suite?.output && (
            <div className="rounded-lg border border-[#E5E7EB] bg-white overflow-hidden">
              <button
                type="button"
                onClick={() => setShowSuiteOut((o) => !o)}
                className="w-full px-4 py-2.5 flex items-center justify-between text-xs hover:bg-[#F9FAFB]"
              >
                <span className="font-medium text-[#111827] flex items-center gap-2">
                  <FlaskConical strokeWidth={1.5} className="h-3.5 w-3.5 text-[#6B7280]" />
                  Characterization Suite Output ({integration.suite.name})
                </span>
                <span className="text-[#6B7280]">{showSuiteOut ? 'Hide' : 'Show'}</span>
              </button>
              {showSuiteOut && (
                <pre className="p-3 border-t border-[#E5E7EB] font-mono text-xs text-[#111827] overflow-x-auto max-h-64 bg-[#F9FAFB]">
                  {integration.suite.output}
                </pre>
              )}
            </div>
          )}

          {/* What these checks prove vs What remains unverified */}
          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border border-[#A7F3D0] bg-[#ECFDF5] p-4 space-y-2">
              <div className="text-xs font-semibold text-[#065F46] flex items-center gap-1.5 uppercase tracking-wider">
                <ShieldCheck strokeWidth={1.5} className="h-4 w-4" /> What these checks prove
              </div>
              {integration.proves?.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-[#065F46]">
                  {integration.proves.map((p, i) => (
                    <li key={i} className="flex items-start gap-2">
                      <CheckCircle2 strokeWidth={1.5} className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                      <span>{p}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-xs text-[#065F46]">No verified claims recorded.</div>
              )}
            </div>

            <div className="rounded-lg border border-[#FDE68A] bg-[#FFFBEB] p-4 space-y-2">
              <div className="text-xs font-semibold text-[#92400E] flex items-center gap-1.5 uppercase tracking-wider">
                <ShieldQuestion strokeWidth={1.5} className="h-4 w-4" /> What remains unverified
              </div>
              {integration.unverified?.length > 0 ? (
                <ul className="space-y-1.5 text-xs text-[#92400E]">
                  {integration.unverified.map((u, i) => (
                    <li key={i} className="flex items-start gap-2">
                      <AlertTriangle strokeWidth={1.5} className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                      <span>{u}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <div className="text-xs text-[#92400E]">No unverified gaps listed.</div>
              )}
            </div>
          </div>
        </div>
      ) : (
        <Empty icon={ShieldCheck} title="Integration & Parity Proof not yet available">
          Finalize Chunk Review (Stages 08–10) or run the Fair Baseline Comparison above to generate record-by-record parity proof.
        </Empty>
      )}
    </div>
  )
}
