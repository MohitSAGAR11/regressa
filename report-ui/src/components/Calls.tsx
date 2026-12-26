/** Everything one run reported, in order: steps, tool calls, model calls and errors. */
import { type ReactNode, useState } from "react";
import { count, duration, preview, usd, visible } from "../lib/format.ts";
import type { Event } from "../lib/names.ts";
import type { Json, ModelCallEvent, ToolEvent, Trial, Usage } from "../types.ts";
import { Output } from "./Output.tsx";

/** Its content is only put on the page when opened; a run can hold a hundred long prompts. */
function Expandable({ summary, children }: { readonly summary: ReactNode; readonly children: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <details open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>{summary}</summary>
      {open && <div className="call-body">{children}</div>}
    </details>
  );
}

function Labelled({ label, value }: { readonly label: string; readonly value: Json }) {
  return (
    <>
      <h5>{label}</h5>
      {value === null ? <p className="empty">Not recorded</p> : <Output value={value} label={label} />}
    </>
  );
}

const tokens = (usage: Usage): string =>
  `${count(usage.input_tokens)} tokens in, ${count(usage.output_tokens)} out${usage.usd > 0 ? `, ${usd(usage.usd)}` : ""}`;

function ToolCall({ event }: { readonly event: ToolEvent }) {
  return (
    <Expandable
      summary={
        <>
          Tool <code>{visible(event.tool)}</code> <span className="muted">{event.args !== null && preview(event.args, 60)}</span>
        </>
      }
    >
      <Labelled label="Arguments" value={event.args} />
      <Labelled label="Result" value={event.result} />
    </Expandable>
  );
}

function ModelCall({ event }: { readonly event: ModelCallEvent }) {
  return (
    <Expandable
      summary={
        <>
          Model <code>{visible(event.model)}</code>{" "}
          <span className="muted">
            {event.status !== 200 && <strong className="tone-bad">HTTP {event.status}, </strong>}
            {tokens(event.usage)}, {duration(event.duration_ms)}
          </span>
        </>
      }
    >
      <Labelled label="Request" value={event.request} />
      <Labelled label="Response" value={event.response} />
    </Expandable>
  );
}

function EventItem({ event }: { readonly event: Event }) {
  switch (event.kind) {
    case "tool":
      return <ToolCall event={event} />;
    case "model_call":
      return <ModelCall event={event} />;
    case "step":
      return (
        <p>
          Step <code>{event.step}</code> <span className="muted">reported its output</span>
        </p>
      );
    case "usage":
      return <p>Usage <span className="muted">{tokens(event.usage)}</span></p>;
    case "error":
      return (
        <p>
          Error <span className="muted">{event.retryable ? "(an outage or rate limit)" : ""}</span> {preview(event.error, 400)}
        </p>
      );
  }
}

export function Calls({ trial }: { readonly trial: Trial }) {
  if (trial.events.length === 0) return <p className="empty">This run reported nothing.</p>;
  return (
    <ol className="calls">
      {trial.events.map((event, index) => (
        <li key={index}>
          <EventItem event={event} />
        </li>
      ))}
    </ol>
  );
}
