/** The steps in order, as a band that is as thick as the share of runs still right. Where it thins, quality leaks out. */
import type { CSSProperties, ReactNode } from "react";
import { edge, gap, polygon, strip } from "../lib/band.ts";
import { count, percent, plural, signedPointsWords } from "../lib/format.ts";
import { type Flow, flowOf, type Report } from "../lib/model.ts";
import { overviewLink } from "../lib/route.ts";
import { useNarrow } from "../lib/useNarrow.ts";
import { STEP_WORDS, type StepState, stepState } from "../lib/words.ts";
import type { StepChange } from "../types.ts";
import { Sign, type Shape } from "./marks.tsx";

interface Levels {
  readonly from: number;
  readonly to: number;
}

const share = (flow: Flow, index: number): number => {
  const right = index < 0 ? flow.usable : (flow.right[index] ?? 0);
  return flow.usable === 0 ? 0 : right / flow.usable;
};

const levelsAt = (flow: Flow, index: number): Levels => ({ from: share(flow, index - 1), to: share(flow, index) });

/** Each shape is given for a band that runs across and one that runs down; the style sheet picks one. */
const shape = (name: string, draw: (down: boolean) => string): CSSProperties =>
  ({ [`--${name}-across`]: draw(false), [`--${name}-down`]: draw(true) }) as CSSProperties;

function Band({ old, next }: { readonly old: Levels | null; readonly next: Levels }) {
  const lost = old ? edge(old.from, old.to) : edge(1, 1);
  const right = edge(next.from, next.to);
  return (
    <div className="band" aria-hidden="true">
      <div className="band-lost" style={shape("lost", (down) => gap(right, lost, down))} />
      <div className="band-new" style={shape("new", (down) => polygon(right, down))} />
      {old && <div className="band-old" style={shape("old", (down) => strip(lost, down))} />}
      <div className="band-edge" style={shape("edge", (down) => strip(right, down))} />
    </div>
  );
}

const STATE_SIGNS: Partial<Record<StepState, Shape>> = { broke: "cross", "also-broke": "down", better: "up" };

function StepNumbers({ step, comparing }: { readonly step: StepChange; readonly comparing: boolean }) {
  const { base, candidate, difference } = step.change;
  if (!comparing) {
    return (
      <>
        <p className="step-rate">{percent(candidate)}</p>
        <p className="muted">of the {plural(step.candidate_runs, "run")} that got this far</p>
      </>
    );
  }
  return (
    <>
      <p className="step-rate">
        <span className="hidden">Old </span>
        <span className="was">{percent(base)}</span>
        <span aria-hidden="true"> → </span>
        <span className="hidden">, new </span>
        {candidate === null ? <span className="none">no runs</span> : percent(candidate)}
      </p>
      <p className="muted">
        {difference === null ? "" : `${signedPointsWords(difference)}, `}
        on {count(step.base_runs)} old and {count(step.candidate_runs)} new runs
      </p>
    </>
  );
}

function Step({ step, state, comparing, band }: {
  readonly step: StepChange;
  readonly state: StepState;
  readonly comparing: boolean;
  readonly band: ReactNode;
}) {
  const sign = STATE_SIGNS[state];
  return (
    <li className={`step step-${state}`}>
      <div className="step-top">
        <h3 className="step-name">{step.step}</h3>
        {comparing && (
          <p className="step-state">
            {sign && <Sign shape={sign} tone={state === "broke" ? "plain" : state === "better" ? "good" : "bad"} />}
            {STEP_WORDS[state]}
          </p>
        )}
      </div>
      {band}
      <div className="step-numbers">
        <StepNumbers step={step} comparing={comparing} />
        {step.lost_cases.length > 0 && (
          <p>
            <a href={overviewLink({ step: step.step })}>{plural(step.lost_cases.length, "case")} lost here</a>
          </p>
        )}
      </div>
    </li>
  );
}

function End({ old, next }: { readonly old: Flow | null; readonly next: Flow }) {
  const line = (flow: Flow) => `${count(flow.right.at(-1) ?? 0)} of ${count(flow.usable)}`;
  return (
    <li className="step step-end">
      <div className="step-top">
        <h3>Runs right at the end</h3>
      </div>
      <dl className="end-counts">
        {old && (
          <div>
            <dt>Old</dt>
            <dd>{line(old)}</dd>
          </div>
        )}
        <div>
          <dt className={old ? undefined : "hidden"}>{old ? "New" : "Count"}</dt>
          <dd>{line(next)}</dd>
        </div>
      </dl>
    </li>
  );
}

function Legend({ comparing }: { readonly comparing: boolean }) {
  return (
    <ul className="legend" aria-label="How to read the band">
      <li>
        <i className="swatch swatch-new" />
        {comparing ? "New version: runs still right" : "Runs still right"}
      </li>
      {comparing && (
        <li>
          <i className="swatch swatch-old" />
          Old version
        </li>
      )}
      <li>
        <i className="swatch swatch-lost" />
        {comparing ? "What the new version lost" : "Runs that went wrong"}
      </li>
    </ul>
  );
}

const MOST_ACROSS = 6;

export function StepFlow({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const names = analysis.steps.map((step) => step.step);
  const trials = (side: "base" | "candidate") => run.trials.filter((trial) => trial.key.side === side);
  const next = flowOf(trials("candidate"), names);
  const old = report.comparing ? flowOf(trials("base"), names) : null;
  const down = useNarrow() || names.length > MOST_ACROSS;
  return (
    <>
      <Legend comparing={report.comparing} />
      <ol className={down ? "steps steps-down" : "steps"} style={{ "--steps": names.length } as CSSProperties}>
        {analysis.steps.map((step, index) => (
          <Step
            key={step.step}
            step={step}
            comparing={report.comparing}
            state={stepState(step, analysis.blame?.step ?? null)}
            band={<Band old={old && levelsAt(old, index)} next={levelsAt(next, index)} />}
          />
        ))}
        <End old={old} next={next} />
      </ol>
    </>
  );
}
