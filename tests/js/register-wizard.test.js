/*jslint browser */
/**
 * Tests for the registerWizard Alpine component (archiver#53) plus the
 * urlCheckDispatch data-island bridge.
 *
 * Imports the real main.js and captures its Alpine.data registrations via a
 * stub window.Alpine, then instantiates component factories directly with
 * fake $refs / $el / $dispatch. Covers:
 *
 * - init() syncing ALL server-rendered field values into Alpine state
 *   (regression: source_specs / description were clobbered by x-model on
 *   validation-error re-renders because init() never read them),
 * - the selectorSummary getter (compact human summary of the source_specs
 *   JSON for the rolling summary bar + step-4 review),
 * - url-check dispatch state (hostname + known/new domain from the HTMX
 *   fragment, with stale-check protection when the URL has since changed),
 * - the Case B source choice (archiver#51): chooseSource's pre-fill, which
 *   never overwrites an edit, the needsSourceChoice gate on step 1, and the
 *   step-4 sourceChoiceLabel,
 * - the urlCheckDispatch component's JSON data-island event dispatch.
 */
import { describe, it, expect, beforeAll, vi } from "vitest";

// Captured Alpine.data registrations, keyed by component name.
var registry = {};

beforeAll(async function () {
    window.Alpine = {
        data: function (name, factory) { registry[name] = factory; }
    };
    // Importing runs the IIFE-style module once; alpine:init triggers the
    // Alpine.data registrations against the stub above.
    await import("../../src/dashboard/static/main.js");
    document.dispatchEvent(new Event("alpine:init"));
});

/** Build a registerWizard instance with the given fake $refs. */
function wizard(refs) {
    var comp = registry.registerWizard(1);
    comp.$refs = refs || {};
    comp.init();
    return comp;
}

describe("registerWizard watchActiveLabel", function () {
    // The step-4 "Watch state" row (archiver#714): watched or not, never "paused".
    it.each([[true, "Watched"], [false, "Not watched"]])(
        "reads the checkbox %s as %s",
        function (checked, label) {
            var comp = wizard({ watchActiveInput: { checked: checked } });
            expect(comp.watchActiveLabel).toBe(label);
        }
    );
});

// ---------------------------------------------------------------------------
// init() — server-rendered value sync (regression, archiver#53)
// ---------------------------------------------------------------------------

describe("registerWizard init() field sync", function () {
    it("syncs sourceSpecs from the server-rendered textarea", function () {
        var comp = wizard({
            sourceSpecsInput: { value: '[{"schema_version":1}]' }
        });
        expect(comp.sourceSpecs).toBe('[{"schema_version":1}]');
    });

    it("syncs description from the server-rendered textarea", function () {
        var comp = wizard({
            descriptionInput: { value: "a description" }
        });
        expect(comp.description).toBe("a description");
    });

    it("still syncs url and itemName", function () {
        var comp = wizard({
            urlInput: { value: "https://example.com/x" },
            nameInput: { value: "My Item" }
        });
        expect(comp.url).toBe("https://example.com/x");
        expect(comp.itemName).toBe("My Item");
    });

    it("leaves fields empty when refs are absent", function () {
        var comp = wizard({});
        expect(comp.sourceSpecs).toBe("");
        expect(comp.description).toBe("");
    });
});

// ---------------------------------------------------------------------------
// selectorSummary getter
// ---------------------------------------------------------------------------

