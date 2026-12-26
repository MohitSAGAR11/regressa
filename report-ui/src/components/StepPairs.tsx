/** The steps of the picked runs, old beside new. */
import { sentence, visible } from "../lib/format.ts";
import type { Pair, StepPair, StepSide } from "../lib/pair.ts";
import type { CheckResult } from "../types.ts";
import { MarkSign, markWords } from "./marks.tsx";
import { Output, OutputDiff } from "./Output.tsx";

function Check({ check }: { readonly check: CheckResult }) {
  return (
    <li className={`check check-${check.status}`}>
      <MarkSign mark={check.status} />
      <span>
        <span className="hidden">{markWords(check.status)}: </span>
        <span className="check-name">{visible(check.name || check.kind)}</span>
        {check.detail && <span className="check-detail">{sentence(visible(check.detail))}</span>}
        {check.counts && (
          <span className="check-detail">
            {check.counts.matched} found, {check.counts.missed} missed, {check.counts.extra} not expected
          </span>
        )}
      </span>
    </li>
  );
}

function Checks({ side }: { readonly side: StepSide }) {
  if (side.checks.length === 0) return <p className="empty">No check ran on this step</p>;
  return (
    <ul className="checks">
      {side.checks.map((check) => (
        <Check key={check.index} check={check} />
      ))}
    </ul>
  );
}

const NOT_REPORTED = "This run did not report this step.";

function SideOutput({ side, label }: { readonly side: StepSide; readonly label: string }) {
  if (!side.output.reported) return <p className="empty">{NOT_REPORTED}</p>;
  return <Output value={side.output.value} label={label} />;
}

function Outputs({ pair }: { readonly pair: StepPair }) {
  const { old, new: next } = pair;
  if (!old || !next) {
    const only = old ?? next;
    return only && <SideOutput side={only} label={`Output of ${pair.step}`} />;
  }
  if (old.output.reported && next.output.reported) {
    if (pair.same) {
      return (
        <>
          <p className="muted">Both runs gave the same output.</p>
          <Output value={next.output.value} label={`Output of ${pair.step}`} />
        </>
      );
    }
    return <OutputDiff old={old.output.value} next={next.output.value} label={`Old and new output of ${pair.step}`} />;
  }
  return (
    <div className="two">
      <SideOutput side={old} label={`Old output of ${pair.step}`} />
      <SideOutput side={next} label={`New output of ${pair.step}`} />
    </div>
  );
}

/** `name` is null when there is only one side to tell apart. */
function SideMark({ name, side }: { readonly name: string | null; readonly side: StepSide | null }) {
  if (!side?.mark) return null;
  const words = markWords(side.mark);
  return (
    <span className="side-mark">
      <MarkSign mark={side.mark} />
      {name === null ? words.charAt(0).toUpperCase() + words.slice(1) : `${name} ${words}`}
    </span>
  );
}

const FOCUS_WORDS = { failed: "Goes wrong here first", differs: "First difference" } as const;

function StepSection({ pair, focus }: { readonly pair: StepPair; readonly focus: keyof typeof FOCUS_WORDS | null }) {
  const both = pair.old !== null && pair.new !== null;
  return (
    <li>
      <details className={focus ? `step-pair step-pair-${focus}` : "step-pair"} open={focus !== null}>
        <summary>
          <h3>{pair.step}</h3>
          {focus && <span className="focus-word">{FOCUS_WORDS[focus]}</span>}
          <span className="side-marks">
            <SideMark name={both ? "Old" : null} side={pair.old} />
            <SideMark name={both ? "New" : null} side={pair.new} />
            {both && <span className="muted">{pair.same ? "Same output" : "Different output"}</span>}
          </span>
        </summary>
        <div className="step-pair-body">
          <div className={both ? "two" : undefined}>
            {pair.old && <Checks side={pair.old} />}
            {pair.new && <Checks side={pair.new} />}
          </div>
          <Outputs pair={pair} />
        </div>
      </details>
    </li>
  );
}

export function StepPairs({ pair }: { readonly pair: Pair }) {
  return (
    <ol className="step-pairs">
      {pair.steps.map((item) => (
        <StepSection key={item.step} pair={item} focus={item.step === pair.focus ? pair.why : null} />
      ))}
    </ol>
  );
}
