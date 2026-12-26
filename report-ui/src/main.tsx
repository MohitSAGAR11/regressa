import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.tsx";
import { Problem } from "./components/Problem.tsx";
import { toReport } from "./lib/model.ts";
import { applyStoredTheme } from "./lib/theme.ts";
import type { ReportData } from "./types.ts";
import "./styles/base.css";
import "./styles/layout.css";
import "./styles/range.css";
import "./styles/flow.css";
import "./styles/table.css";
import "./styles/case.css";
import "./styles/about.css";
import "./styles/print.css";

applyStoredTheme();

/** The data is written by Regressa itself, so its shape is trusted; the texts inside it are not. */
const readData = () => JSON.parse(document.getElementById("regressa-data")?.textContent ?? "") as ReportData;

const root = createRoot(document.getElementById("root") ?? document.body);
try {
  const report = toReport(readData());
  root.render(
    <StrictMode>
      <Problem.Boundary>
        <App report={report} />
      </Problem.Boundary>
    </StrictMode>,
  );
} catch (error) {
  root.render(<Problem error={error} />);
}
