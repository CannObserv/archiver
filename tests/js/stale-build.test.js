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

/*
 * archiver#589: a partial - anything but a boosted GET - whose response says it
 * was rendered by another build than the page's own <head>. The swap goes
 * ahead (the write has happened; a reload behind the operator would drop
 * unsaved input); the page shows one warning toast with a Reload action, once
 * per page load. The response names its build in `X-Archiver-Build`;
 * `htmx:afterRequest` fires for every outcome, 204s and aborts included.
 */
describe("a partial from another build (archiver#589)", function () {
    let flashes;

    function onFlash(ev) {
        flashes.push(ev.detail);
    }

    function xhrWith(headers) {
        return {
            getResponseHeader: function (name) {
                var key = Object.keys(headers).find(function (k) {
                    return k.toLowerCase() === name.toLowerCase();
                });
                return key === undefined ? null : headers[key];
            }
        };
    }

    // What htmx hands htmx:afterRequest for a request it made from `elt`.
    function afterRequest(overrides, headers) {
        var elt = document.createElement("div");
        document.body.appendChild(elt);
        var detail = Object.assign({
            boosted: false,
            requestConfig: { verb: "get" },
            xhr: xhrWith(headers === undefined ? { "X-Archiver-Build": NEW } : headers),
            pathInfo: { requestPath: "/dashboard/x", responsePath: "/dashboard/x" }
        }, overrides);
        elt.dispatchEvent(new CustomEvent("htmx:afterRequest", {
            detail: detail,
            bubbles: true,
            cancelable: true
        }));
    }

    beforeEach(function () {
        flashes = [];
        document.documentElement.removeAttribute("data-build-toast");
        document.addEventListener("showFlash", onFlash);
    });

    afterEach(function () {
        document.removeEventListener("showFlash", onFlash);
    });

    it("shows one warning toast with the Reload action, and navigates nowhere", function () {
        afterRequest({});

        expect(flashes).toHaveLength(1);
        expect(flashes[0].level).toBe("warning");
        expect(flashes[0].action).toBe("reload");
        expect(flashes[0].body).toMatch(/updated/);
        expect(flashes[0].body).toMatch(/[Rr]eload/);
        expect(assign).not.toHaveBeenCalled();
    });

    it("names no build in the toast", function () {
        afterRequest({});

        expect(flashes[0].body).not.toContain(NEW);
        expect(flashes[0].body).not.toContain(OLD);
    });

    it("shows it once per page load, however many partials follow", function () {
        afterRequest({});
        afterRequest({});
        afterRequest({ requestConfig: { verb: "post" } });

        expect(flashes).toHaveLength(1);
    });

    it("stays once after a same-build boosted swap: the document is kept", function () {
        afterRequest({});
        // A boosted swap replaces <body> but keeps <html> and its attributes.
        document.body.innerHTML = "<main>next</main>";
        afterRequest({});

        expect(flashes).toHaveLength(1);
    });

    it("a boosted POST from another build toasts: #586 lets it swap", function () {
        afterRequest({ boosted: true, requestConfig: { verb: "post" } });

        expect(flashes).toHaveLength(1);
    });

    it("a 204 carries the header too, and toasts", function () {
        // A poll whose state is unchanged answers 204 and swaps nothing.
        afterRequest({ xhr: Object.assign(xhrWith({ "X-Archiver-Build": NEW }), { status: 204 }) });

        expect(flashes).toHaveLength(1);
    });

    describe("nothing", function () {
        function expectNothing() {
            expect(flashes).toHaveLength(0);
            expect(assign).not.toHaveBeenCalled();
            expect(document.documentElement.hasAttribute("data-build-toast")).toBe(false);
        }

        it("the same build", function () {
            afterRequest({}, { "X-Archiver-Build": OLD });
            expectNothing();
        });

        it("an empty header (outside a release)", function () {
            afterRequest({}, { "X-Archiver-Build": "" });
            expectNothing();
        });

        it("no header", function () {
            afterRequest({}, {});
            expectNothing();
        });

        it("an aborted request: no response, no headers", function () {
            afterRequest({ xhr: { getResponseHeader: function () { return null; } } });
            expectNothing();
        });

        it("no xhr on the detail", function () {
            afterRequest({ xhr: undefined });
            expectNothing();
        });

        it("a page loaded outside a release", function () {
            setPageBuild("");
            afterRequest({});
            expectNothing();
        });

        it("a page with no build <meta>", function () {
            setPageBuild(null);
            afterRequest({});
            expectNothing();
        });

        it("a boosted GET: #586 loads it whole, so no toast just before", function () {
            afterRequest({ boosted: true });
            expectNothing();
        });

        it("a boosted GET whatever the verb's case", function () {
            afterRequest({ boosted: true, requestConfig: { verb: "GET" } });
            expectNothing();
        });

        it("an HX-Redirect: htmx is already loading the next page whole", function () {
            afterRequest({}, { "X-Archiver-Build": NEW, "HX-Redirect": "/dashboard/info-items/1" });
            expectNothing();
        });
    });
});
