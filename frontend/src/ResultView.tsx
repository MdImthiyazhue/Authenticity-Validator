import { type ReactNode, useState } from "react";
import type { Check, Verdict } from "./types";
import { StatusIcon, VERDICTS } from "./ui";

const GROUPS: [Check["group"], string][] = [
  ["registry", "Institution's record"],
  ["signature", "Security code"],
  ["design", "Seals and signatures"],
  ["file", "The file itself"],
];

export function VerdictBanner({ verdict, title, summary }: { verdict: Verdict; title: string; summary: string }) {
  const { tone, icon: Icon } = VERDICTS[verdict];
  return (
    <section className={`verdict ${tone}`} role="status">
      <Icon aria-hidden />
      <h1>{title}</h1>
      <p>{summary}</p>
    </section>
  );
}

/** The certificate beside its evidence. Pointing at either one highlights the other. */
export function ResultView({ checks, pages, children }: { checks: Check[]; pages: string[]; children?: ReactNode }) {
  const [active, setActive] = useState<string | null>(null);
  return (
    <div className="result">
      <div className="document">
        {pages.length === 0 && <p className="soft">The uploaded pages have been deleted. The findings are kept.</p>}
        {pages.map((src, number) => (
          <div key={src} className={`sheet ${active ? "focused" : ""}`}>
            <img src={src} alt={`Uploaded certificate, page ${number + 1}`} />
            {checks.flatMap((check) =>
              check.regions
                .filter((region) => region.page === number)
                .map(({ box: [x0, y0, x1, y1] }, i) => (
                  <button
                    key={`${check.id}-${i}`}
                    type="button"
                    // The list beside the page already gives keyboard and screen-reader users every finding.
                    tabIndex={-1}
                    aria-hidden
                    title={`${check.title}: ${check.detail}`}
                    className={`region ${check.status} ${active === check.id ? "active" : ""}`}
                    style={{
                      left: `calc(${x0 * 100}% - 4px)`,
                      top: `calc(${y0 * 100}% - 4px)`,
                      width: `calc(${(x1 - x0) * 100}% + 8px)`,
                      height: `calc(${(y1 - y0) * 100}% + 8px)`,
                    }}
                    onMouseEnter={() => setActive(check.id)}
                    onMouseLeave={() => setActive(null)}
                    onClick={() => {
                      setActive(check.id);
                      document.getElementById(`check-${check.id}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
                    }}
                  />
                )),
            )}
          </div>
        ))}
      </div>
      <div className="stack">
        <section className="panel checks" aria-label="Findings">
          {GROUPS.map(([group, title]) => {
            const items = checks.filter((c) => c.group === group);
            if (!items.length) return null;
            return [
              <h2 key={`${group}-title`}>{title}</h2>,
              <ul key={group}>
                {items.map((check) => (
                  <li
                    key={check.id}
                    id={`check-${check.id}`}
                    className={active === check.id ? "active" : undefined}
                    onMouseEnter={() => check.regions.length && setActive(check.id)}
                    onMouseLeave={() => setActive(null)}
                  >
                    <StatusIcon status={check.status} />
                    <div>
                      <strong>{check.title}</strong>
                      {check.found && <span className="found">{check.found}</span>}
                      <small>{check.detail}</small>
                      {check.expected && check.status !== "pass" && <small>Record says: {check.expected}</small>}
                    </div>
                  </li>
                ))}
              </ul>,
            ];
          })}
        </section>
        {children}
      </div>
    </div>
  );
}
