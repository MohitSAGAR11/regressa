import { Fragment, useEffect, useRef } from "react";
import { CaseList } from "../components/CaseList.tsx";
import { Certainty } from "../components/Certainty.tsx";
import { Metrics } from "../components/Metrics.tsx";
import { StepFlow } from "../components/StepFlow.tsx";
import { Verdict } from "../components/Verdict.tsx";
import type { Filters } from "../lib/cases.ts";
import type { Report } from "../lib/model.ts";

function stepsHeading(report: Report): string {
  if (report.steps.length === 1) return "What got through";
  const { blame, verdict } = report.data.analysis;
  return blame?.step && verdict.result === "FAIL" ? "Where it broke" : "Step by step";
}

function StepsIntro({ report }: { readonly report: Report }) {
  if (report.steps.length === 1) {
    return (
      <p className="intro">
        This app reports only its final answer, so there are no earlier steps to compare. Apps that report their steps
        also get told which one broke.
      </p>
    );
  }
  const checked = new Set(report.data.analysis.steps.map((step) => step.step));
  const unchecked = report.steps.filter((step) => !checked.has(step));
  return (
    <p className="intro">
      The band is as thick as the share of runs still right after each step. Each step's own rate counts only runs that
      were right up to that step{report.comparing && ", in cases both versions reached"}.
      {unchecked.length > 0 && (
        <>
          {" "}
          Not shown, because no check looks at {unchecked.length === 1 ? "it" : "them"}:{" "}
          {unchecked.map((step, index) => (
            <Fragment key={step}>
              {index > 0 && ", "}
              <code>{step}</code>
            </Fragment>
          ))}
          .
        </>
      )}
    </p>
  );
}

export function Overview({ report, filters }: { readonly report: Report; readonly filters: Filters }) {
  const cases = useRef<HTMLDivElement>(null);
  const { step } = filters;
  // "10 cases lost here" sits above the table it filters, so bring the table into view.
  useEffect(() => {
    if (step !== null && window.scrollY === 0) cases.current?.scrollIntoView();
  }, [step]);
  return (
    <>
      <Verdict report={report} />
      <section className="section" aria-labelledby="steps">
        <h2 id="steps">{stepsHeading(report)}</h2>
        <StepsIntro report={report} />
        <StepFlow report={report} />
      </section>
      <Certainty report={report} />
      <div ref={cases}>
        <CaseList report={report} filters={filters} />
      </div>
      <Metrics report={report} />
    </>
  );
}
