import { useEffect, useState } from "react";
import {
  api, plainError, stageLabel,
  type Analytics, type CohortRow, type Metric,
} from "../api";

const pct = (m: Metric) =>
  m.value === null ? "— (no denominator yet)" : `${(m.value * 100).toFixed(1)}%`;

function MetricCard({ title, metric }: { title: string; metric: Metric }) {
  return (
    <div className="glass p-5">
      <p className="text-sm text-slate-400">{title}</p>
      <p className="grad-text mt-1 text-3xl font-bold">{pct(metric)}</p>
      <p className="mt-1 text-sm text-slate-300">
        {metric.numerator} / {metric.denominator}
        {metric.open_excluded > 0 && (
          <span className="text-slate-400"> · {metric.open_excluded} open excluded</span>
        )}
      </p>
      <p className="mt-2 text-xs text-slate-400">{metric.definition}</p>
    </div>
  );
}

function CohortTable({ title, rows }: { title: string; rows: CohortRow[] }) {
  return (
    <section className="glass p-6" aria-label={title}>
      <h2 className="text-lg font-semibold">{title}</h2>
      {rows.length === 0 ? (
        <p className="mt-2 text-sm text-slate-400">No cohorts yet.</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="text-slate-300">
                <th scope="col" className="p-2">Cohort</th>
                <th scope="col">Deals</th><th scope="col">Sent</th>
                <th scope="col">Accepted</th><th scope="col">Lost</th>
                <th scope="col">Open</th>
                <th scope="col">Win rate (n/d)</th>
                <th scope="col">Sent→accepted (n/d)</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.cohort} className="border-t border-white/10">
                  <td className="p-2">{r.cohort}</td>
                  <td>{r.deals}</td><td>{r.sent}</td><td>{r.accepted}</td>
                  <td>{r.lost}</td><td>{r.open}</td>
                  <td>{pct(r.win_rate)} ({r.win_rate.numerator}/{r.win_rate.denominator})</td>
                  <td>{pct(r.sent_to_accepted)} ({r.sent_to_accepted.numerator}/{r.sent_to_accepted.denominator})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-2 text-xs text-slate-400">
        Pending deals stay “open” — never counted as lost. Win rate is
        accepted / (accepted + lost).
      </p>
    </section>
  );
}

export default function AnalyticsPage() {
  const [data, setData] = useState<Analytics | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Analytics>("/api/analytics/proposals")
      .then(setData)
      .catch((e) => setError(plainError(e)));
  }, []);

  if (error) return <p role="alert" className="text-rose-300">{error}</p>;
  if (!data) return <p className="text-slate-300">Loading analytics…</p>;

  const m = data.metrics;
  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-3xl font-semibold tracking-tight">
          Proposal analytics — <span className="grad-text">every rate with its denominator</span>
        </h1>
        <p className="mt-1 text-sm text-slate-400">
          Unit is the deal, not the proposal version: re-sends, revisions and repeat
          portal views count once. {data.projects_total} deal(s) in the universe.
        </p>
      </header>

      {data.synthetic_demo_data && (
        <p role="note" className="rounded-xl border border-amber-400/30 bg-amber-400/10 px-4 py-3 text-sm text-amber-100">
          Synthetic demo data: {data.demo_deals} seeded sample deal(s) are included in
          these numbers. They demonstrate the definitions — they are not real results
          and must not be quoted as performance.
        </p>
      )}

      <section className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3" aria-label="Headline metrics">
        {m.win_rate && <MetricCard title="Win rate" metric={m.win_rate} />}
        {m.sent_to_accepted && <MetricCard title="Sent → accepted" metric={m.sent_to_accepted} />}
        {m.view_rate && <MetricCard title="Portal view rate" metric={m.view_rate} />}
        {m.revision_rate && <MetricCard title="Revision rate" metric={m.revision_rate} />}
        {m.proposal_to_sent && <MetricCard title="Proposal → sent" metric={m.proposal_to_sent} />}
        <div className="glass p-5">
          <p className="text-sm text-slate-400">Sent value (at sent version)</p>
          <p className="grad-text mt-1 text-3xl font-bold">
            {data.sent_value.total !== null
              ? `${data.sent_value.currency ?? ""} ${data.sent_value.total.toLocaleString()}`
              : "mixed currencies"}
          </p>
          <p className="mt-1 text-sm text-slate-300">
            {data.sent_value.numerator} / {data.sent_value.denominator} sent deal(s) valued
            {data.sent_value.unvalued_sent_deals > 0 &&
              ` · ${data.sent_value.unvalued_sent_deals} unvalued (no sent-version snapshot)`}
          </p>
          <p className="mt-2 text-xs text-slate-400">{data.sent_value.definition}</p>
        </div>
      </section>

      <section className="grid gap-6 lg:grid-cols-2">
        <div className="glass p-6" aria-label="Stage conversion">
          <h2 className="text-lg font-semibold">Stage conversion</h2>
          <table className="mt-3 w-full text-left text-sm">
            <thead>
              <tr className="text-slate-300">
                <th scope="col" className="p-2">Step</th>
                <th scope="col">Rate</th>
                <th scope="col">n / d</th>
                <th scope="col">Open excluded</th>
              </tr>
            </thead>
            <tbody>
              {data.stage_conversion.map((r) => (
                <tr key={`${r.from_stage}-${r.to_stage}`} className="border-t border-white/10">
                  <td className="p-2 capitalize">
                    {stageLabel(r.from_stage)} → {stageLabel(r.to_stage)}
                  </td>
                  <td>{r.value === null ? "—" : `${(r.value * 100).toFixed(1)}%`}</td>
                  <td>{r.numerator} / {r.denominator}</td>
                  <td>{r.open_excluded}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="glass p-6" aria-label="Time in stage">
          <h2 className="text-lg font-semibold">Median time in stage (days)</h2>
          <table className="mt-3 w-full text-left text-sm">
            <thead>
              <tr className="text-slate-300">
                <th scope="col" className="p-2">Stage</th>
                <th scope="col">Median</th>
                <th scope="col">Completed visits</th>
                <th scope="col">Still open</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(data.time_in_stage)
                .filter(([, v]) => v.completed_visits > 0 || v.open_visits > 0)
                .map(([stage, v]) => (
                  <tr key={stage} className="border-t border-white/10">
                    <td className="p-2 capitalize">{stageLabel(stage)}</td>
                    <td>{v.median_days === null ? "—" : v.median_days}</td>
                    <td>{v.completed_visits}</td>
                    <td>{v.open_visits}</td>
                  </tr>
                ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-slate-400">
            Medians cover completed visits only; deals still in a stage are counted
            separately, never averaged in.
          </p>
        </div>
      </section>

      <CohortTable title="Cohorts by first-sent month" rows={data.cohorts_by_sent_month} />
      <CohortTable title="Cohorts by lead month" rows={data.cohorts_by_lead_month} />

      <section className="glass p-6" aria-label="Coverage">
        <h2 className="text-lg font-semibold">Coverage</h2>
        <p className="mt-2 text-sm text-slate-300">{String(data.coverage.note ?? "")}</p>
        <dl className="mt-3 grid grid-cols-2 gap-3 text-sm md:grid-cols-4">
          {Object.entries(data.coverage)
            .filter(([k]) => k !== "note")
            .map(([k, v]) => (
              <div key={k}>
                <dt className="capitalize text-slate-400">{k.replace(/_/g, " ")}</dt>
                <dd className="text-base font-medium">{String(v)}</dd>
              </div>
            ))}
        </dl>
      </section>
    </div>
  );
}
