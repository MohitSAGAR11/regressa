import { ABOUT_LINK, overviewLink, type Route } from "../lib/route.ts";
import { useTheme } from "../lib/theme.ts";

export function Header({ view }: { readonly view: Route["view"] }) {
  const [theme, toggle] = useTheme();
  const current = (name: Route["view"]) => (view === name ? "page" : undefined);
  return (
    <header className="topbar">
      <div className="page topbar-row">
        <span className="wordmark">Regressa</span>
        <nav aria-label="Report">
          <a href={overviewLink()} aria-current={current("overview")}>
            Result
          </a>
          <a href={ABOUT_LINK} aria-current={current("about")}>
            About this run
          </a>
        </nav>
        <button type="button" className="quiet theme" onClick={toggle}>
          {theme === "dark" ? "Light theme" : "Dark theme"}
        </button>
      </div>
    </header>
  );
}
