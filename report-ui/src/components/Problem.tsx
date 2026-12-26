import { Component, type ReactNode } from "react";

/** Shown instead of a blank page when the report cannot be drawn. */
export function Problem({ error }: { readonly error: unknown }) {
  return (
    <main className="page problem">
      <h1>This report cannot be shown</h1>
      <p>The file may be incomplete, or this browser may be too old. The results are still stored; make the report again with:</p>
      <pre className="command">regressa report</pre>
      <p className="muted">{String(error)}</p>
    </main>
  );
}

interface State {
  readonly error: unknown;
}

class Boundary extends Component<{ readonly children: ReactNode }, State> {
  override state: State = { error: null };

  static getDerivedStateFromError(error: unknown): State {
    return { error };
  }

  override render() {
    return this.state.error === null ? this.props.children : <Problem error={this.state.error} />;
  }
}

Problem.Boundary = Boundary;
