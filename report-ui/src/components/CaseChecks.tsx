/** Each check of a case, and how many runs passed it. */
import type { CaseRow } from "../lib/cases.ts";
import { count, preview } from "../lib/format.ts";
import type { Report } from "../lib/model.ts";
import type { Case, CheckSpec, Trial } from "../types.ts";

/** Runs where this check gave an answer. A step that was never reached has none. */
function tally(trials: readonly Trial[], index: number): string {
  const results = trials.flatMap((trial) => trial.checks.filter((check) => check.index === index));
  const counted = results.filter((check) => check.status !== "errored");
  if (counted.length === 0) return "–";
  return `${count(counted.filter((check) => check.status === "passed").length)} of ${count(counted.length)}`;
}

function CheckText({ check }: { readonly check: CheckSpec }) {
  return (
    <>
      {check.name !== null && <span className="check-title">{check.name} </span>}
      <code>{check.kind}</code> {check.path !== null && <>at <code>{check.path}</code> </>}
      <span dir="auto">{preview(check.arg, 240)}</span>
    </>
  );
}

export function CaseChecks({ item, row, report }: { readonly item: Case; readonly row: CaseRow; readonly report: Report }) {
  const { comparing, steps } = report;
  const final = steps.at(-1);
  return (
    <table className="case-checks">
      <caption className="hidden">Checks, with how many runs passed each</caption>
      <thead>
        <tr>
          {steps.length > 1 && <th scope="col">Step</th>}
          <th scope="col">Check</th>
          {comparing && <th scope="col" className="number">Old</th>}
          <th scope="col" className="number">{comparing ? "New" : "Passed"}</th>
        </tr>
      </thead>
      <tbody>
        {item.checks.map((check, index) => (
          <tr key={index}>
            {steps.length > 1 && (
              <td>
                <code>{check.at ?? final}</code>
              </td>
            )}
            <td className="check-text">
              <CheckText check={check} />
            </td>
            {comparing && <td className="number">{tally(row.old, index)}</td>}
            <td className="number">{tally(row.new, index)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
