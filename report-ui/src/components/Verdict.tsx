import { caseRows } from "../lib/cases.ts";
import { plural } from "../lib/format.ts";
import { isUsable, type Report } from "../lib/model.ts";
import { caseLink } from "../lib/route.ts";
import { because, brokenMustPass, headline, type Tone } from "../lib/words.ts";
import type { VerdictName } from "../lib/names.ts";
import { Sign, type Shape } from "./marks.tsx";
import { Prose } from "./Prose.tsx";
import { sideWord, VersionName } from "./VersionLine.tsx";

const RESULT_SIGNS: Record<VerdictName, readonly [Shape, Tone]> = {
  FAIL: ["cross", "bad"],
  WARN: ["unsure", "warn"],
  PASS: ["tick", "good"],
  INVALID: ["gap", "warn"],
};

/** Which must-pass cases broke, and at which step. */
function MustPass({ report }: { readonly report: Report }) {
  const broken = report.comparing ? brokenMustPass(report.data) : [];
  const rows = new Map(caseRows(report).map((row) => [row.id, row]));
  return broken.map(({ case_id, base_passed, base_total }) => {
    const failsAt = rows.get(case_id)?.failsAt;
    return (
      <p key={case_id} className="must-pass-note">
        <Sign shape="cross" tone="bad" />
        <span>
          <a href={caseLink(case_id)}>{case_id}</a> must pass. It passed {base_passed} of {plural(base_total, "run")}{" "}
          before and none now
          {failsAt && report.steps.length > 1 && (
            <>
              ; it goes wrong at <code>{failsAt.step}</code>
            </>
          )}
          .
        </span>
      </p>
    );
  });
}

function ExampleLink({ report }: { readonly report: Report }) {
  const example = report.data.analysis.blame?.example;
  if (!example) return null;
  const { case_id, base_trial, candidate_trial } = example;
  return (
    <p className="example-link">
      <a href={caseLink(case_id, base_trial, candidate_trial)}>See a run that passed beside one that failed</a>
    </p>
  );
}

function Tested({ report }: { readonly report: Report }) {
  const { run } = report.data;
  const unusable = run.trials.filter((trial) => !isUsable(trial)).length;
  return (
    <dl className="tested">
      {run.versions.map((version) => (
        <div key={version.side}>
          <dt>{report.comparing ? sideWord(version) : "Version"}</dt>
          <dd>
            <VersionName version={version} />
          </dd>
        </div>
      ))}
      <div>
        <dt>Tested on</dt>
        <dd>
          {plural(run.cases.length, "case")}, {plural(run.config.trials, "run")} each
          {unusable > 0 && `; ${plural(unusable, "run")} could not be used`}
        </dd>
      </div>
    </dl>
  );
}

export function Verdict({ report }: { readonly report: Report }) {
  const { lead, rest, tone } = headline(report.data);
  const { result } = report.data.analysis.verdict;
  const [shape, resultTone] = RESULT_SIGNS[result];
  return (
    <section className="verdict" aria-labelledby="verdict">
      {(report.comparing || result !== "PASS") && (
        <p className={`result result-${resultTone}`}>
          <Sign shape={shape} tone="plain" />
          {result}
        </p>
      )}
      <h1 id="verdict" tabIndex={-1}>
        <span className={`lead tone-${tone}`}>{lead}{report.comparing || result === "INVALID" ? ":" : ""}</span> {rest}
      </h1>
      <p className="because">
        <Prose text={because(report.data)} />
      </p>
      <MustPass report={report} />
      <ExampleLink report={report} />
      <Tested report={report} />
    </section>
  );
}
