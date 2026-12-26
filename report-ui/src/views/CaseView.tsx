import { useMemo } from "react";
import { Calls } from "../components/Calls.tsx";
import { CaseChecks } from "../components/CaseChecks.tsx";
import { RunMarks, StatusSign } from "../components/marks.tsx";
import { Output } from "../components/Output.tsx";
import { RunPicker } from "../components/RunPicker.tsx";
import { StepPairs } from "../components/StepPairs.tsx";
import { type CaseRow, caseRows } from "../lib/cases.ts";
import type { Report } from "../lib/model.ts";
import { pairUp, pickRuns } from "../lib/pair.ts";
import { caseLink, overviewLink, type Route } from "../lib/route.ts";
import { STATUS_WORDS } from "../lib/words.ts";
import type { Trial } from "../types.ts";

type CaseRoute = Extract<Route, { view: "case" }>;

function Neighbours({ rows, index }: { readonly rows: readonly CaseRow[]; readonly index: number }) {
  const [before, after] = [rows[index - 1], rows[index + 1]];
  return (
    <nav className="crumbs" aria-label="Cases">
      <a href={overviewLink()}>All cases</a>
      {before && <a href={caseLink(before.id)}>Previous case</a>}
      {after && <a href={caseLink(after.id)}>Next case</a>}
    </nav>
  );
}

function Summary({ row, comparing }: { readonly row: CaseRow; readonly comparing: boolean }) {
  return (
    <div className="case-summary">
      <StatusSign status={row.status}>{STATUS_WORDS[row.status]}</StatusSign>
      {comparing && (
        <span>
          Old <RunMarks trials={row.old} />
        </span>
      )}
      <span>
        {comparing ? "New" : "Passed"} <RunMarks trials={row.new} />
      </span>
      {row.change.must_pass && <span className="must-pass">must pass</span>}
      {row.tags.map((tag) => (
        <a key={tag} className="tag" href={overviewLink({ tag })}>
          {tag}
        </a>
      ))}
    </div>
  );
}

function Failure({ trial, label }: { readonly trial: Trial | null; readonly label: string }) {
  if (!trial?.error) return null;
  return (
    <div className="failure">
      <h3>{label}</h3>
      <Output value={trial.error} label={label} fromEnd />
    </div>
  );
}

function Runs({ report, row, route }: { readonly report: Report; readonly row: CaseRow; readonly route: CaseRoute }) {
  const { comparing, steps } = report;
  const picked = pickRuns(report, row.id, route);
  const pair = pairUp(picked.old, picked.new, steps);
  const [old, next] = [picked.old?.key.trial ?? null, picked.new?.key.trial ?? null];
  const name = (side: string, trial: Trial | null) => (trial ? `${side} run ${trial.key.trial + 1}` : side);
  const [oldName, newName] = [name("Old", picked.old), comparing ? name("New", picked.new) : name("This", picked.new)];
  return (
    <>
      <section className="section" aria-labelledby="runs">
        <h2 id="runs">{comparing ? "Pick two runs to compare" : "Pick a run"}</h2>
        <div className={comparing ? "two" : undefined}>
          {comparing && (
            <RunPicker label="Old" trials={row.old} picked={picked.old} steps={steps} linkTo={(n) => caseLink(row.id, n, next)} />
          )}
          <RunPicker
            label={comparing ? "New" : null}
            trials={row.new}
            picked={picked.new}
            steps={steps}
            linkTo={(n) => caseLink(row.id, old, n)}
          />
        </div>
        <Failure trial={picked.old} label={`${oldName} stopped with an error`} />
        <Failure trial={picked.new} label={`${newName} stopped with an error`} />
      </section>
      {(picked.old || picked.new) && (
        <section className="section" aria-labelledby="pair">
          <h2 id="pair">{comparing ? `${oldName} beside ${newName.toLowerCase()}` : `Run ${(next ?? 0) + 1}, step by step`}</h2>
          <StepPairs key={`${old}-${next}`} pair={pair} />
        </section>
      )}
      <section className="section" aria-labelledby="calls">
        <h2 id="calls">Everything reported, in order</h2>
        <div className={comparing ? "two" : undefined} key={`${old}-${next}`}>
          {picked.old && (
            <div>
              <h3>{oldName}</h3>
              <Calls trial={picked.old} />
            </div>
          )}
          {picked.new && (
            <div>
              {comparing && <h3>{newName}</h3>}
              <Calls trial={picked.new} />
            </div>
          )}
        </div>
      </section>
    </>
  );
}

export function CaseView({ report, route }: { readonly report: Report; readonly route: CaseRoute }) {
  const rows = useMemo(() => caseRows(report), [report]);
  const index = rows.findIndex((row) => row.id === route.id);
  const row = rows[index];
  const item = report.data.run.cases.find((candidate) => candidate.id === route.id);
  if (!row || !item) {
    return (
      <>
        <Neighbours rows={[]} index={0} />
        <h1 tabIndex={-1}>No case named {route.id}</h1>
        <p>This report has {rows.length} cases. The link may belong to another report.</p>
      </>
    );
  }
  return (
    <>
      <Neighbours rows={rows} index={index} />
      <h1 tabIndex={-1} className="case-title">
        {row.id}
      </h1>
      <Summary row={row} comparing={report.comparing} />
      <section className="section two case-top" aria-label="Input and checks">
        <div>
          <h2>Input</h2>
          <Output value={item.input} label="Input" />
          {item.source !== null && <p className="muted source">From {item.source}</p>}
        </div>
        <div>
          <h2>Checks</h2>
          <CaseChecks item={item} row={row} report={report} />
        </div>
      </section>
      <Runs report={report} row={row} route={route} />
    </>
  );
}
