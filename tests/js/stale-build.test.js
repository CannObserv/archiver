/*jslint browser */
/**
 * Tests for stale-build.js (archiver#586).
 *
 * A boosted navigation swaps only `<body>` and `<title>`, so a tab left open
 * across a deploy keeps the old release's `<head>` - its CSS and its JS - for
 * every in-app link it follows. The listener compares the build the page was
 * loaded by (its own `<meta name="archiver-build">`) with the build that
 * rendered the response, and on a boosted GET that crosses a deploy it cancels
 * the swap and loads the response URL as a whole document instead.
 *
 * The htmx details are simulated here, as in htmx-errors.test.js: the contract
 * is which fields the listener reads (`boosted`, `requestConfig.verb`,
 * `serverResponse`, `pathInfo`) and that it cancels through preventDefault.
 * stale-build-htmx.test.js holds the same rule to the real library.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";

// Importing the module runs the IIFE once, attaching its document listener.
import "../../src/dashboard/static/stale-build.js";

var OLD = "aaaaaaaaaaaa";
var NEW = "bbbbbbbbbbbb";

// A response rendered by base.html (or the boosted error page) under `build`.
function page(build) {
    return "<!DOCTYPE html><html><head><title>Next</title>"
        + "<meta name=\"archiver-build\" content=\"" + build + "\">"
        + "</head><body><main>next page</main></body></html>";
}

function setPageBuild(build) {
    document.head.innerHTML = build === null
        ? ""
        : "<meta name=\"archiver-build\" content=\"" + build + "\">";
}

// What htmx hands htmx:beforeSwap for a request it made from `elt`.
function detailFor(overrides) {
    return Object.assign({
        boosted: true,
        isError: false,
        shouldSwap: true,
        serverResponse: page(NEW),
        requestConfig: { verb: "get" },
        pathInfo: {
            requestPath: "/dashboard/domains",
            finalRequestPath: "/dashboard/domains",
            responsePath: "/dashboard/domains",
            anchor: undefined
        }
    }, overrides);
}

// Dispatch as htmx does: on the requesting element, bubbling, cancelable.
function beforeSwap(detail) {
    var elt = document.createElement("a");
    document.body.appendChild(elt);
    var ev = new CustomEvent("htmx:beforeSwap", {
        detail: detail,
        bubbles: true,
        cancelable: true
    });
    var proceed = elt.dispatchEvent(ev);
    return { swapped: proceed, ev: ev };
}

let assign;

beforeEach(function () {
    document.body.innerHTML = "";
    setPageBuild(OLD);
    assign = vi.spyOn(window.location, "assign").mockImplementation(function () {
        return undefined;
    });
});

afterEach(function () {
    assign.mockRestore();
    document.head.innerHTML = "";
});

describe("a boosted GET that crosses a deploy", function () {
    it("cancels the swap and loads the response URL as a document", function () {
        var result = beforeSwap(detailFor({}));

        expect(result.swapped).toBe(false);
        expect(assign).toHaveBeenCalledTimes(1);
        expect(assign).toHaveBeenCalledWith("/dashboard/domains");
    });

    it("goes where a redirect landed, not where the link pointed", function () {
        var result = beforeSwap(detailFor({
            pathInfo: {
                requestPath: "/dashboard/old",
                finalRequestPath: "/dashboard/old",
                responsePath: "/dashboard/new?page=2"
            }
        }));

        expect(result.swapped).toBe(false);
        expect(assign).toHaveBeenCalledWith("/dashboard/new?page=2");
    });

    it("falls back to the request path when htmx has no response path", function () {
        beforeSwap(detailFor({
            pathInfo: { requestPath: "/dashboard/a", finalRequestPath: "/dashboard/a?q=x" }
        }));

        expect(assign).toHaveBeenCalledWith("/dashboard/a?q=x");
    });

    it("keeps the link's #anchor", function () {
        beforeSwap(detailFor({
            pathInfo: {
                requestPath: "/dashboard/x",
                finalRequestPath: "/dashboard/x",
                responsePath: "/dashboard/x",
                anchor: "notes"
            }
        }));

        expect(assign).toHaveBeenCalledWith("/dashboard/x#notes");
    });

    it("reloads for the new build's error page too, rather than swap it", function () {
        // htmx-errors.js would swap a boosted error in under the old <head>.
        var result = beforeSwap(detailFor({ isError: true, shouldSwap: false }));

        expect(result.swapped).toBe(false);
        expect(assign).toHaveBeenCalledWith("/dashboard/domains");
    });

    it("reads the verb case-insensitively", function () {
        var result = beforeSwap(detailFor({ requestConfig: { verb: "GET" } }));

        expect(result.swapped).toBe(false);
    });
});

describe("everything else swaps as before", function () {
    function expectSwap(detail) {
        var result = beforeSwap(detail);
        expect(result.swapped).toBe(true);
        expect(result.ev.defaultPrevented).toBe(false);
        expect(assign).not.toHaveBeenCalled();
    }

    it("the same build", function () {
        expectSwap(detailFor({ serverResponse: page(OLD) }));
    });

    it("a boosted POST: the write happened, and the next GET reloads", function () {
        // A form POST that 303s to a GET still reports the verb it was sent with.
        expectSwap(detailFor({ requestConfig: { verb: "post" } }));
    });

    it("a request that is not boosted (a poll, a row save, an hx-get fragment)", function () {
        expectSwap(detailFor({ boosted: false }));
    });

    it("a response with no build <meta> (a partial)", function () {
        expectSwap(detailFor({ serverResponse: "<div id=\"card\">fragment</div>" }));
    });

    it("a response rendered outside a release (an empty build)", function () {
        expectSwap(detailFor({ serverResponse: page("") }));
    });

    it("a page loaded outside a release (an empty build)", function () {
        setPageBuild("");
        expectSwap(detailFor({}));
    });

    it("a page with no build <meta> at all", function () {
        setPageBuild(null);
        expectSwap(detailFor({}));
    });

    it("a response with no body", function () {
        expectSwap(detailFor({ serverResponse: "" }));
    });

    it("a detail with no path to go to", function () {
        expectSwap(detailFor({ pathInfo: {} }));
    });
});
