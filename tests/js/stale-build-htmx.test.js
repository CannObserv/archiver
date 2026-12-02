/*jslint browser, node */
/**
 * stale-build.js against the real htmx 2.0.8 (archiver#586).
 *
 * stale-build.test.js states the listener's contract on simulated details;
 * this file holds the two claims that rest on the minified library:
 *
 *   - preventDefault on `htmx:beforeSwap` aborts the swap whatever another
 *     listener set `shouldSwap` to. htmx's triggerEvent runs the extension
 *     hooks only while the event is un-prevented, and handleAjaxResponse
 *     returns when it comes back false. So the order of stale-build.js and
 *     htmx-errors.js - which swaps a boosted error in - does not matter, and
 *     both are loaded here, with response-targets, as base.html loads them.
 *   - the fields the listener reads (`boosted`, `requestConfig.verb`,
 *     `serverResponse`, `pathInfo`) are where 2.0.8 puts them.
 *   - archiver#589: `htmx:afterRequest` fires for a partial's 200 and 204,
 *     after the swap, with the `xhr` whose `X-Archiver-Build` names the build;
 *     and for a boosted GET #586 cancelled, which must not toast.
 */
import { describe, it, expect, beforeAll, afterAll, beforeEach, afterEach, vi } from "vitest";
import { installHtmx, respond, resetSent, restoreGlobals, sent, settle } from "./support/htmx-harness.js";

var OLD = "aaaaaaaaaaaa";
var NEW = "bbbbbbbbbbbb";

function page(build, text) {
    return "<!DOCTYPE html><html><head><title>Next</title>"
        + "<meta name=\"archiver-build\" content=\"" + build + "\">"
        + "</head><body><main id=\"content\">" + text + "</main></body></html>";
}

// The harness answers 200 only; a boosted failure needs its status.
function fail(xhr, status, body) {
    xhr.status = status;
    xhr._headers = {};
    xhr.response = body;
    xhr.responseText = body;
    xhr.readyState = 4;
    xhr.onload();
}

let assign;

beforeAll(async function () {
    installHtmx();
    await import("../../src/dashboard/static/main.js");
    await import("../../src/dashboard/static/vendor/htmx-ext-response-targets.min.js");
    await import("../../src/dashboard/static/htmx-errors.js");
    await import("../../src/dashboard/static/flash.js");
    await import("../../src/dashboard/static/stale-build.js");
});

afterAll(restoreGlobals);

beforeEach(function () {
    resetSent();
    document.head.innerHTML = "<meta name=\"archiver-build\" content=\"" + OLD + "\">";
    document.body.setAttribute("hx-boost", "true");
    document.body.setAttribute("hx-ext", "response-targets");
    document.body.innerHTML = "<main id=\"content\">old page</main>"
        + "<a id=\"go\" href=\"/dashboard/domains\">Domains</a>"
        + "<form id=\"save\" method=\"post\" action=\"/dashboard/domains/x/notes\">"
        + "<button id=\"submit\" type=\"submit\">Save</button></form>"
        + "<div id=\"card\" hx-get=\"/dashboard/x/card\" hx-trigger=\"poke\""
        + " hx-swap=\"outerHTML\">old card</div>"
        + "<div id=\"flash-region\"></div>";
    document.documentElement.removeAttribute("data-build-toast");
    window.htmx.process(document.body);
    assign = vi.spyOn(window.location, "assign").mockImplementation(function () {
        return undefined;
    });
});

afterEach(async function () {
    assign.mockRestore();
    await settle();
});

function follow() {
    document.getElementById("go").click();
    expect(sent.length).toBe(1);
    return sent[0];
}

function content() {
    return document.getElementById("content").textContent;
}

describe("a boosted link, real htmx", function () {
    it("a new build's page is not swapped; the URL loads as a document", function () {
        respond(follow(), page(NEW, "new page"));

        expect(content()).toBe("old page");
        expect(assign).toHaveBeenCalledWith("/dashboard/domains");
    });

    it("a new build's error page is not swapped, though htmx-errors.js swaps boosted errors", function () {
        fail(follow(), 500, page(NEW, "Something went wrong"));

        expect(content()).toBe("old page");
        expect(assign).toHaveBeenCalledWith("/dashboard/domains");
    });

    it("the same build's page swaps as before", function () {
        respond(follow(), page(OLD, "new page"));

        expect(content()).toBe("new page");
        expect(assign).not.toHaveBeenCalled();
    });

    it("the same build's error page is still swapped in by htmx-errors.js", function () {
        fail(follow(), 404, page(OLD, "404 - Not Found"));

        expect(content()).toBe("404 - Not Found");
        expect(assign).not.toHaveBeenCalled();
    });
});

describe("a boosted form POST, real htmx", function () {
    it("swaps a new build's response: the write has happened", function () {
        document.getElementById("submit").click();
        expect(sent.length).toBe(1);
        respond(sent[0], page(NEW, "saved"));

        expect(content()).toBe("saved");
        expect(assign).not.toHaveBeenCalled();
    });
});

function toasts() {
    return Array.from(document.querySelectorAll("#flash-region .flash"));
}

// Fire the card's own trigger: one non-boosted hx-get, as a poll sends it.
function poll() {
    window.htmx.trigger(document.getElementById("card"), "poke");
    expect(sent.length).toBe(1);
    var xhr = sent[0];
    resetSent();
    return xhr;
}

function answer204(xhr, headers) {
    xhr.status = 204;
    xhr._headers = headers;
    xhr.response = "";
    xhr.responseText = "";
    xhr.readyState = 4;
    xhr.onload();
}

describe("a partial from another build, real htmx (archiver#589)", function () {
    var CARD = "<div id=\"card\">new card</div>";

    it("swaps, then shows one warning toast with a Reload button", function () {
        respond(poll(), CARD, { "X-Archiver-Build": NEW });

        expect(document.getElementById("card").textContent).toBe("new card");
        expect(assign).not.toHaveBeenCalled();
        expect(toasts()).toHaveLength(1);
        expect(toasts()[0].classList.contains("flash--warning")).toBe(true);
        expect(toasts()[0].querySelector("button.flash__action").textContent).toBe("Reload");
    });

    it("a 204 poll toasts too", function () {
        answer204(poll(), { "X-Archiver-Build": NEW });

        expect(document.getElementById("card").textContent).toBe("old card");
        expect(toasts()).toHaveLength(1);
    });

    it("once per page load", function () {
        answer204(poll(), { "X-Archiver-Build": NEW });
        answer204(poll(), { "X-Archiver-Build": NEW });

        expect(toasts()).toHaveLength(1);
    });

    it("the same build: no toast", function () {
        respond(poll(), CARD, { "X-Archiver-Build": OLD });

        expect(document.getElementById("card").textContent).toBe("new card");
        expect(toasts()).toHaveLength(0);
    });

    it("a boosted GET #586 cancels: the page loads whole, no toast before it", function () {
        respond(follow(), page(NEW, "new page"), { "X-Archiver-Build": NEW });

        expect(assign).toHaveBeenCalledWith("/dashboard/domains");
        expect(toasts()).toHaveLength(0);
    });

    it("a boosted POST swaps and toasts", function () {
        document.getElementById("submit").click();
        expect(sent.length).toBe(1);
        respond(sent[0], page(NEW, "saved"), { "X-Archiver-Build": NEW });

        expect(content()).toBe("saved");
        expect(toasts()).toHaveLength(1);
    });
});
