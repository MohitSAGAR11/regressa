/** The case table with its filters. Filters live in the address, so a filtered list can be linked. */
import { useMemo, useState } from "react";
import { allTags, caseRows, type Filters, filterRows, NO_FILTERS, type Status, statusCounts } from "../lib/cases.ts";
import { count, plural } from "../lib/format.ts";
import type { Report } from "../lib/model.ts";
import { overviewLink } from "../lib/route.ts";
import { replaceHash } from "../lib/useRoute.ts";
import { STATUS_MEANING, STATUS_WORDS } from "../lib/words.ts";
import { CaseTable } from "./CaseTable.tsx";

interface FilterProps {
  readonly filters: Filters;
  readonly counts: ReadonlyMap<Status, number>;
  readonly total: number;
  readonly tags: readonly string[];
}

const change = (filters: Filters, next: Partial<Filters>) => replaceHash(overviewLink({ ...filters, ...next }));

function StatusFilter({ filters, counts, total }: Omit<FilterProps, "tags">) {
  const options = [...counts].filter(([status, cases]) => cases > 0 || filters.status === status);
  return (
    <div className="segments" role="group" aria-label="Show cases by result">
      <button type="button" aria-pressed={filters.status === null} onClick={() => change(filters, { status: null })}>
        All <span className="segment-count">{count(total)}</span>
      </button>
      {options.map(([status, cases]) => (
        <button
          key={status}
          type="button"
          aria-pressed={filters.status === status}
          onClick={() => change(filters, { status: filters.status === status ? null : status })}
        >
          {STATUS_WORDS[status]} <span className="segment-count">{count(cases)}</span>
        </button>
      ))}
    </div>
  );
}

function TextFilter({ filters }: { readonly filters: Filters }) {
  const [text, setText] = useState(filters.text);
  const [seen, setSeen] = useState(filters.text);
  if (seen !== filters.text) {
    setSeen(filters.text);
    setText(filters.text);
  }
  return (
    <label className="field field-text">
      <span>Search</span>
      <input
        type="search"
        value={text}
        placeholder="Name, input or tag"
        onChange={(event) => {
          setText(event.target.value);
          change(filters, { text: event.target.value });
        }}
      />
    </label>
  );
}

function CaseFilters({ filters, counts, total, tags }: FilterProps) {
  return (
    <div className="filters">
      <StatusFilter filters={filters} counts={counts} total={total} />
      {tags.length > 0 && (
        <label className="field">
          <span>Tag</span>
          <select value={filters.tag ?? ""} onChange={(event) => change(filters, { tag: event.target.value || null })}>
            <option value="">Any</option>
            {tags.map((tag) => (
              <option key={tag} value={tag}>
                {tag}
              </option>
            ))}
          </select>
        </label>
      )}
      <TextFilter filters={filters} />
    </div>
  );
}

const meaning = (statuses: readonly Status[]): string =>
  statuses.map((status) => `${STATUS_WORDS[status]}: ${STATUS_MEANING[status]}.`).join(" ");

export function CaseList({ report, filters }: { readonly report: Report; readonly filters: Filters }) {
  const rows = useMemo(() => caseRows(report), [report]);
  const lostAt = useMemo(
    () => new Map(report.data.analysis.steps.map((step) => [step.step, step.lost_cases])),
    [report],
  );
  const counts = useMemo(() => statusCounts(rows), [rows]);
  const tags = useMemo(() => allTags(rows), [rows]);
  const shown = filterRows(rows, filters, lostAt);
  const filtered = shown.length !== rows.length || filters.step !== null;
  const present = [...counts].filter(([, cases]) => cases > 0).map(([status]) => status);
  return (
    <section className="section" aria-labelledby="cases">
      <h2 id="cases">Cases</h2>
      <p className="intro">{meaning(present)}</p>
      <CaseFilters filters={filters} counts={counts} total={rows.length} tags={tags} />
      <p className="shown" role="status">
        {filtered && (
          <>
            Showing {count(shown.length)} of {plural(rows.length, "case")}
            {filters.step !== null && (
              <>
                {" "}
                lost at <code>{filters.step}</code>
              </>
            )}
            .{" "}
            <button type="button" className="link" onClick={() => change(NO_FILTERS, {})}>
              Show all
            </button>
          </>
        )}
      </p>
      {shown.length > 0 && <CaseTable rows={shown} comparing={report.comparing} />}
    </section>
  );
}
