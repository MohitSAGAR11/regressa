import { shortCommit } from "../lib/format.ts";
import type { VersionInfo } from "../types.ts";

export const sideWord = (version: VersionInfo): string => (version.side === "base" ? "Old" : "New");

/** "main 8f41c2d", with what makes this version differ from its commit. */
export function VersionName({ version }: { readonly version: VersionInfo }) {
  const env = Object.entries(version.env);
  return (
    <>
      <strong>{version.label}</strong>
      {version.commit !== null && <code className="muted"> {shortCommit(version.commit)}</code>}
      {version.dirty && <span className="muted"> with uncommitted changes</span>}
      {env.map(([name, value]) => (
        <code key={name} className="setting">
          {name}={value}
        </code>
      ))}
    </>
  );
}
