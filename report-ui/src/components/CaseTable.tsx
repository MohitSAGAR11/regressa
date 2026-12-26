import type { CaseRow } from "../lib/cases.ts";
import { caseLink } from "../lib/route.ts";
import { STATUS_WORDS } from "../lib/words.ts";
import { RunMarks, StatusSign } from "./marks.tsx";

function CaseCell({ row }: { readonly row: CaseRow }) {
  return (
    <th scope="row" className="case-cell">
      <div className="case-cell-row">
        <span>
          <a className="case-link" href={caseLink(row.id)}>
            {row.id}
          </a>
          {row.change.must_pass && <span className="must-pass">must pass</span>}
        </span>
        <span className="case-preview" dir="auto">
          {row.preview}
        </span>
      </div>
    </th>
  );
}

function Row({ row, comparing }: { readonly row: CaseRow; readonly comparing: boolean }) {
  return (
    <tr className={`row-${row.status}`}>
      <td className="status-cell">
        <StatusSign status={row.status}>{STATUS_WORDS[row.status]}</StatusSign>
      </td>
      <CaseCell row={row} />
      {comparing && (
        <td>
          <RunMarks trials={row.old} />
        </td>
      )}
      <td>
        <RunMarks trials={row.new} />
      </td>
      <td className="fails-cell">
        {row.failsAt && <code>{row.failsAt.step}</code>}
      </td>
    </tr>
  );
}

export function CaseTable({ rows, comparing }: { readonly rows: readonly CaseRow[]; readonly comparing: boolean }) {
  return (
    <table className="cases">
      <caption className="hidden">Cases with how many of their runs passed, the most affected first</caption>
      <thead>
        <tr>
          <th scope="col">Result</th>
          <th scope="col">Case and input</th>
          {comparing && <th scope="col">Old, passed</th>}
          <th scope="col">{comparing ? "New, passed" : "Passed"}</th>
          <th scope="col" className="fails-cell">
            Goes wrong at
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <Row key={row.id} row={row} comparing={comparing} />
        ))}
      </tbody>
    </table>
  );
}
