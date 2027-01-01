import { Button } from "@/components/ui/button";
import { authFetch } from "@/features/auth";
import { ArrowDown01Icon, BookOpen01Icon } from "@hugeicons/core-free-icons";
import { HugeiconsIcon } from "@hugeicons/react";
import { useEffect, useId, useState } from "react";

type Release = {
  date: string;
  title: string;
  groups: { label: string; items: string[] }[];
};

type Notes = {
  current: string;
  target: string;
  releases: Release[];
};

function ReleaseNotes({ current, target }: { current: string; target: string }) {
  const [releases, setReleases] = useState<Release[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      const query = new URLSearchParams({ current, target });
      const response = await authFetch(
        `/api/nyx/updates/changelog?${query}`,
        { cache: "no-store", signal: controller.signal },
        { retryNetworkErrors: false },
      );
      const data: Notes & { detail?: string } = await response.json();
      if (!response.ok || data.current !== current || data.target !== target ||
          !Array.isArray(data.releases)) {
        throw new Error(typeof data.detail === "string" ? data.detail : "Could not load the release notes.");
      }
      if (!controller.signal.aborted) setReleases(data.releases);
    }
    load().catch((reason) => {
      if (!controller.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "Could not load the release notes.");
      }
    });
    return () => controller.abort();
  }, [current, target, attempt]);

  if (error) {
    return (
      <div className="flex flex-wrap items-center gap-2 text-sm" role="alert">
        <span>{error}</span>
        <Button size="sm" variant="outline" onClick={() => {
          setError("");
          setAttempt((value) => value + 1);
        }}>Retry</Button>
      </div>
    );
  }
  if (!releases) return <p role="status">Loading release notes…</p>;
  if (!releases.length) return <p role="status">No release notes were published for this version.</p>;

  return (
    <div className="divide-y">
      {releases.map(({ title, date, groups }) => (
        <article key={date + title} className="space-y-3 py-4 first:pt-1 last:pb-0">
          <header className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
            <h4 className="font-semibold">{title}</h4>
            <time className="text-xs text-muted-foreground" dateTime={date}>
              {new Date(date).toLocaleDateString(undefined, {
                day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
              })}
            </time>
          </header>
          {groups.map(({ label, items }) => (
            <div key={label} className="space-y-1.5">
              <h5 className={label === "Before updating"
                ? "text-xs font-semibold text-amber-700 dark:text-amber-300"
                : "text-xs font-semibold text-foreground"}>{label}</h5>
              <ul className="list-disc space-y-1 pl-5 leading-relaxed text-muted-foreground">
                {items.map((item, index) => <li key={index}>{item}</li>)}
              </ul>
            </div>
          ))}
        </article>
      ))}
    </div>
  );
}

export function NyxChangelog({ current, target, rollback }: {
  current: string;
  target: string;
  rollback: boolean;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [showInstalled, setShowInstalled] = useState(false);
  const installed = showInstalled || current === target;
  const selected = installed ? current : target;
  const heading = installed ? "Installed release history" :
    rollback ? "Version after rollback" : "What’s new in this update";

  return (
    <div className="min-w-0 border-t pt-2">
      <Button className="w-full justify-start gap-2 px-1" size="sm" variant="ghost"
        aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
        <HugeiconsIcon icon={BookOpen01Icon} aria-hidden="true" />
        Review changes
        <HugeiconsIcon icon={ArrowDown01Icon} aria-hidden="true"
          className={open ? "ml-auto rotate-180" : "ml-auto"} />
      </Button>
      <section id={id} aria-label="NYX changelog" hidden={!open}
        className="mt-2 min-w-0 space-y-3 rounded-lg bg-muted/40 p-4 text-sm [overflow-wrap:anywhere]">
        {open && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-xs font-medium text-muted-foreground">{heading}</h3>
              {current !== target && (
                <Button size="sm" variant="outline" onClick={() => setShowInstalled(!showInstalled)}>
                  {installed ? (rollback ? "View rollback notes" : "View update notes") : "Installed history"}
                </Button>
              )}
            </div>
            <ReleaseNotes key={selected} current={current} target={selected} />
          </>
        )}
      </section>
    </div>
  );
}
