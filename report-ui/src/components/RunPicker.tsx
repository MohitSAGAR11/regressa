/** Every run of one case on one side. Picking one shows it below, and puts it in the address. */
import { duration } from "../lib/format.ts";
import { failedStep, markOf } from "../lib/model.ts";
import type { Trial } from "../types.ts";
import { MarkSign, markWords } from "./marks.tsx";

interface Props {
  /** null when there is only one side, so the section heading says enough. */
  readonly label: string | null;
  readonly trials: readonly Trial[];
  readonly picked: Trial | null;
  readonly steps: readonly string[];
  readonly linkTo: (trial: number) => string;
}

function outcome(trial: Trial, steps: readonly string[]): string {
  const step = steps.length > 1 ? failedStep(trial, steps) : null;
  if (trial.status === "failed") return "crashed or ran out of time";
  return step === null ? markWords(markOf(trial)) : `failed at ${step}`;
}

export function RunPicker({ label, trials, picked, steps, linkTo }: Props) {
  return (
    <div className="runs">
      {label !== null && <h3>{label}</h3>}
      {trials.length === 0 ? (
        <p className="empty">No runs</p>
      ) : (
        <ul>
          {trials.map((trial) => (
            <li key={trial.key.trial}>
              <a href={linkTo(trial.key.trial)} aria-current={trial === picked ? "true" : undefined}>
                <MarkSign mark={markOf(trial)} />
                <span>
                  Run {trial.key.trial + 1} <span className="muted">{outcome(trial, steps)}</span>
                </span>
                <span className="muted run-time">{duration(trial.duration_ms)}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
