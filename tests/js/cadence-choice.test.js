/*jslint browser */
/**
 * The cadence control's Other… field (archiver#614), through the REAL main.js
 * and the REAL vendored Alpine build.
 *
 * A `select[data-cadence-choice]` reveals `#<id>-other` while "other" is
 * chosen, by a delegated `change` listener - not a nested Alpine component,
 * whose scope would hide the cadence editor's `$refs.field` from
 * editableField. Picking Other… does not move focus (WCAG 3.2.2: a closed
 * select fires `change` per arrow key in some browsers). Cancel in the editor
 * restores the field with the select.
 */
import { describe, it, expect, beforeEach } from "vitest";

async function boot(html) {
    document.body.innerHTML = html;
    await import("../../src/dashboard/static/main.js");
    await import("../../src/dashboard/static/vendor/alpine.min.js");
    await new Promise(function (resolve) { setTimeout(resolve, 100); });
    const root = document.querySelector("[x-data]");
    return root ? window.Alpine.$data(root) : null;
}

function choose(select, value) {
    select.value = value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
}

const listed = `
  <select id="c" name="interval" data-cadence-choice x-ref="field">
    <option value="">Inherit</option>
    <option value="6h" selected>Every 6 hours</option>
    <option value="other">Other…</option>
  </select>
  <span id="c-other" hidden><input id="c-other-input" name="interval_other" value=""></span>`;

const stored = `
  <select id="c" name="interval" data-cadence-choice x-ref="field">
    <option value="">Inherit</option>
    <option value="6h">Every 6 hours</option>
    <option value="other" selected>Other…</option>
  </select>
  <span id="c-other"><input id="c-other-input" name="interval_other" value="45m"></span>`;

describe("cadence Other… field", function () {
    beforeEach(function () {
        document.body.innerHTML = "";
    });

    it("shows while Other… is chosen and hides again for a listed value", async function () {
        await boot(listed);
        const select = document.getElementById("c");
        const wrap = document.getElementById("c-other");

        choose(select, "other");
        expect(wrap.hidden).toBe(false);
        choose(select, "6h");
        expect(wrap.hidden).toBe(true);
    });

    it("does not move focus when Other… is chosen", async function () {
        await boot(listed);
        const select = document.getElementById("c");
        select.focus();
        choose(select, "other");
        expect(document.activeElement).toBe(select);
    });

    it("leaves an unrelated select alone", async function () {
        await boot(`
          <select id="x"><option value="other">o</option><option value="a" selected>a</option></select>
          <span id="x-other" hidden><input></span>`);
        choose(document.getElementById("x"), "other");
        expect(document.getElementById("x-other").hidden).toBe(true);
    });
});

describe("editableField Cancel with the Other… field", function () {
    beforeEach(function () {
        document.body.innerHTML = "";
    });

    it("restores a listed value and hides the typed-in field", async function () {
        const data = await boot(`<div x-data="editableField"><form>${listed}</form></div>`);
        const select = document.getElementById("c");
        const input = document.getElementById("c-other-input");

        data.editing = true;
        choose(select, "other");
        input.value = "2h";
        data.cancelEdit();

        expect(select.value).toBe("6h");
        expect(input.value).toBe("");
        expect(document.getElementById("c-other").hidden).toBe(true);
    });

    it("restores a stored Other… value and shows its field again", async function () {
        const data = await boot(`<div x-data="editableField"><form>${stored}</form></div>`);
        const select = document.getElementById("c");
        const input = document.getElementById("c-other-input");

        data.editing = true;
        choose(select, "6h");
        expect(document.getElementById("c-other").hidden).toBe(true);
        data.cancelEdit();

        expect(select.value).toBe("other");
        expect(input.value).toBe("45m");
        expect(document.getElementById("c-other").hidden).toBe(false);
    });
});

describe("registerWizard with Other…", function () {
    beforeEach(function () {
        document.body.innerHTML = "";
    });

    it("keeps a re-rendered Other… value through x-model and reviews it", async function () {
        // A 422 re-render: Other… chosen, 45m typed. x-model is data-authoritative
        // at bind time (#53), so init() must sync the field or it is wiped.
        const data = await boot(`
          <div x-data="registerWizard(3)">
            <select id="reg-cadence" name="cadence" data-cadence-choice
                    x-model="cadence" x-ref="cadenceInput">
              <option value="1d">Daily</option>
              <option value="other" selected>Other…</option>
            </select>
            <span id="reg-cadence-other">
              <input name="cadence_other" value="45m"
                     x-model="cadenceOther" x-ref="cadenceOtherInput">
            </span>
          </div>`);

        expect(document.querySelector("[name=cadence_other]").value).toBe("45m");
        expect(data.cadence).toBe("other");
        expect(data.cadenceLabel).toBe("45m");

        data.cadenceOther = "  ";
        expect(data.cadenceLabel).toBe("Other (not set)");
        data.cadence = "1d";
        expect(data.cadenceLabel).toBe("Daily");
    });
});

describe("restored form state (#614 CR 2)", function () {
    beforeEach(function () {
        document.body.innerHTML = "";
    });

    it("re-syncs on pageshow, when the browser restored the select without a change", async function () {
        // Firefox restores form values on reload, and back/forward does in any
        // browser, without firing `change`: Other… shown, its field hidden.
        await boot(listed);
        const select = document.getElementById("c");
        select.value = "other";
        expect(document.getElementById("c-other").hidden).toBe(true);

        window.dispatchEvent(new Event("pageshow"));

        expect(document.getElementById("c-other").hidden).toBe(false);
    });
});
