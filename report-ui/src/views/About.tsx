import type { ReactNode } from "react";
import { Prose } from "../components/Prose.tsx";
import { VersionName } from "../components/VersionLine.tsx";
import { count, date, duration, percent, plural, points, usd } from "../lib/format.ts";
import { isUsable, markOf, type Report, type Side } from "../lib/model.ts";
import { intervalWords, scoreWords, UNUSABLE_LIMIT } from "../lib/words.ts";
import type { AppConfig, Config, Trial } from "../types.ts";

type Item = readonly [string, ReactNode];

function Facts({ items, wide = false }: { readonly items: readonly Item[]; readonly wide?: boolean }) {
  return (
    <dl className={wide ? "facts facts-wide" : "facts"}>
      {items.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const names = (values: readonly string[]): ReactNode =>
  values.map((value, index) => (
    <span key={value}>
      {index > 0 && ", "}
      <code>{value}</code>
    </span>
  ));

function appFacts(app: AppConfig): readonly Item[] {
  const commands: readonly (readonly [string, string | null])[] = [
    ["Set up with", app.setup],
    ["Run with", app.run],
    ["Started with", app.start],
    ["Called at", app.url],
    ["Function", app.function],
    ["Python", app.python],
  ];
  const set = Object.entries(app.set).map(([key, value]) => `${key}=${value}`);
  return [
    ...commands.flatMap(([name, value]): readonly Item[] => (value === null ? [] : [[name, <code>{value}</code>]])),
    ...(set.length > 0 ? [["Fixed settings", names(set)] as const] : []),
    ...(app.env.length > 0 ? [["Passed on from the shell", names(app.env)] as const] : []),
  ];
}

const RECORDING: Record<NonNullable<Config["record"]>["mode"], string> = {
  live: "Recorded; every call went to the model",
  replay: "Replayed from recordings; no call went to the model",
  auto: "Replayed where a recording existed, and live for the rest",
};

function settingFacts(config: Config): readonly Item[] {
  const { limits, docker } = config;
  return [
    ["Runs of each case", count(config.trials)],
    ["Score that decides", scoreWordsOf(config)],
    ["Allowed drop", config.allowed_drop === 0 ? "None" : points(config.allowed_drop / 100)],
    ["Time limit for a run", duration(limits.seconds * 1000)],
    ["At the same time", plural(limits.parallel, "run")],
    ["Most model calls", count(limits.max_requests)],
    ...(limits.max_usd === null ? [] : [["Most money", usd(limits.max_usd)] as const]),
    ["Model calls", config.record ? RECORDING[config.record.mode] : "Not recorded"],
    ...(config.judge ? [["Judge model", <code>{config.judge.model}</code>] as const] : []),
    ["Isolation", docker ? <>Docker, <code>{docker.image}</code></> : "Separate process and folder for each run"],
  ];
}

const scoreWordsOf = (config: Config): string =>
  config.score === "pass_rate" ? "Runs that passed every check" : config.score === "f1" ? "F1" : config.score;

function RunsRow({ name, trials }: { readonly name: string; readonly trials: readonly Trial[] }) {
  const usable = trials.filter(isUsable);
  const passed = usable.filter((trial) => markOf(trial) === "passed").length;
  const unusable = trials.length - usable.length;
  return (
    <tr>
      <th scope="row">{name}</th>
      <td className="number">{count(trials.length)}</td>
      <td className="number">{count(passed)}</td>
      <td className="number">{count(usable.length - passed)}</td>
      <td className="number">
        {count(unusable)}
        {unusable > 0 && <span className="muted"> ({percent(unusable / trials.length)})</span>}
      </td>
    </tr>
  );
}

function RunsTable({ report }: { readonly report: Report }) {
  const of = (side: Side) => report.data.run.trials.filter((trial) => trial.key.side === side);
  return (
    <table className="metrics">
      <thead>
        <tr>
          <th scope="col">Version</th>
          {["Runs", "Passed", "Failed", "Not usable"].map((name) => (
            <th key={name} scope="col" className="number">
              {name}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {report.comparing && <RunsRow name="Old" trials={of("base")} />}
        <RunsRow name={report.comparing ? "New" : "This version"} trials={of("candidate")} />
      </tbody>
    </table>
  );
}

function Reached({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const { interval, base, candidate } = analysis.score;
  const allowed = run.config.allowed_drop === 0 ? "zero" : `a drop of ${points(run.config.allowed_drop / 100)}`;
  const errored = Math.max(0, ...Object.values(analysis.errored));
  const step = analysis.blame?.step;
  return (
    <ol className="reasoning">
      <li>
        A run counts as right when it passed every check. Runs hit by an outage or a rate limit are left out, because they
        say nothing about the app. {errored === 0 ? "None were left out here." : `At most ${percent(errored)} of a version's runs were left out.`}{" "}
        Above {percent(UNUSABLE_LIMIT)} there is no verdict{report.comparing && ", unless the rest still shows a clear drop"}.
      </li>
      {report.comparing && (
        <>
          <li>
            Runs are averaged within a case first, so every case weighs the same, and only cases that both versions have
            usable runs for are compared. The score that decides is {scoreWords(analysis)}: {percent(base)} before,{" "}
            {percent(candidate)} now.
          </li>
          <li>
            Two kinds of luck could explain a change. Other cases might not show it, so the cases are drawn again at
            random thousands of times. And runs of the same case differ, so the labels “old” and “new” are shuffled
            within each case just as often. The wider result of the two is the 95% interval
            {interval && `: here, ${intervalWords(interval)}`}.
          </li>
          <li>
            The result is FAIL when all of that interval is below {allowed}. A case marked “must pass” that used to pass
            and now fails every run also gives FAIL.
          </li>
          {report.steps.length > 1 && (
            <li>
              To find the step, each one is scored only on runs that were right up to it, so a late step is not blamed for
              what an earlier one lost. Several steps are tested, so each gets a wider interval. The first step whose whole
              interval is below zero is named: here, {step ? <code>{step}</code> : "there is none"}.
            </li>
          )}
        </>
      )}
      <li>
        Result: <strong>{analysis.verdict.result}</strong>. <Prose text={analysis.verdict.reasons.join(" ")} />
      </li>
    </ol>
  );
}

function Limits({ report }: { readonly report: Report }) {
  const { analysis, run } = report.data;
  const smallest = analysis.smallest_detectable_drop;
  return (
    <ul className="limits">
      <li>It covers only these {plural(run.cases.length, "case")}. Questions they do not ask are not tested.</li>
      {report.comparing && <li>It says where quality dropped, not why. Read the example runs to find the cause.</li>}
      {smallest !== null && (
        <li>“No drop found” does not mean “no drop”: one smaller than about {points(smallest)} would usually go unnoticed.</li>
      )}
      <li>A run is only as right as its checks. Something wrong that no check looks for counts as right.</li>
    </ul>
  );
}

export function About({ report }: { readonly report: Report }) {
  const { run, regressa_version } = report.data;
  return (
    <>
      <h1 tabIndex={-1}>About this run</h1>
      <section className="section" aria-labelledby="versions">
        <h2 id="versions">{report.comparing ? "What was compared" : "What was tested"}</h2>
        <Facts
          items={[
            ...run.versions.map((version): Item => [
              report.comparing ? (version.side === "base" ? "Old version" : "New version") : "Version",
              <VersionName key={version.side} version={version} />,
            ]),
            ["Started", <time key="t" dateTime={run.created_at}>{date(run.created_at)}</time>],
            ["Run ID", <code key="id">{run.id}</code>],
            ["Regressa", regressa_version],
          ]}
        />
        <RunsTable report={report} />
      </section>
      <section className="section reading" aria-labelledby="reached">
        <h2 id="reached">How the result was reached</h2>
        <Reached report={report} />
      </section>
      <section className="section reading" aria-labelledby="limits">
        <h2 id="limits">What this does not prove</h2>
        <Limits report={report} />
      </section>
      <section className="section" aria-labelledby="settings">
        <h2 id="settings">Settings</h2>
        <Facts
          wide
          items={[
            ["Steps", report.steps.length > 1 ? names(report.steps) : "Only the final answer"],
            ...appFacts(run.config.app),
            ...settingFacts(run.config),
          ]}
        />
      </section>
    </>
  );
}