describe("registerWizard selectorSummary", function () {
    it("is empty for blank sourceSpecs", function () {
        var comp = wizard({});
        expect(comp.selectorSummary).toBe("");
    });

    it("renders 'algorithm: selector' for a single spec", function () {
        var comp = wizard({});
        comp.sourceSpecs = JSON.stringify([
            { schema_version: 1, extraction: { algorithm: "css", selector: ".rule-title" }, fingerprint: {} }
        ]);
        expect(comp.selectorSummary).toBe("css: .rule-title");
    });

    it("renders bare algorithm for full_page (no selector)", function () {
        var comp = wizard({});
        comp.sourceSpecs = JSON.stringify([
            { schema_version: 1, extraction: { algorithm: "full_page" }, fingerprint: {} }
        ]);
        expect(comp.selectorSummary).toBe("full_page");
    });

    it("summarises multiple specs by count + algorithms", function () {
        var comp = wizard({});
        comp.sourceSpecs = JSON.stringify([
            { schema_version: 1, extraction: { algorithm: "css", selector: ".a" }, fingerprint: {} },
            { schema_version: 1, extraction: { algorithm: "regex", selector: "x+" }, fingerprint: {} }
        ]);
        expect(comp.selectorSummary).toBe("2 specs (css + regex)");
    });

    it("falls back to truncated raw text with ellipsis on invalid JSON", function () {
        var comp = wizard({});
        comp.sourceSpecs = "not json {{{" + "x".repeat(200);
        expect(comp.selectorSummary.startsWith("not json {{{")).toBe(true);
        expect(comp.selectorSummary.endsWith("…")).toBe(true);
        expect(comp.selectorSummary.length).toBe(81);
    });

    it("short invalid JSON is shown whole, no ellipsis", function () {
        var comp = wizard({});
        comp.sourceSpecs = "not json";
        expect(comp.selectorSummary).toBe("not json");
    });
});

// ---------------------------------------------------------------------------
// url-check state (hostname + known/new domain)
// ---------------------------------------------------------------------------

describe("registerWizard url-check state", function () {
    it("derives urlHostname from the url field", function () {
        var comp = wizard({});
        comp.url = "https://lcb.wa.gov/laws/rules";
        expect(comp.urlHostname).toBe("lcb.wa.gov");
    });

    it("urlHostname is empty for an unparseable url", function () {
        var comp = wizard({});
        comp.url = "not a url";
        expect(comp.urlHostname).toBe("");
    });

    it("domainSummary reflects a known-domain check result", function () {
        var comp = wizard({});
        comp.url = "https://lcb.wa.gov/laws";
        comp.onUrlCheck({ hostname: "lcb.wa.gov", case: "new", domain_known: true });
        expect(comp.domainSummary).toBe("known domain");
    });

    it("domainSummary reflects a new-domain check result", function () {
        var comp = wizard({});
        comp.url = "https://fresh.example.org/page";
        comp.onUrlCheck({ hostname: "fresh.example.org", case: "new", domain_known: false });
        expect(comp.domainSummary).toBe("new domain");
    });

    it("ignores a stale check after the url changed to another host", function () {
        var comp = wizard({});
        comp.url = "https://lcb.wa.gov/laws";
        comp.onUrlCheck({ hostname: "lcb.wa.gov", case: "new", domain_known: true });
        comp.url = "https://other.example.com/";
        expect(comp.domainSummary).toBe("");
    });
});

// ---------------------------------------------------------------------------
// Case B: reuse an existing unbound source (archiver#51)
// ---------------------------------------------------------------------------

describe("registerWizard Case B source choice", function () {
    var STORED = '[{"schema_version":1,"extraction":{"algorithm":"css","selector":"#a"},"fingerprint":{}}]';
    var OTHER = '[{"schema_version":1,"extraction":{"algorithm":"full_page"},"fingerprint":{}}]';

    function caseB(choice) {
        return {
            hostname: "reuse.example.com",
            case: "B",
            domain_known: true,
            source_choice: choice,
            candidates: { S1: { specs: STORED, revisions: 3 }, S2: { specs: OTHER, revisions: 1 } }
        };
    }

    it("pre-fills step 2 from the one pre-selected source", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB("S1"));
        expect(comp.sourceChoice).toBe("S1");
        expect(comp.sourceSpecs).toBe(STORED);
        expect(comp.needsSourceChoice).toBe(false);
        expect(comp.sourceChoiceLabel).toBe("Reuse the existing source (3 earlier revisions will appear)");
    });

    it("with nothing pre-selected, step 1 waits for a choice", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB(""));
        expect(comp.needsSourceChoice).toBe(true);
        expect(comp.sourceSpecs).toBe("");
        comp.chooseSource("S2");
        expect(comp.needsSourceChoice).toBe(false);
        expect(comp.sourceSpecs).toBe(OTHER);
        expect(comp.sourceChoiceLabel).toBe("Reuse the existing source (1 earlier revision will appear)");
    });

    it("switching sources replaces an unedited pre-fill", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB("S1"));
        comp.chooseSource("S2");
        expect(comp.sourceSpecs).toBe(OTHER);
    });

    it("never overwrites specs the operator edited", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB("S1"));
        comp.sourceSpecs = "[edited]";
        comp.chooseSource("S2");
        expect(comp.sourceSpecs).toBe("[edited]");
    });

    it("a validation re-render keeps the server-rendered specs", function () {
        var comp = wizard({ sourceSpecsInput: { value: "[from the server]" } });
        comp.onUrlCheck(caseB("S1"));
        expect(comp.sourceChoice).toBe("S1");
        expect(comp.sourceSpecs).toBe("[from the server]");
    });

    it("the opt-out leaves the specs alone and says a new source", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB("S1"));
        comp.chooseSource("new");
        expect(comp.sourceSpecs).toBe(STORED);
        expect(comp.sourceChoiceLabel).toBe("A new source");
    });

    it("leaving Case B clears the choice", function () {
        var comp = wizard({});
        comp.onUrlCheck(caseB("S1"));
        comp.onUrlCheck({ hostname: "fresh.example.org", case: "new", domain_known: false });
        expect(comp.sourceChoice).toBe("");
        expect(comp.needsSourceChoice).toBe(false);
        expect(comp.sourceChoiceLabel).toBe("A new source");
    });
});

