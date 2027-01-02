import assert from "node:assert/strict";
import { test } from "node:test";
import { loadWithStubs, stubJsxRuntime } from "./helpers/module-stubs.ts";

for (const channel of ["main", "development"]) {
  test("NYX update card shows the installed " + channel + " branch", () => {
    const { NyxUpdateControl } = loadWithStubs<{ NyxUpdateControl: () => unknown }>(
      new URL("../src/features/settings/components/nyx-update-control.tsx", import.meta.url),
      {
        "react/jsx-runtime": stubJsxRuntime(),
        react: { useEffect() {} },
        "@/components/ui/button": { Button: "button" },
        "@/features/auth": { useIsAccountOwner: () => true },
        "@/hooks/use-nyx-updates": {
          localNyx: () => true,
          useNyxUpdates: () => ({ status: { channel, current: "a".repeat(40) } }),
        },
        "./nyx-changelog": { NyxChangelog: "notes" },
      },
    );
    const card = JSON.stringify(NyxUpdateControl());
    assert.ok(card.includes("Nyx-Reloaded / "));
    assert.ok(card.includes(JSON.stringify(channel)));
    assert.ok(!card.includes(JSON.stringify(channel === "main" ? "development" : "main")));
  });
}
