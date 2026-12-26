/** Cost, time, tokens and other numbers that are measured but decide nothing. */
import { count, duration, NO_VALUE, percent, signedPoints, usd } from "../lib/format.ts";
import type { Report } from "../lib/model.ts";
import { hasNumbers, metricInfo } from "../lib/words.ts";
import type { Change } from "../types.ts";

type Unit = ReturnType<typeof metricInfo>["unit"];

const WRITE: Record<Unit, (value: number) => string> = {
  share: percent,
  seconds: (value) => duration(value * 1000),
  usd,
  number: (value) => (Number.isInteger(value) || value >= 100 ? count(value) : value.toFixed(1)),
};

const write = (unit: Unit, value: number | null): string => (value === null ? NO_VALUE : WRITE[unit](value));

function difference(unit: Unit, { base, candidate, difference: moved }: Change): string {
  if (unit === "share") return moved === null ? NO_VALUE : `${signedPoints(moved)} points`;
  if (base === null || candidate === null || base === 0) return NO_VALUE;
  const ratio = Math.round((candidate / base - 1) * 100);
  if (ratio === 0) return "about the same";
  return `${count(Math.abs(ratio))}% ${ratio > 0 ? "more" : "less"}`;
}

export function Metrics({ report }: { readonly report: Report }) {
  const { metrics, score_name } = report.data.analysis;
  const rows = Object.entries(metrics).filter(([name, change]) => name !== score_name && hasNumbers(change));
  if (rows.length === 0) return null;
  return (
    <section className="section" aria-labelledby="metrics">
      <h2 id="metrics">Also measured</h2>
      <p className="intro">Time, cost and tokens are averages for one run. None of these numbers decide the result.</p>
      <table className="metrics">
        <thead>
          <tr>
            <th scope="col">Measure</th>
            {report.comparing && <th scope="col" className="number">Old</th>}
            <th scope="col" className="number">{report.comparing ? "New" : "Value"}</th>
            {report.comparing && <th scope="col" className="number">Change</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map(([name, change]) => {
            const { label, unit } = metricInfo(name);
            return (
              <tr key={name}>
                <th scope="row">{label}</th>
                {report.comparing && <td className="number">{write(unit, change.base)}</td>}
                <td className="number">{write(unit, change.candidate)}</td>
                {report.comparing && <td className="number">{difference(unit, change)}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}
