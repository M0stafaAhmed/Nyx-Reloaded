import { Button } from "@/components/ui/button";
import { useIsAccountOwner } from "@/features/auth";
import { localNyx, useNyxUpdates } from "@/hooks/use-nyx-updates";
import { useEffect } from "react";
import { NyxChangelog } from "./nyx-changelog";

export function NyxUpdateControl() {
  const owner = useIsAccountOwner();
  const { status, busy, error, request } = useNyxUpdates();
  const enabled = owner && localNyx();
  useEffect(() => {
    if (enabled) void request();
  }, [enabled, request]);
  if (!enabled) return null;
  const pending = status?.pending;
  const latest = status?.latest;
  const previous = status?.previous;
  const current = status?.current;
  const available = latest && latest !== current && !pending && !error;
  const reviewTarget = pending?.target ?? (available ? latest : current);
  const message = busy === "check" ? "Checking GitHub…" :
    busy === "cancel" ? "Cancelling…" :
    busy ? "Verifying the selected revision…" :
    pending ? `${pending.rollback ? "Rollback" : "Update"} to ${pending.target.slice(0, 8)} scheduled` :
    error ? "Update check needs attention" :
    available ? `Update available · ${latest.slice(0, 8)}` :
    latest ? "NYX is up to date" : "NYX updates";
  return (
    <section aria-label="NYX updates" data-settings-label="NYX updates"
      className="flex flex-col gap-3 rounded-xl border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-col gap-1">
          <h3 className="text-sm font-semibold" aria-live="polite">{message}</h3>
          <div className="text-xs text-muted-foreground">
            Nyx-Reloaded / {status?.channel ?? "…"}{current && <> · Installed <code>{current.slice(0, 8)}</code></>}
          </div>
        </div>
        <Button size="sm" variant="outline" disabled={!!busy} onClick={() => void request("check")}>
          {pending ? "Refresh status" : "Check for updates"}
        </Button>
      </div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {status?.last && (
        <p className={status.last.failed ? "text-xs text-destructive" : "text-xs text-muted-foreground"}>
          Last launch · {status.last.message}
        </p>
      )}
      {(available || pending || previous) && (
        <p className="text-sm text-muted-foreground">
          {pending
            ? "Finish your work, stop NYX, then open it again with Start-NYX. Keep the launcher open until the server is ready."
            : "Changes apply the next time you start NYX. Your current session keeps running."}
          {pending?.frontend && " The launcher will rebuild the interface."}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {available && <Button size="sm" disabled={!!busy} onClick={() => void request("queue", latest)}>
          Install on next start
        </Button>}
        {pending && <Button size="sm" variant="outline" disabled={!!busy}
          onClick={() => void request("cancel", pending.target)}>Cancel scheduled change</Button>}
        {previous && !pending && <Button size="sm" variant="outline" disabled={!!busy}
          onClick={() => void request("rollback", previous)}>Roll back to {previous.slice(0, 8)} on next start</Button>}
        {status?.checked && !pending && <span className="text-xs text-muted-foreground">
          Checked {new Date(status.checked).toLocaleString()}
        </span>}
      </div>
      {current && reviewTarget && (
        <NyxChangelog
          key={`${current}-${reviewTarget}-${pending ? "scheduled" : "checked"}`}
          current={current}
          target={reviewTarget}
          rollback={!!pending?.rollback}
        />
      )}
    </section>
  );
}