// ---------------------------------------------------------------------------
// urlCheckDispatch data-island component
// ---------------------------------------------------------------------------

describe("urlCheckDispatch", function () {
    function island(json) {
        var el = document.createElement("div");
        var s = document.createElement("script");
        s.type = "application/json";
        s.textContent = json;
        el.appendChild(s);
        return el;
    }

    it("dispatches url-check with the parsed island payload", function () {
        var comp = registry.urlCheckDispatch();
        comp.$el = island('{"hostname":"lcb.wa.gov","case":"new","domain_known":true}');
        comp.$dispatch = vi.fn();
        comp.init();
        expect(comp.$dispatch).toHaveBeenCalledWith("url-check", {
            hostname: "lcb.wa.gov",
            case: "new",
            domain_known: true
        });
    });

    it("skips dispatch on malformed JSON", function () {
        var comp = registry.urlCheckDispatch();
        comp.$el = island("{nope");
        comp.$dispatch = vi.fn();
        comp.init();
        expect(comp.$dispatch).not.toHaveBeenCalled();
    });
});

// ---------------------------------------------------------------------------
// Organization (archiver#471)
// ---------------------------------------------------------------------------

describe("registerWizard organization", function () {
    var ORG = { pm_org_id: "ORG-A", label: "Alpha Board (AB)" };

    function prefills(detail) {
        var seen = [];
        var spy = vi.spyOn(window, "dispatchEvent").mockImplementation(function (ev) {
            if (ev.type === "org-prefill") { seen.push(ev.detail); }
            return true;
        });
        var comp = wizard({});
        comp.onUrlCheck(detail);
        spy.mockRestore();
        return seen;
    }

    it("starts unlinked", function () {
        var comp = wizard({});
        expect(comp.orgId).toBe("");
        expect(comp.orgSummary).toBe("Not linked");
    });

    it("follows the combobox's choice", function () {
        var comp = wizard({});
        comp.onOrgChange(ORG);
        expect(comp.orgId).toBe("ORG-A");
        expect(comp.orgSummary).toBe("Alpha Board (AB)");
        comp.onOrgChange({ pm_org_id: "", label: "" });
        expect(comp.orgSummary).toBe("Not linked");
    });

    it("hands a url-check's default to the combobox", function () {
        var seen = prefills({ hostname: "lcb.wa.gov", case: "new", domain_known: true, org_default: ORG });
        expect(seen).toEqual([ORG]);
    });

    it("hands on 'no default' too, so a stale pre-fill can go", function () {
        var seen = prefills({ hostname: "leg.wa.gov", case: "new", domain_known: true, org_default: null });
        expect(seen).toEqual([null]);
    });

    it("a re-render's island, which carries no default, pre-fills nothing", function () {
        var seen = prefills({ hostname: "lcb.wa.gov", case: "new", domain_known: true });
        expect(seen).toEqual([]);
    });
});
