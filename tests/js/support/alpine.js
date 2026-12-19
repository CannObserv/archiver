/*jslint browser */
/**
 * Boot the REAL main.js and the REAL vendored Alpine on a fixture, and return
 * once Alpine has initialised it (archiver#681).
 *
 * Under happy-dom, Alpine initialises new DOM from its MutationObserver, whose
 * callback is a microtask: it runs before any timer, however loaded the CPU.
 * By the time `import()` resolves, every root already has its scope, so a
 * fixed sleep never waited on anything. It only hid the one failure that
 * matters: if the observer stops delivering, nothing initialises, and `$data`
 * hands back an empty scope that fails later as `undefined`, far from the
 * cause. This waits a few macrotask ticks. Ticks, not milliseconds, because
 * load slows a tick but does not reorder one. If a root is still bare after
 * that, it fails here and names it.
 */
import { expect } from "vitest";

// Init lands before the first tick. The slack covers async init paths
// nobody has seen yet, in ticks, so CPU load cannot use it up.
const MAX_TICKS = 10;

// Context for the failure message: the last boot that initialised, and
// errors the window caught (happy-dom catches a throw in a timer callback
// and fires `error` on the window; the test does not fail).
let lastHealthy = "none in this file";
const windowErrors = [];
window.addEventListener("error", function (event) {
    windowErrors.push(String(event.message || event.error));
});

function tick() {
    return new Promise(function (resolve) { setTimeout(resolve, 0); });
}

// Roots Alpine should have initialised: an x-ignore subtree is skipped by
// design, so a root inside one stays bare and is no sign of a dead observer.
function bareRoots() {
    return Array.from(document.querySelectorAll("[x-data]")).filter(function (el) {
        return !el._x_dataStack && !el.closest("[x-ignore]");
    });
}

function describeRoot(el) {
    return el.id ? "#" + el.id : "<" + el.tagName.toLowerCase() + ' x-data="' + el.getAttribute("x-data") + '">';
}

function testName() {
    return expect.getState().currentTestName || "(outside a test)";
}

/**
 * Wait until Alpine has initialised every x-data root in the document.
 *
 * Throws, naming the bare roots, if any is still bare after MAX_TICKS.
 */
export async function alpineReady() {
    let bare = [];
    for (let i = 0; i < MAX_TICKS; i += 1) {
        await tick();
        bare = bareRoots();
        if (!bare.length) {
            lastHealthy = testName();
            return;
        }
    }
    throw new Error(
        "Alpine never initialised " + bare.length + " x-data root(s): "
        + bare.map(describeRoot).join(", ")
        + ". Its MutationObserver has stopped delivering (archiver#681)."
        + " Last boot that initialised: " + lastHealthy + "."
        + " Window errors so far: " + (windowErrors.length ? windowErrors.join(" | ") : "none") + "."
    );
}

/**
 * Put `html` in the body, load main.js and Alpine (cached after the first
 * call in a file), and wait for Alpine to initialise it.
 *
 * Returns the first x-data root's `$data`, or null if the fixture has none.
 */
export async function bootAlpine(html) {
    document.body.innerHTML = html;
    await import("../../../src/dashboard/static/main.js");
    await import("../../../src/dashboard/static/vendor/alpine.min.js");
    await alpineReady();
    const root = document.querySelector("[x-data]");
    return root ? window.Alpine.$data(root) : null;
}
