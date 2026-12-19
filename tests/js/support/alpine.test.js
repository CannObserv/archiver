/*jslint browser */
/**
 * The shared Alpine boot (archiver#681): it returns once Alpine has
 * initialised every x-data root, and when Alpine never does, it fails and
 * says so. Before #681, each file slept a fixed 100 ms and handed back
 * whatever `$data` held then. With a dead MutationObserver that was an empty
 * scope, so seven tests failed one after another with `undefined`, and
 * nothing said why.
 */
import { describe, it, expect, afterEach } from "vitest";
import { bootAlpine } from "./alpine.js";

const NESTED = `
  <form id="outer" x-data="{ outer: 1 }">
    <div id="inner" x-data="{ inner: 2 }"></div>
  </form>`;

describe("bootAlpine", function () {
    afterEach(function () {
        window.Alpine.startObservingMutations();
        document.body.innerHTML = "";
    });

    it("returns the first root's data once every root has initialised", async function () {
        const data = await bootAlpine(NESTED);

        expect(data.outer).toBe(1);
        expect(window.Alpine.$data(document.getElementById("inner")).inner).toBe(2);
    });

    it("returns null for a fixture with no x-data root", async function () {
        expect(await bootAlpine("<p>static</p>")).toBe(null);
    });

    it("does not wait on a root inside x-ignore, which Alpine skips by design", async function () {
        const data = await bootAlpine(`
          <div id="live" x-data="{ live: 1 }">
            <div x-ignore><div id="skipped" x-data="{ skipped: 1 }"></div></div>
          </div>`);

        expect(data.live).toBe(1);
        expect(document.getElementById("skipped")._x_dataStack).toBe(undefined);
    });

    it("fails, naming the root and the cause, when Alpine never initialises it", async function () {
        await bootAlpine("<p>warm</p>");
        window.Alpine.stopObservingMutations();

        await expect(bootAlpine(NESTED)).rejects.toThrow(
            /never initialised 2 x-data root\(s\): #outer, #inner.*MutationObserver/s
        );
    });
});
