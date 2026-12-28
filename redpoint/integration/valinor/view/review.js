"use strict";
let draft;
const get = id => document.getElementById(id);
const details = document.querySelector("article");
const hex = value => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
function fields(id, rows) {
    get(id).replaceChildren(...rows.map(([label, text]) => {
        const item = document.createElement("div");
        const key = document.createElement("dt"), value = document.createElement("dd");
        key.textContent = label;
        value.textContent = text;
        item.append(key, value);
        return item;
    }));
}
function restore(state) {
    draft = {...state};
    details.hidden = true;
    try {
        const d = JSON.parse(state.Text);
        if (d.format !== "redpoint-aircraft/1" || !hex(d.sha256) || (d.design !== null && !hex(d.design)) ||
            typeof d.name !== "string" || typeof d.scenario !== "string" || !Array.isArray(d.inputs) ||
            ![d.scenarios,d.revision,d.duration_s,d.speedup,d.assets].every(Number.isFinite)) throw Error();
        get("name").textContent = d.name;
        get("scenario").textContent = d.scenario;
        get("notice").textContent = "Aircraft revision " + d.revision + "   ·   " + d.scenarios +
            (d.scenarios === 1 ? " scenario" : " scenarios");
        fields("conditions", [["Duration", d.duration_s + " s"], ["Speed", d.speedup + "×"],
            ["Attachments", d.assets], ["Compilation", d.compiled ? "Current" : "Pending"]]);
        const labels = {cad:"Geometry", aero:"Aerodynamics", structures:"Structures", propulsion:"Propulsion"};
        get("inputs").textContent = d.inputs.map(x => Object.hasOwn(labels, x) ? labels[x] : x).join("  ·  ") ||
            "No reviewed engineering inputs applied.";
        fields("binding", [["Design SHA-256", d.design || "Unbound"], ["Document SHA-256", d.sha256]]);
        details.hidden = false;
    } catch {
        get("name").textContent = "Aircraft review";
        get("notice").textContent = "Open the aircraft in REDPOINT to regenerate the summary.";
    }
    window.scrollTo(0, state.Scroll);
    return {...draft};
}
function snapshot() { return {...draft, Scroll:window.scrollY}; }
function freeze() { return snapshot(); }
