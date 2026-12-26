import { useEffect } from "react";
import { Header } from "./components/Header.tsx";
import { date } from "./lib/format.ts";
import type { Report } from "./lib/model.ts";
import type { Route } from "./lib/route.ts";
import { useRoute } from "./lib/useRoute.ts";
import { headline } from "./lib/words.ts";
import { About } from "./views/About.tsx";
import { CaseView } from "./views/CaseView.tsx";
import { Overview } from "./views/Overview.tsx";

function View({ route, report }: { readonly route: Route; readonly report: Report }) {
  if (route.view === "about") return <About report={report} />;
  if (route.view === "case") return <CaseView report={report} route={route} />;
  return <Overview report={report} filters={route.filters} />;
}

const titleOf = (route: Route, report: Report): string => {
  if (route.view === "about") return "About this run";
  if (route.view === "case") return route.id;
  const { lead, rest } = headline(report.data);
  return `${lead}: ${rest}`;
};

export function App({ report }: { readonly report: Report }) {
  const route = useRoute();
  const { data } = report;
  const title = titleOf(route, report);
  useEffect(() => {
    document.title = `${title} · Regressa`;
  }, [title]);
  return (
    <>
      <a className="skip" href="#main" onClick={skipToMain}>
        Skip to the report
      </a>
      <Header view={route.view} />
      <main className="page" id="main">
        <View route={route} report={report} />
      </main>
      <footer className="page footer">
        <p>
          Made by Regressa {data.regressa_version} on{" "}
          <time dateTime={data.generated_at}>{date(data.generated_at)}</time>. Everything is inside this file; it loads
          nothing from the network.
        </p>
      </footer>
    </>
  );
}

/** The part after # is the address of a view here, so this link must not change it. */
function skipToMain(event: React.MouseEvent): void {
  event.preventDefault();
  document.querySelector<HTMLElement>("h1")?.focus();
}
