/** How far the score moved, how sure that is, and how small a drop could have been missed. */
import { percent, plural, points } from "../lib/format.ts";
import type { Report } from "../lib/model.ts";
import { intervalWords, SCORE_MEANING, scoreWords } from "../lib/words.ts";
import { RangeChart } from "./RangeChart.tsx";

/** What the analysis reports when no drop at all would be caught (NEVER in regressa/analysis/power.py). */
const NOTHING_DETECTABLE = 1;

const capital = (text: string): string => text.charAt(0).toUpperCase() + text.slice(1);

function Smallest({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const drop = analysis.smallest_detectable_drop;
  if (drop === null) return null;
  const tested = `${plural(run.cases.length, "case")} and ${plural(run.config.trials, "run")} each`;
  if (drop >= NOTHING_DETECTABLE) {
    return <p>With only {tested}, even a total failure could be chance. Add more cases.</p>;
  }
  return (
    <p>
      With {tested}, a drop smaller than about <strong>{points(drop)}</strong> would usually go unnoticed.
    </p>
  );
}

function ChangeWords({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const { base, candidate, interval } = analysis.score;
  const allowed = run.config.allowed_drop;
  const mustPass = run.cases.some((item) => item.must_pass) ? ", or when a must-pass case now fails every run" : "";
  return (
    <>
      {analysis.verdict.result === "INVALID" && <p>Too few runs could be used to rely on the numbers below.</p>}
      <p>
        {capital(scoreWords(analysis))} went from {percent(base)} to {percent(candidate)}.{" "}
        {SCORE_MEANING[analysis.score_name]}
      </p>
      {interval ? (
        <p>
          The same app can answer differently each time, so this is given as a range: the real change is likely{" "}
          <strong>{intervalWords(interval)}</strong>. This range is called a 95% interval. The result is FAIL when all
          of it is below {allowed > 0 ? `the allowed drop of ${points(allowed / 100)}` : "zero"}
          {mustPass}.
        </p>
      ) : (
        <p>There are too few cases to say how much of this change is chance.</p>
      )}
      <Smallest report={report} />
    </>
  );
}

function SingleWords({ report }: { readonly report: Report }) {
  const { analysis } = report.data;
  const { interval } = analysis.score;
  return (
    <>
      <p>{SCORE_MEANING[analysis.score_name]}</p>
      {interval && (
        <p>
          The same app can answer differently each time, so the score is also given as a range: the real one is likely
          between <strong>{percent(interval.low)}</strong> and <strong>{percent(interval.high)}</strong>. This range is
          called a 95% interval.
        </p>
      )}
    </>
  );
}

export function Certainty({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const { score } = analysis;
  const value = report.comparing ? score.difference : score.candidate;
  const kind = report.comparing ? "change" : "share";
  return (
    <section className="section certainty" aria-labelledby="certainty">
      <div className="prose">
        <h2 id="certainty">How sure is this?</h2>
        {report.comparing ? <ChangeWords report={report} /> : <SingleWords report={report} />}
      </div>
      {value !== null && score.interval && (
        <RangeChart
          value={value}
          interval={score.interval}
          kind={kind}
          allowedDrop={run.config.allowed_drop / 100}
          label={report.comparing ? "Change in points, with its likely range" : "Score, with its likely range"}
        />
      )}
    </section>
  );
}
