/*jslint browser */
/**
 * A boosted navigation across a deploy loads a whole document (archiver#586).
 *
 * `<body hx-boost="true">` swaps only `<body>` and `<title>`; htmx 2.0.8 core
 * discards the response's `<head>`. So a tab left open across a deploy keeps
 * the old release's CSS and JS for every in-app link it follows - new markup on
 * old CSS (#583), or a template calling an Alpine component the old main.js
 * never defined. #584's versioned asset URLs only reach a *full* load.
 *
 * Every full page carries `<meta name="archiver-build">` (base.html, and the
 * error page a boosted failure gets). On a boosted GET whose response names a
 * different build than this page's own `<head>`, the swap is cancelled and the
 * response URL loaded as a document, which fetches the new `<head>`.
 *
 * Left alone, so they swap as before:
 *
 *   - **POSTs.** The write has happened; the next GET reloads. htmx reports the
 *     verb it sent (`requestConfig.verb`), so a 303 the XHR followed to a GET
 *     still reads "post".
 *   - **Partials** (polls, row saves, `hx-get` fragments): not boosted, and
 *     their responses carry no `<meta>`. A stale tab's partials keep rendering
 *     into the old `<head>` until the next boosted click (docs/UI.md).
 *   - **No build on either side** - 8001, the test suite, a page from before
 *     this file existed. An empty build is never a mismatch, so a full load can
 *     never bounce into another.
 *
 * Cancelled through preventDefault, not `shouldSwap`: htmx aborts the swap when
 * the event comes back prevented and skips the extension hooks, so this wins
 * over htmx-errors.js (which swaps a boosted error in) in either listener order.
 * Back and forward need nothing: main.js turns the history cache off and
 * `refreshOnHistoryMiss` on, so they are full loads already.
 */
(function () {
    "use strict";

    var SELECTOR = "meta[name=\"archiver-build\"]";

    function buildOf(doc) {
        var meta = doc.querySelector(SELECTOR);
        return (meta && meta.getAttribute("content")) || "";
    }

    // The build that rendered a response, or "" when it names none. Parsed
    // only once the cheap check passes, and only for a boosted GET.
    function responseBuild(text) {
        if (typeof text !== "string" || text.indexOf("archiver-build") === -1) {
            return "";
        }
        return buildOf(new window.DOMParser().parseFromString(text, "text/html"));
    }

    // Where the response came from: after any redirect the XHR followed
    // (`responsePath` is htmx's pathname+search of `responseURL`), with the
    // link's #anchor, which htmx strips before sending.
    function destination(pathInfo) {
        var info = pathInfo || {};
        var path = info.responsePath || info.finalRequestPath || info.requestPath;
        if (!path) { return ""; }
        return info.anchor ? path + "#" + info.anchor : path;
    }

    function isBoostedGet(detail) {
        var verb = detail.requestConfig && detail.requestConfig.verb;
        return Boolean(detail.boosted) && String(verb).toLowerCase() === "get";
    }

    document.addEventListener("htmx:beforeSwap", function (ev) {
        var detail = ev.detail;
        if (!detail || !isBoostedGet(detail)) { return; }

        var page = buildOf(document);
        if (!page) { return; }
        var served = responseBuild(detail.serverResponse);
        if (!served || served === page) { return; }

        var url = destination(detail.pathInfo);
        if (!url) { return; }
        ev.preventDefault();
        window.location.assign(url);
    });
}());
