import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import type { Plugin } from "vite";

const PLACEHOLDER = "__REGRESSA_DATA__";
const TEMPLATE = resolve(import.meta.dirname, "../src/regressa/report/template.html");

const sha256 = (text: string) => `'sha256-${createHash("sha256").update(text, "utf8").digest("base64")}'`;

/** Only the inlined script and style may run, and nothing may be fetched. */
const policy = (script: string, style: string) =>
  [
    "default-src 'none'",
    `script-src ${sha256(script)}`,
    `style-src ${sha256(style)}`,
    "font-src data:",
    "base-uri 'none'",
    "form-action 'none'",
    "require-trusted-types-for 'script'",
    "trusted-types 'none'",
  ].join("; ");

const licenses = () => {
  const read = (path: string) => readFileSync(resolve(import.meta.dirname, "node_modules", path), "utf8").trim();
  const text = [
    "This page contains React and the Atkinson Hyperlegible Next font.",
    `React:\n${read("react/LICENSE")}`,
    `Atkinson Hyperlegible Next: SIL Open Font License 1.1, https://openfontlicense.org\n${
      read("@fontsource-variable/atkinson-hyperlegible-next/LICENSE").split("\n")[0]
    }`,
  ].join("\n\n");
  return `<!--\n${text.replaceAll("--", "- -")}\n-->`;
};

/** Puts the script, style and font into one HTML file and writes it where Python finds it. */
export function singleFile(): Plugin {
  return {
    name: "regressa-single-file",
    apply: "build",
    enforce: "post",
    writeBundle(_options, bundle) {
      const files = Object.values(bundle);
      const page = files.find((file) => file.fileName === "index.html");
      const chunks = files.filter((file) => file.type === "chunk");
      const styles = files.filter((file) => file.type === "asset" && file.fileName.endsWith(".css"));
      const [chunk] = chunks;
      const [sheet] = styles;
      if (page?.type !== "asset" || sheet?.type !== "asset" || !chunk || files.length !== 3) {
        throw new Error(`expected one page, one script and one style, got: ${files.map((f) => f.fileName).join(", ")}`);
      }
      const script = chunk.code.trim().replaceAll("</script", "<\\/script").replaceAll("<!--", "<\\!--");
      const style = String(sheet.source).trim();
      const html = String(page.source)
        .replace(/\s*<script type="module"[^>]*><\/script>/, "")
        .replace(/\s*<link rel="stylesheet"[^>]*>/, "")
        .replace("<!-- licenses -->", licenses)
        .replace("<!-- policy -->", () => `<meta http-equiv="Content-Security-Policy" content="${policy(script, style)}">`)
        .replace("</head>", () => `<style>${style}</style>\n</head>`)
        .replace("</body>", () => `<script type="module">${script}</script>\n</body>`);
      if (html.split(PLACEHOLDER).length !== 2) throw new Error(`${PLACEHOLDER} must appear exactly once`);
      writeFileSync(TEMPLATE, html.endsWith("\n") ? html : `${html}\n`);
      this.info(`template.html: ${(Buffer.byteLength(html) / 1024).toFixed(0)} KB`);
    },
  };
}

/** During development, shows fixtures/<name>.json for /?fixture=<name>. */
export function devFixture(): Plugin {
  return {
    name: "regressa-dev-fixture",
    apply: "serve",
    transformIndexHtml(html, context) {
      const query = new URL(context.originalUrl ?? "/", "http://localhost").searchParams;
      const name = (query.get("fixture") ?? "rerank-broke").replaceAll(/[^a-z-]/g, "");
      const json = readFileSync(resolve(import.meta.dirname, "fixtures", `${name}.json`), "utf8");
      return html.replace(PLACEHOLDER, () => json.replaceAll("<", "\\u003c"));
    },
  };
}
