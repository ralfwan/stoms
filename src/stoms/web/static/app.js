"use strict";

// Light or dark colours (dom.js): the button at the top bar's right end.
document.querySelector(".topbar")?.append(createThemeToggle());

// Single-page homepage for one STOMS ledger. Routes live in the URL hash:
//   #/                       overview (all aggregations)
//   #/aggregations/<id>      one aggregation and its members
//   #/structures/<id>        structure viewer (viewer.js)

// file: true when serving one extxyz file (exports copy its frames verbatim).
// canAdd: false when the server is shared and refuses added files.
// empty: true when started without a ledger or file (empty session).
const state = { aggregations: [], current: null, memberCache: new Map(), file: false, canAdd: true, empty: false, desktop: false, version: "", desktopVariant: null, smilesAvailable: false };

// Members selected (for viewing and export), per aggregation, kept for this
// browser tab so the structure viewer can use and add to them.
function picksOf(aggregationId) {
  try { return new Set(JSON.parse(sessionStorage.getItem(`stoms.picks.${aggregationId}`) || "[]")); } catch { return new Set(); }
}
function savePicks(aggregationId, picks) {
  try { sessionStorage.setItem(`stoms.picks.${aggregationId}`, JSON.stringify([...picks])); } catch { /* storage unavailable */ }
}

// Fetch an export and offer it as a download; returns the file name.
async function downloadExport(path, init) {
  const response = await fetch(path, init);
  if (!response.ok) throw new Error((await response.json()).error || response.statusText);
  const disposition = response.headers.get("Content-Disposition") || "";
  const filename = disposition.match(/filename="([^"]+)"/)?.[1]
    ?? disposition.match(/filename=([^;\s]+)/)?.[1]
    ?? "export.extxyz";
  const blob = await response.blob();
  if (typeof downloadBlob === "function") {
    await downloadBlob(filename, blob);
  } else {
    const url = URL.createObjectURL(blob);
    el("a", { href: url, download: filename }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }
  return filename;
}

// Structure files added in this session: the server reads them into a
// temporary ledger kept until it stops (the served ledger is not changed), one
// aggregation per file. Returns the new aggregations ({ id, name, structure_ids }).
// Largest file to add here: the server takes requests up to 200 MB
// (MAX_UPLOAD_BYTES), and the file travels base64-encoded (4/3 of its size).
const MAX_ADD_BYTES = 145_000_000;

// -------------------------------------------------------- frame-range dialog

function parseOptionalInt(raw) {
  const trimmed = String(raw ?? "").trim();
  if (trimmed === "") return { ok: true, value: null };
  if (!/^-?\d+$/.test(trimmed)) return { ok: false, value: null };
  return { ok: true, value: Number.parseInt(trimmed, 10) };
}

function parseStep(raw) {
  const trimmed = String(raw ?? "").trim();
  if (trimmed === "") return { ok: true, value: 1 };
  if (!/^\d+$/.test(trimmed)) return { ok: false, value: null };
  const value = Number.parseInt(trimmed, 10);
  return value >= 1 ? { ok: true, value } : { ok: false, value: null };
}

function computeSliceCount(total, start, end, step) {
  if (!Number.isInteger(total) || total <= 0) return 0;
  const st = step === null || step === undefined ? 1 : step;
  if (!Number.isInteger(st) || st <= 0) return 0;
  let s = start === null || start === undefined ? 0 : start;
  let e = end === null || end === undefined ? total : end;
  if (s < 0) s = Math.max(0, total + s);
  if (e < 0) e = Math.max(0, total + e);
  s = Math.min(Math.max(0, s), total);
  e = Math.min(Math.max(0, e), total);
  if (e <= s) return 0;
  return Math.ceil((e - s) / st);
}

function formatSlice(start, end, step) {
  const s = start === null || start === undefined ? "" : String(start);
  const e = end === null || end === undefined ? "" : String(end);
  const st = step === null || step === undefined || step === 1 ? "" : String(step);
  return st ? `${s}:${e}:${st}` : `${s}:${e}`;
}

function formatOrdinal(n) {
  const mod100 = n % 100;
  if (mod100 >= 11 && mod100 <= 13) return `${n}th`;
  const mod10 = n % 10;
  if (mod10 === 1) return `${n}st`;
  if (mod10 === 2) return `${n}nd`;
  if (mod10 === 3) return `${n}rd`;
  return `${n}th`;
}

function renderInlineCode(text) {
  const parts = String(text ?? "").split("`");
  return parts.map((part, idx) => (idx % 2 === 1 ? el("code", {}, part) : part));
}

// Interactive modal shown when a trajectory exceeds MAX_FRAMES.
// Resolves to the value returned by onLoad(sliceStr), or null if cancelled.
function promptFrameRange(info, onLoad) {
  document.querySelector(".frame-range-backdrop")?.remove();

  const filename = info?.filename || "trajectory";
  const total = Number(info?.total_frames) || 0;
  const maxFrames = Number(info?.max_frames) || 10000;
  const suggestedStep = Math.max(1, Number(info?.suggested_step) || 1);
  const effectiveStep = Math.max(suggestedStep, Math.ceil(total / Math.max(1, maxFrames)));
  const windowSize = Math.min(1000, maxFrames);
  const cliMessage = info?.error
    || `${filename} has ${total.toLocaleString()} frames, more than ${maxFrames.toLocaleString()} at once; `
      + `choose some with \`stoms --file ${filename} serve --frames ::${suggestedStep}\``;

  return new Promise((resolve) => {
    const previousFocus = document.activeElement;
    let settled = false;
    let busy = false;

    const startInput = el("input", {
      type: "number", step: "1", value: "", placeholder: "0",
      class: "frame-range-input", "aria-label": "Start frame",
    });
    const endInput = el("input", {
      type: "number", step: "1", value: "", placeholder: String(total),
      class: "frame-range-input", "aria-label": "End frame",
    });
    const stepInput = el("input", {
      type: "number", min: "1", step: "1", value: String(effectiveStep),
      class: "frame-range-input", "aria-label": "Frame step",
    });

    const preview = el("p", { class: "frame-range-preview", role: "status", "aria-live": "polite" });
    const errorBox = el("p", { class: "frame-range-error error", role: "alert", hidden: true });
    const cancelBtn = el("button", { type: "button", class: "small" }, "Cancel");
    const loadBtn = el("button", { type: "submit", class: "primary" }, "Load frames");

    const computeState = () => {
      const start = parseOptionalInt(startInput.value);
      const end = parseOptionalInt(endInput.value);
      const step = parseStep(stepInput.value);
      if (!start.ok || !end.ok || !step.ok) {
        return { valid: false, count: 0, slice: "", reason: "Enter whole numbers for start, end, and step (step ≥ 1)." };
      }
      const count = computeSliceCount(total, start.value, end.value, step.value);
      const slice = formatSlice(start.value, end.value, step.value);
      if (count <= 0) {
        return { valid: false, count: 0, slice, reason: `Selected: 0 frames (slice: ${slice}) — adjust start, end, or step.` };
      }
      if (count > maxFrames) {
        return {
          valid: false, count, slice,
          reason: `Selected: ${count.toLocaleString()} frames (slice: ${slice}) — exceeds the ${maxFrames.toLocaleString()}-frame limit.`,
        };
      }
      return { valid: true, count, slice, reason: "" };
    };

    const updatePreview = () => {
      const s = computeState();
      if (!s.valid) {
        preview.className = "frame-range-preview error";
        preview.textContent = s.reason;
        loadBtn.disabled = true;
      } else {
        preview.className = "frame-range-preview";
        preview.replaceChildren(
          `Selected: ${s.count.toLocaleString()} ${s.count === 1 ? "frame" : "frames"} (slice: `,
          el("code", {}, s.slice),
          ")",
        );
        loadBtn.disabled = busy;
      }
    };

    const applyPreset = (s, e, st) => {
      startInput.value = s;
      endInput.value = e;
      stepInput.value = st;
      errorBox.hidden = true;
      errorBox.textContent = "";
      updatePreview();
    };

    const presets = el("div", { class: "frame-range-presets" },
      el("button", {
        type: "button", class: "small", "data-preset": "stride",
        onclick: () => applyPreset("", "", String(effectiveStep)),
      }, `Every ${formatOrdinal(effectiveStep)} (::${effectiveStep})`),
      el("button", {
        type: "button", class: "small", "data-preset": "first",
        onclick: () => applyPreset("", String(windowSize), "1"),
      }, `First ${windowSize.toLocaleString()} (:${windowSize})`),
      el("button", {
        type: "button", class: "small", "data-preset": "last",
        onclick: () => applyPreset(String(-windowSize), "", "1"),
      }, `Last ${windowSize.toLocaleString()} (-${windowSize}:)`));

    for (const input of [startInput, endInput, stepInput]) {
      input.addEventListener("input", () => {
        errorBox.hidden = true;
        errorBox.textContent = "";
        updatePreview();
      });
    }

    const close = (result) => {
      if (settled) return;
      settled = true;
      document.removeEventListener("keydown", onKeyDown, true);
      backdrop.remove();
      if (previousFocus && typeof previousFocus.focus === "function") {
        try { previousFocus.focus(); } catch { /* ignore */ }
      }
      resolve(result);
    };

    const onKeyDown = (event) => {
      if (event.key === "Escape" && !busy) {
        event.preventDefault();
        event.stopPropagation();
        close(null);
      }
    };
    document.addEventListener("keydown", onKeyDown, true);

    cancelBtn.addEventListener("click", () => { if (!busy) close(null); });

    const form = el("form", { class: "frame-range-form" },
      el("div", { class: "frame-range-fields" },
        el("label", {}, el("span", { class: "muted" }, "Start (0-based)"), startInput),
        el("label", {}, el("span", { class: "muted" }, "End (exclusive)"), endInput),
        el("label", {}, el("span", { class: "muted" }, "Step"), stepInput)),
      preview,
      errorBox,
      el("div", { class: "frame-range-actions" }, cancelBtn, loadBtn));

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy) return;
      const s = computeState();
      if (!s.valid) return;
      busy = true;
      loadBtn.disabled = true;
      cancelBtn.disabled = true;
      loadBtn.textContent = "Loading\u2026";
      errorBox.hidden = true;
      errorBox.textContent = "";
      try {
        const result = await onLoad(s.slice);
        close(result);
      } catch (error) {
        busy = false;
        cancelBtn.disabled = false;
        loadBtn.textContent = "Load frames";
        errorBox.textContent = error.message || "Could not load selected frames.";
        errorBox.hidden = false;
        updatePreview();
      }
    });

    const dialog = el("div", {
      class: "frame-range-dialog",
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": "frame-range-title",
    },
    el("h2", { id: "frame-range-title" }, `Select frames to load \u2014 ${filename}`),
    el("p", { class: "frame-range-summary muted" },
      `${total.toLocaleString()} frames in file (limit: ${maxFrames.toLocaleString()} at once). Choose a subset below, or use the CLI:`),
    el("div", { class: "frame-range-cli-hint" }, ...renderInlineCode(cliMessage)),
    presets,
    form);

    const backdrop = el("div", {
      class: "frame-range-backdrop",
      onclick: (event) => { if (event.target === backdrop && !busy) close(null); },
    }, dialog);

    updatePreview();
    document.body.append(backdrop);
    loadBtn.focus();
  });
}

// Hook called by the native desktop app (`stoms app`) when a file opened via
// File -> Open File... exceeds MAX_FRAMES.
window.STOMS_PROMPT_FRAME_RANGE = (info) => {
  if (!info || !info.path) return;
  promptFrameRange(info, async (sliceStr) => {
    const apiBridge = window.pywebview?.api;
    if (!apiBridge || typeof apiBridge.open_path_with_frames !== "function") {
      throw new Error("Desktop file bridge is unavailable.");
    }
    const result = await apiBridge.open_path_with_frames(info.path, sliceStr);
    if (!result || result.ok === false) {
      throw new Error(result?.error || "Could not load selected frames.");
    }
    state.aggregations = await api("aggregations");
    renderSidebar();
    if (result.added?.length) {
      location.hash = firstStructureHash(result.added);
    }
    return result.added?.[0] ?? result;
  });
};

async function addStructureFiles(files) {
  const added = [];
  for (const file of files) {
    // Checked before reading: a large file would first be read into memory.
    if (file.size > MAX_ADD_BYTES) {
      throw new Error(`${file.name} (${(file.size / 1e6).toFixed(0)} MB) is too large to add here (at most ${MAX_ADD_BYTES / 1e6} MB). `
        + `Open it from a terminal instead, choosing some frames, for example: stoms --file ${file.name} serve --frames ::100`);
    }
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
      reader.onerror = () => reject(new Error(`${file.name}: cannot be read`));
      reader.readAsDataURL(file);
    });
    const postFile = async (frames = null) => {
      const payload = frames ? { name: file.name, data, frames } : { name: file.name, data };
      const response = await fetch("api/structures/add", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      return readJson(response);
    };
    try {
      added.push(await postFile());
    } catch (error) {
      if (error.data?.code === "too_many_frames") {
        const chosen = await promptFrameRange(
          { ...error.data, error: error.message },
          (sliceStr) => postFile(sliceStr),
        );
        if (chosen) added.push(chosen);
      } else {
        const wrapped = new Error(`${file.name}: ${error.message}`);
        if (error.data) wrapped.data = error.data;
        throw wrapped;
      }
    }
  }
  if (added.length) {
    state.aggregations = await api("aggregations");
    renderSidebar();
  }
  return added;
}

// Remove a file added in this session (its aggregation ID): the server
// deletes its temporary ledger. Pages showing it are left for the overview.
async function removeAddedFile(id) {
  const response = await fetch("api/structures/remove", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id }),
  });
  await readJson(response);
  state.aggregations = await api("aggregations");
  if (state.current?.id === id) state.current = null;
  renderSidebar();
}
const isAddedFile = (id) => Boolean(state.aggregations.find((agg) => agg.id === id)?.added);

// The ✕ and Remove buttons: remove, then leave a page that showed the file.
async function removeAddedFileFromPage(id, name, leave) {
  try {
    await removeAddedFile(id);
  } catch (error) {
    window.alert(`Could not remove ${name}: ${error.message}`);
    return;
  }
  if (leave) location.hash = "#/";
}

const $ = (selector, root = document) => root.querySelector(selector);

// el and formatNumber: dom.js.

function setMain(...children) {
  $("#main").replaceChildren(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
}

// A JSON reply, or an error with the server's message. A reply that is not
// JSON (an error page from a proxy, say) gives its HTTP status instead.
async function readJson(response) {
  let payload = null;
  try { payload = await response.json(); } catch { /* not JSON */ }
  if (!response.ok || payload === null) {
    const err = new Error(payload?.error || `${response.status} ${response.statusText}`.trim() || "no reply");
    if (payload && typeof payload === "object") err.data = payload;
    err.status = response.status;
    throw err;
  }
  return payload;
}

async function api(path) {
  return readJson(await fetch(`api/${path}`));
}

// "1 member", "25 members".
const plural = (count, noun) => `${count} ${noun}${count === 1 ? "" : "s"}`;

function formatDate(iso) {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso
    : date.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function copyButton(text) {
  const button = el("button", {
    class: "copy", title: "Copy to clipboard", type: "button",
    onclick: (event) => {
      event.stopPropagation();
      navigator.clipboard?.writeText(text);
      button.textContent = "copied";
      setTimeout(() => { button.textContent = "copy"; }, 900);
    },
  }, "copy");
  return button;
}

function idCell(id) {
  return el("span", {}, el("code", {}, id), copyButton(id));
}

function propertiesLabel(properties) {
  return properties.length
    ? properties.map((p) => `${p.name} [${p.unit ?? "-"}]`).join(", ")
    : "-";
}

// ---------------------------------------------------------------- JSON tree

function jsonTree(value, label, depth = 0) {
  if (value !== null && typeof value === "object") {
    const entries = Array.isArray(value)
      ? value.map((item, index) => [`[${index}]`, item])
      : Object.entries(value);
    const summary = el("summary", {}, el("span", { class: "key" }, label),
      entries.length ? el("span", { class: "muted" }, Array.isArray(value) ? ` [${entries.length}]` : ` {${entries.length}}`)
        : el("span", { class: "muted" }, Array.isArray(value) ? " []" : " {}"));
    return el("details", { open: depth < 1 }, summary,
      entries.map(([key, item]) => jsonTree(item, key, depth + 1)));
  }
  let cls = "lit";
  if (typeof value === "string") cls = "str";
  else if (typeof value === "number") cls = "numv";
  return el("div", { class: "leaf" }, el("span", { class: "key" }, `${label}: `),
    el("code", { class: cls }, JSON.stringify(value)));
}

function treeCard(title, value) {
  const tree = el("div", { class: "tree" }, jsonTree(value, title));
  const setAll = (open) => tree.querySelectorAll("details").forEach((d) => { d.open = open; });
  return el("div", { class: "card" },
    el("div", { class: "tree-actions" },
      el("button", { type: "button", onclick: () => setAll(true) }, "expand all"),
      el("button", { type: "button", onclick: () => setAll(false) }, "collapse all"),
      el("button", { type: "button", onclick: () => navigator.clipboard?.writeText(JSON.stringify(value, null, 2)) }, "copy JSON")),
    tree);
}

// ---------------------------------------------------------------- sidebar

function activeSidebarAggregationId() {
  if (state.current?.id) return state.current.id;
  const query = location.hash.split("?")[1];
  if (!query) return null;
  return new URLSearchParams(query).get("from");
}

function renderSidebar() {
  const filter = $("#agg-filter").value.trim().toLowerCase();
  const list = $("#agg-list");
  list.replaceChildren();
  const currentId = activeSidebarAggregationId();
  for (const agg of state.aggregations) {
    const haystack = `${agg.name} ${agg.id} ${agg.description ?? ""}`.toLowerCase();
    if (filter && !haystack.includes(filter)) continue;
    const aggHash = `#/aggregations/${encodeURIComponent(agg.id)}`;
    const link = el("a", {
      href: aggHash,
      class: agg.id === currentId ? "active" : null,
      onclick: (event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
        if (!location.hash.startsWith("#/structures/")) return;
        event.preventDefault();
        api(`aggregations/${encodeURIComponent(agg.id)}`).then((data) => {
          const first = data?.members?.[0]?.structure_id;
          if (first) {
            location.hash = `#/structures/${encodeURIComponent(first)}?from=${encodeURIComponent(agg.id)}`;
          } else {
            location.hash = aggHash;
          }
        }).catch(() => {
          location.hash = aggHash;
        });
      },
    },
      el("span", { class: "name" }, agg.name, agg.added ? el("span", { class: "added-badge", title: "Added in this session; not in the ledger" }, "added") : null),
      el("span", { class: "meta muted" }, `${plural(agg.member_count, "member")} · ${formatDate(agg.created_at)}`));
    list.append(el("li", { class: agg.added && state.canAdd ? "removable" : null },
      link,
      agg.added && state.canAdd ? el("button", {
        type: "button", class: "remove-added", title: `Remove ${agg.name} from this session`, "aria-label": `Remove ${agg.name}`,
        onclick: () => removeAddedFileFromPage(agg.id, agg.name, agg.id === currentId || location.hash.includes(encodeURIComponent(agg.id))),
      }, "✕") : null));
  }
  if (!list.children.length) list.append(el("li", { class: "muted" }, state.empty ? "No files opened yet." : "No aggregations."));
}

// First structure view for a newly uploaded file, falling back to its
// aggregation page when no structure IDs were returned.
function firstStructureHash(added) {
  const first = added[0];
  if (!first) return "#/";
  if (first.structure_ids?.length) {
    return `#/structures/${encodeURIComponent(first.structure_ids[0])}?from=${encodeURIComponent(first.id)}`;
  }
  return `#/aggregations/${encodeURIComponent(first.id)}`;
}

// ---------------------------------------------------------------- empty state

function renderEmptyState() {
  state.current = null;
  renderSidebar();
  document.title = "STOMS";
  if (!state.canAdd) {
    setMain(el("section", { class: "empty-state" },
      el("div", { class: "drop-zone" },
        el("h1", {}, "Empty STOMS session"),
        el("p", { class: "muted" }, "Uploads are disabled for this shared viewer. Restart with --allow-uploads to open structure files from the browser."))));
    return;
  }
  const input = el("input", {
    id: "empty-file-input", type: "file", multiple: true, hidden: true,
    "aria-label": "Open structure file",
  });
  const button = el("button", {
    id: "empty-open-btn", class: "primary", type: "button",
    onclick: () => input.click(),
  }, "Open structure file\u2026");
  const smilesBtn = el("button", {
    id: "empty-smiles-btn", class: "secondary", type: "button",
    onclick: () => openSmilesModal(),
  }, "From SMILES\u2026");
  const status = el("p", { class: "drop-status muted", role: "status", "aria-live": "polite" });
  const upload = async (files) => {
    if (!files.length) return;
    button.disabled = true;
    button.textContent = "Opening\u2026";
    status.className = "drop-status muted";
    status.textContent = files.length === 1 ? `Opening ${files[0].name}\u2026` : `Opening ${files.length} files\u2026`;
    try {
      const added = await addStructureFiles(files);
      if (!added.length) {
        status.textContent = "";
        button.disabled = false;
        button.textContent = "Open structure file\u2026";
        return;
      }
      location.hash = firstStructureHash(added);
    } catch (error) {
      status.className = "drop-status error";
      status.textContent = error.message;
      state.aggregations = await api("aggregations").catch(() => state.aggregations);
      renderSidebar();
      button.disabled = false;
      button.textContent = "Open structure file\u2026";
    }
  };
  input.addEventListener("change", () => {
    const files = [...input.files];
    input.value = "";
    upload(files);
  });
  const dropZone = el("div", {
    id: "empty-drop-zone", class: "drop-zone", role: "region", "aria-label": "Open structure files",
  },
  el("h1", {}, "Open a structure file"),
  el("p", { class: "muted" }, "Drag and drop structure or orbital files here, or choose files from your computer."),
  el("div", { class: "drop-actions" }, button, smilesBtn, input),
  el("p", { class: "drop-formats muted" },
    "Supports extxyz, xyz, POSCAR/CONTCAR, CIF, OUTCAR, vasprun.xml, ASE .traj, .molden.input, .cube, .gbw, .smi/.smiles, and other ASE formats."),
  status);
  const onDragOver = (event) => {
    event.preventDefault();
    event.stopPropagation();
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    dropZone.classList.add("drag-over");
  };
  dropZone.addEventListener("dragenter", onDragOver);
  dropZone.addEventListener("dragover", onDragOver);
  dropZone.addEventListener("dragleave", (event) => {
    if (!dropZone.contains(event.relatedTarget)) dropZone.classList.remove("drag-over");
  });
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    event.stopPropagation();
    dropZone.classList.remove("drag-over");
    upload([...(event.dataTransfer?.files ?? [])]);
  });
  const container = el("section", { class: "empty-state" }, dropZone);
  container.addEventListener("dragover", (event) => event.preventDefault());
  container.addEventListener("drop", (event) => event.preventDefault());
  setMain(container);
}

// ---------------------------------------------------------------- overview

function renderOverview() {
  if (state.empty && !state.aggregations.length) {
    renderEmptyState();
    return;
  }
  state.current = null;
  renderSidebar();
  document.title = "STOMS ledger";
  const totalMembers = state.aggregations.reduce((sum, a) => sum + a.member_count, 0);
  const rows = state.aggregations.map((agg) => el("tr", {
    class: "member-row",
    onclick: () => { location.hash = `#/aggregations/${encodeURIComponent(agg.id)}`; },
  },
  el("td", {}, el("a", { href: `#/aggregations/${encodeURIComponent(agg.id)}` }, agg.name)),
  el("td", { class: "num" }, agg.member_count),
  el("td", {}, formatDate(agg.created_at)),
  el("td", { class: "wrap description" }, agg.description ?? el("span", { class: "muted" }, "-")),
  el("td", {}, idCell(agg.id))));
  setMain(
    el("h1", {}, "Aggregations"),
    el("p", { class: "muted" }, `${plural(state.aggregations.length, "aggregation")} · ${plural(totalMembers, "member")} in total`),
    guide(),
    state.aggregations.length
      ? el("div", { class: "table-wrap" }, el("table", {},
        el("thead", {}, el("tr", {}, ["Name", "Members", "Created", "Description", "ID"].map((h) => el("th", {}, h)))),
        el("tbody", {}, rows)))
      : el("p", {}, "No aggregations."));
}

// What the homepage can do; collapsible (closed until opened), and the
// choice is remembered per browser. The viewer explains itself in its tabs.
function guide() {
  let open = false;
  try { open = localStorage.getItem("stoms.guide") === "open"; } catch { /* storage unavailable */ }
  const section = (title, ...items) => el("div", { class: "guide-section" },
    el("h3", {}, title), el("ul", {}, items.map((item) => el("li", {}, item))));
  const details = el("details", { class: "card guide", open },
    el("summary", {}, "About this page"),
    el("p", {}, "A read-only view: nothing here changes the ledger or file shown. Reload a page to see newly ingested records."),
    el("div", { class: "guide-grid" },
      section("Aggregations",
        "Pick one in the sidebar or the table below.",
        "Summary: evaluation coverage per iteration and histograms per method; click a bar to filter the members.",
        "Members: filter, sort, and expand a row for its source, method and provenance. Tick members (shift-click for a range) to view or export only those.",
        "Export as extxyz (with evaluations), VASP POSCAR or CIF."),
      section("Structure viewer",
        "Open it with the eye icon of a member, or \u201cOpen in viewer\u201d above the members.",
        "Drag to rotate, right-drag to pan, scroll to zoom; the settings beside the structure are grouped in tabs.",
        "Step through an aggregation or a run with \u2190/\u2192, play it as a movie (space), or compare two structures side by side.",
        "\u201c\u27f2 Clear all\u201d (or r) goes back to the plain structure."),
      state.canAdd && section("Adding structures",
        "+ Add structures (in the sidebar) opens files in any format ASE reads (extxyz, POSCAR, CIF, OUTCAR, vasprun.xml, ASE .traj, \u2026).",
        "Each file becomes an aggregation marked \u201cadded\u201d; it is kept only while the server runs."),
      section("Good to know",
        "Every page has its own URL, so back/forward and bookmarks work.",
        "Viewer settings are remembered in this browser; the View tab exports and imports them.",
        "The server stops with Ctrl+C in its terminal.")));
  details.addEventListener("toggle", () => {
    try { localStorage.setItem("stoms.guide", details.open ? "open" : "closed"); } catch { /* storage unavailable */ }
  });
  return details;
}

// ---------------------------------------------------------------- aggregation

const COLUMNS = [
  { key: "ordinal", label: "#", num: true },
  { key: "structure_id", label: "Structure" },
  { key: "formula", label: "Formula" },
  { key: "natoms", label: "Atoms", num: true },
  { key: "source", label: "Source" },
  { key: "iteration", label: "Iteration" },
  { key: "method", label: "Method" },
  { key: "properties", label: "Properties", wrap: true },
];

function cellValue(member, key) {
  if (key === "properties") return propertiesLabel(member.properties);
  return member[key] ?? "-";
}

async function renderAggregation(id) {
  setMain(el("p", { class: "muted" }, "Loading…"));
  let agg;
  try {
    agg = await api(`aggregations/${encodeURIComponent(id)}`);
  } catch (error) {
    setMain(el("p", { class: "error" }, error.message));
    return;
  }
  state.current = agg;
  renderSidebar();
  document.title = `STOMS · ${agg.name}`;

  const view = { filter: "", iteration: null, linked: null, selection: null, sortKey: "ordinal", sortDir: 1, open: new Set() };
  // Selected members (checkbox column); shift-click selects a range.
  const picks = picksOf(agg.id);
  let lastPicked = null;
  const iterations = [...new Set(agg.members.map((m) => m.iteration).filter(Boolean))].sort();

  const facts = el("dl", { class: "facts" },
    el("dt", {}, "ID"), el("dd", {}, idCell(agg.id)),
    el("dt", {}, "Members"), el("dd", {}, agg.members.length),
    el("dt", {}, "Created"), el("dd", {}, formatDate(agg.created_at)),
    agg.external_key && [el("dt", {}, "External key"), el("dd", {}, el("code", {}, agg.external_key))],
    agg.source_stored_query_id && [el("dt", {}, "Source stored query"), el("dd", {}, idCell(agg.source_stored_query_id))]);

  const extra = [];
  if (agg.metadata && Object.keys(agg.metadata).length) extra.push(treeCard("Metadata", agg.metadata));
  if (agg.source_query_snapshot) extra.push(treeCard("Source query snapshot", agg.source_query_snapshot));

  const search = el("input", { type: "search", placeholder: "Filter members (formula, ID, source, method, tag…)" });
  const count = el("span", { class: "count" });
  const selectionChip = el("span");
  const membersHeading = el("h2", {}, "Members");
  const selectMembers = (label, ordinals) => {
    view.selection = { label, ordinals: new Set(ordinals) };
    draw();
    membersHeading.scrollIntoView({ behavior: "smooth", block: "start" });
  };
  const chips = iterations.length
    ? el("div", { class: "chips" }, el("span", { class: "muted" }, "Iteration:"),
      iterations.map((it) => el("button", {
        class: "chip", type: "button", "aria-pressed": "false",
        onclick: (event) => {
          view.iteration = view.iteration === it ? null : it;
          chips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c === event.currentTarget && view.iteration !== null)));
          draw();
        },
      }, it)))
    : null;
  // Linked pages (serve --link-page) that list at least one member; a chip
  // shows only the members a page covers.
  const linkedPages = new Map(agg.linked_pages.map((page) => [page.name, { ...page,
    count: agg.members.filter((m) => m.linked_pages.includes(page.name)).length }]));
  const linkedUrl = (page, member) => page.url_template.replace("{structure_id}", encodeURIComponent(member.structure_id));
  const linkedChips = linkedPages.size
    ? el("div", { class: "chips" }, el("span", { class: "muted" }, "Linked pages:"),
      [...linkedPages.values()].map((page) => el("button", {
        class: "chip", type: "button", "aria-pressed": "false", title: `Show only members with ${page.title}`,
        onclick: (event) => {
          view.linked = view.linked === page.name ? null : page.name;
          linkedChips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c === event.currentTarget && view.linked !== null)));
          draw();
        },
      }, `${page.title} (${page.count})`)))
    : null;
  const pickAll = el("input", { type: "checkbox", "aria-label": "Select all shown members", title: "Select all shown members" });
  const pickBar = el("div", { class: "pick-bar" });
  const exporter = exportPanel(agg, () => picks);
  // View: the selected members in the structure viewer (stepping through only
  // them), or all members if none are selected.
  const viewMembers = () => {
    const selected = agg.members.filter((m) => picks.has(m.ordinal));
    const first = (selected.length ? selected : agg.members)[0];
    if (first) location.hash = `${memberHref(agg.id, first)}${selected.length ? "&cycle=selected" : ""}`;
  };
  const setPicks = (ordinals, picked) => {
    for (const ordinal of ordinals) (picked ? picks.add(ordinal) : picks.delete(ordinal));
    savePicks(agg.id, picks);
    draw();
    exporter.refresh();
  };
  const header = el("tr", {}, el("th", { class: "pick" }, pickAll), COLUMNS.map((col) => el("th", {
    "data-sort": col.key,
    onclick: () => {
      view.sortDir = view.sortKey === col.key ? -view.sortDir : 1;
      view.sortKey = col.key;
      draw();
    },
  }, col.label)));
  const body = el("tbody");

  function matches(member) {
    if (view.iteration && member.iteration !== view.iteration) return false;
    if (view.linked && !member.linked_pages.includes(view.linked)) return false;
    if (view.selection && !view.selection.ordinals.has(member.ordinal)) return false;
    if (!view.filter) return true;
    const haystack = [member.structure_id, member.formula, member.source, member.method ?? "",
      member.evaluation_id ?? "", propertiesLabel(member.properties), ...member.tags].join(" ").toLowerCase();
    return view.filter.split(/\s+/).every((term) => haystack.includes(term));
  }

  function draw() {
    header.querySelectorAll("th").forEach((th) => {
      th.classList.toggle("asc", th.dataset.sort === view.sortKey && view.sortDir === 1);
      th.classList.toggle("desc", th.dataset.sort === view.sortKey && view.sortDir === -1);
    });
    const numeric = COLUMNS.find((c) => c.key === view.sortKey)?.num;
    const rows = agg.members.filter(matches).sort((a, b) => {
      const x = cellValue(a, view.sortKey), y = cellValue(b, view.sortKey);
      const order = numeric ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true });
      return order * view.sortDir || a.ordinal - b.ordinal;
    });
    const shownPicked = rows.filter((m) => picks.has(m.ordinal)).length;
    pickAll.checked = rows.length > 0 && shownPicked === rows.length;
    pickAll.indeterminate = shownPicked > 0 && shownPicked < rows.length;
    pickAll.onchange = () => setPicks(rows.map((m) => m.ordinal), pickAll.checked);
    pickBar.replaceChildren(el("button", { type: "button", class: "small",
      title: picks.size ? "Open the structure viewer with the selected members" : "Open the structure viewer with all members",
      onclick: viewMembers }, picks.size ? "Open selected in viewer" : "Open all in viewer"));
    if (picks.size) {
      pickBar.append(el("span", {}, `${picks.size} selected`),
        el("button", { type: "button", class: "small", onclick: () => selectMembers("Selected", [...picks]) }, "Show only selected"),
        el("button", { type: "button", class: "small", onclick: () => exporter.open("picked") }, "Export…"),
        el("button", { type: "button", class: "small", onclick: () => { lastPicked = null; setPicks([...picks], false); } }, "Clear"));
    }
    count.textContent = `${rows.length} of ${agg.members.length} members`;
    selectionChip.replaceChildren();
    if (view.selection) {
      selectionChip.append(el("button", {
        class: "chip", type: "button", "aria-pressed": "true", title: "Clear this filter",
        onclick: () => { view.selection = null; draw(); },
      }, `${view.selection.label} ×`));
    }
    body.replaceChildren();
    rows.forEach((member, index) => {
      const pick = el("input", { type: "checkbox", checked: picks.has(member.ordinal), "aria-label": `Select member ${member.ordinal}` });
      pick.addEventListener("click", (event) => {
        event.stopPropagation();
        const range = event.shiftKey && lastPicked !== null ? rows.slice(Math.min(lastPicked, index), Math.max(lastPicked, index) + 1) : [member];
        lastPicked = index;
        setPicks(range.map((m) => m.ordinal), pick.checked);
      });
      const tr = el("tr", { class: "member-row" },
        el("td", { class: "pick", onclick: (event) => event.stopPropagation() },
          el("span", { class: "row-actions" }, pick,
            el("a", { class: "row-icon", href: memberHref(agg.id, member), title: "View this structure", "aria-label": `View member ${member.ordinal}` }, icon("eye")),
            el("button", { type: "button", class: "row-icon", title: "Download this structure as extxyz", "aria-label": `Download member ${member.ordinal}`,
              onclick: (event) => downloadMember(event.currentTarget, member) }, icon("download")),
            member.linked_pages.map((name) => linkedPages.get(name)).map((p) => el("a", { class: "linked-badge", href: linkedUrl(p, member),
              target: "_blank", rel: "noopener", title: `${p.title} ↗`, "aria-label": `${p.title} for member ${member.ordinal}` }, p.name)))),
        COLUMNS.map((col) => el("td", { class: col.num ? "num" : col.wrap ? "wrap" : null },
          col.key === "structure_id" ? el("code", {}, member.structure_id) : cellValue(member, col.key))));
      body.append(tr);
      if (view.open.has(member.ordinal)) {
        tr.classList.add("open");
        body.append(detailRow(agg.id, member));
      }
      tr.addEventListener("click", () => {
        if (view.open.has(member.ordinal)) view.open.delete(member.ordinal);
        else view.open.add(member.ordinal);
        draw();
      });
    });
  }

  const tableWrap = el("div", { class: "table-wrap" }, el("table", {}, el("thead", {}, header), body));

  let timer;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { view.filter = search.value.trim().toLowerCase(); draw(); }, 120);
  });

  const removable = isAddedFile(agg.id) && state.canAdd;
  setMain(
    el("div", { class: "page-title" }, el("h1", {}, agg.name),
      removable ? el("button", { type: "button", class: "small", title: "Remove this added file from the session (the ledger is not changed)",
        onclick: () => removeAddedFileFromPage(agg.id, agg.name, true) }, "Remove") : null),
    agg.description ? el("p", {}, agg.description) : null,
    facts,
    extra.length ? el("div", { class: "detail-grid" }, extra) : null,
    exporter.element,
    summarySection(agg.id, selectMembers),
    membersHeading,
    el("div", { class: "toolbar" }, search, selectionChip, count),
    pickBar,
    chips,
    linkedChips,
    tableWrap);
  // Keep expanded member details within the visible part of a wide table.
  new ResizeObserver(() => {
    tableWrap.style.setProperty("--wrap-width", `${tableWrap.clientWidth}px`);
  }).observe(tableWrap);
  draw();
}

const memberHref = (aggregationId, member) =>
  `#/structures/${encodeURIComponent(member.structure_id)}?from=${encodeURIComponent(aggregationId)}`;

// One member as extxyz: verbatim from a served file, else with its evaluation.
async function downloadMember(button, member) {
  const evaluation = !state.file && member.evaluation_id ? `?evaluation=${encodeURIComponent(member.evaluation_id)}` : "";
  button.disabled = true;
  try {
    await downloadExport(`api/structures/${encodeURIComponent(member.structure_id)}/extxyz${evaluation}`);
  } catch (error) {
    window.alert(`Download failed: ${error.message}`);
  } finally {
    button.disabled = false;
  }
}

// Small line icons (16 px, current text colour).
const ICONS = {
  eye: ["M1.5 8s2.5-4.5 6.5-4.5S14.5 8 14.5 8s-2.5 4.5-6.5 4.5S1.5 8 1.5 8z", "M8 6a2 2 0 1 0 0 4 2 2 0 0 0 0-4z"],
  download: ["M8 2v8", "M4.5 6.5 8 10l3.5-3.5", "M2.5 11.5v2h11v-2"],
};
const icon = (name) => svg("svg", { viewBox: "0 0 16 16", width: 16, height: 16, "aria-hidden": "true", fill: "none",
  stroke: "currentColor", "stroke-width": 1.5, "stroke-linecap": "round", "stroke-linejoin": "round" },
...ICONS[name].map((d) => svg("path", { d })));

function detailRow(aggregationId, member) {
  const inner = el("div", { class: "detail-inner" }, el("p", { class: "muted" }, "Loading…"));
  const cell = el("td", { colspan: COLUMNS.length + 1 }, inner);
  const key = `${aggregationId}/${member.ordinal}`;
  const load = state.memberCache.get(key) ?? api(`aggregations/${encodeURIComponent(aggregationId)}/members/${member.ordinal}`);
  state.memberCache.set(key, load);
  load.then((detail) => {
    const ev = detail.evaluation;
    inner.replaceChildren(
      el("p", {}, el("a", { class: "button-link", href: `#/structures/${encodeURIComponent(detail.structure_id)}?from=${encodeURIComponent(aggregationId)}` }, "Open in structure viewer →")),
      el("dl", { class: "facts" },
        el("dt", {}, "Structure ID"), el("dd", {}, idCell(detail.structure_id)),
        el("dt", {}, "Source"), el("dd", {}, detail.source || "-"),
        el("dt", {}, "Evaluation ID"), el("dd", {}, ev ? idCell(ev.id) : "-"),
        el("dt", {}, "Method"), el("dd", {}, ev ? ev.method : "-")),
      el("div", { class: "detail-grid" },
        treeCard("Structure source specification", detail.source_spec),
        treeCard("Structure provenance", detail.structure_provenance),
        ev && treeCard("Method specification", ev.method_spec),
        ev && treeCard("Evaluation provenance", ev.provenance)));
  }).catch((error) => {
    state.memberCache.delete(key);
    inner.replaceChildren(el("p", { class: "error" }, error.message));
  });
  return el("tr", { class: "detail-row" }, cell);
}

// ---------------------------------------------------------------- charts

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children.flat()) if (child) node.append(child);
  return node;
}

function niceTicks(min, max, count = 5) {
  if (!(max > min)) return [min];
  const raw = (max - min) / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
  const ticks = [];
  for (let t = Math.ceil(min / step) * step; t <= max + step * 1e-9; t += step) ticks.push(Number(t.toPrecision(12)));
  return ticks;
}

// A column whose top corners are rounded (4px data-end) and whose base is square.
function columnPath(x, y, width, height) {
  const r = Math.min(4, width / 2, height);
  return `M${x},${y + height}V${y + r}Q${x},${y} ${x + r},${y}H${x + width - r}Q${x + width},${y} ${x + width},${y + r}V${y + height}Z`;
}

function chartFrame(card) {
  const tooltip = el("div", { class: "tooltip", role: "status" });
  const host = el("div", { class: "chart" });
  card.append(host);
  host.append(tooltip);
  const show = (event, lines) => {
    tooltip.replaceChildren(...lines.map(([value, label]) =>
      el("div", {}, el("strong", {}, value), label ? el("span", { class: "muted" }, ` ${label}`) : null)));
    tooltip.style.display = "block";
    const box = host.getBoundingClientRect();
    const target = event.target.getBoundingClientRect();
    const left = Math.min(Math.max(target.left - box.left + target.width / 2 - tooltip.offsetWidth / 2, 0), box.width - tooltip.offsetWidth);
    tooltip.style.left = `${left}px`;
    tooltip.style.top = `${Math.max(target.top - box.top - tooltip.offsetHeight - 6, 0)}px`;
  };
  const hide = () => { tooltip.style.display = "none"; };
  return { host, show, hide };
}

function drawWhenSized(host, render) {
  let width = 0;
  new ResizeObserver(() => {
    const next = Math.floor(host.clientWidth);
    if (next && next !== width) { width = next; render(width); }
  }).observe(host);
}

// Histogram: bins = [{lo, hi, count, ordinals?}]. Clicking a bin with ordinals selects those members.
function histogram(card, bins, { unit, onSelect }) {
  const { host, show, hide } = chartFrame(card);
  const height = 170, margin = { top: 10, right: 8, bottom: 30, left: 44 };
  drawWhenSized(host, (width) => {
    host.querySelector("svg")?.remove();
    const plotW = width - margin.left - margin.right, plotH = height - margin.top - margin.bottom;
    const lo = bins[0].lo, hi = bins[bins.length - 1].hi;
    const maxCount = Math.max(1, ...bins.map((b) => b.count));
    const yTicks = niceTicks(0, maxCount, 4).filter((t) => Number.isInteger(t));
    const yMax = Math.max(maxCount, yTicks[yTicks.length - 1]);
    const x = (v) => margin.left + ((v - lo) / (hi - lo || 1)) * plotW;
    const y = (v) => margin.top + plotH - (v / yMax) * plotH;
    const grid = yTicks.map((t) => svg("g", {},
      svg("line", { class: "grid", x1: margin.left, x2: width - margin.right, y1: y(t), y2: y(t) }),
      svg("text", { class: "tick", x: margin.left - 6, y: y(t), "text-anchor": "end", "dominant-baseline": "middle" }, document.createTextNode(t.toString()))));
    const xTicks = niceTicks(lo, hi, Math.max(2, Math.floor(plotW / 90))).map((t) => svg("text", {
      class: "tick", x: x(t), y: height - margin.bottom + 16, "text-anchor": "middle",
    }, document.createTextNode(formatNumber(t))));
    const bars = bins.map((bin) => {
      const x0 = x(bin.lo), x1 = x(bin.hi);
      const barW = Math.max(1, x1 - x0 - 2);
      const selectable = onSelect && bin.ordinals && bin.count > 0;
      const range = `${formatNumber(bin.lo)} – ${formatNumber(bin.hi)}${unit ? ` ${unit}` : ""}`;
      const lines = [[bin.count.toString(), bin.count === 1 ? "member" : "members"], [range]];
      if (selectable) lines.push(["", "click to filter members"]);
      return svg("g", { class: selectable ? "bin selectable" : "bin" },
        bin.count ? svg("path", { class: "bar", d: columnPath(x0 + 1, y(bin.count), barW, y(0) - y(bin.count)) }) : null,
        svg("rect", {
          class: "hit", x: x0, y: margin.top, width: Math.max(1, x1 - x0), height: plotH,
          tabindex: bin.count ? 0 : null,
          onpointerenter: (event) => show(event, lines), onpointerleave: hide,
          onfocus: (event) => show(event, lines), onblur: hide,
          onclick: selectable ? () => onSelect(range, bin.ordinals) : null,
          onkeydown: selectable ? (event) => { if (event.key === "Enter") onSelect(range, bin.ordinals); } : null,
        }));
    });
    host.prepend(svg("svg", { width, height, role: "img", "aria-label": "Histogram" },
      grid,
      svg("line", { class: "axis", x1: margin.left, x2: width - margin.right, y1: y(0), y2: y(0) }),
      xTicks, bars));
  });
}

function binValues(values, ordinals) {
  const finite = values.map((v, i) => [v, ordinals[i]]).filter(([v]) => Number.isFinite(v));
  let lo = Math.min(...finite.map(([v]) => v)), hi = Math.max(...finite.map(([v]) => v));
  if (lo === hi) { lo -= 0.5; hi += 0.5; }
  const count = Math.min(40, Math.max(5, Math.ceil(Math.sqrt(finite.length))));
  const width = (hi - lo) / count;
  const bins = Array.from({ length: count }, (_, i) => ({ lo: lo + i * width, hi: lo + (i + 1) * width, count: 0, ordinals: [] }));
  for (const [v, ordinal] of finite) {
    const bin = bins[Math.min(count - 1, Math.floor((v - lo) / width))];
    bin.count += 1;
    bin.ordinals.push(ordinal);
  }
  return bins;
}

function statsTable(stats, unit) {
  if (!stats.n) return el("p", { class: "muted" }, "No finite values.");
  const cells = [["n", stats.n.toString()], ["min", formatNumber(stats.min)], ["mean", formatNumber(stats.mean)],
    ["std", formatNumber(stats.std)], ["max", formatNumber(stats.max)]];
  return el("table", { class: "stats" },
    el("thead", {}, el("tr", {}, cells.map(([k]) => el("th", {}, k)))),
    el("tbody", {}, el("tr", {}, cells.map(([, v]) => el("td", { class: "num" }, v)))),
    unit ? el("caption", {}, `values in ${unit}`) : null);
}

function propertyCard(series, onSelect) {
  const unit = series.unit ?? "";
  const modes = [];
  if (series.values.length) {
    modes.push({ label: `Per structure: ${series.per_member}`, unit, values: series.values });
    if (series.kind === "scalar") {
      modes.push({ label: "Per structure, divided by atom count", unit: unit ? `${unit}/atom` : "per atom",
        values: series.values.map((v, i) => v / series.natoms[i]) });
    }
  }
  if (series.pooled) modes.push({ label: `All atoms: ${series.pooled.label}`, unit, pooled: series.pooled });
  const card = el("div", { class: "card chart-card" },
    el("h3", {}, series.property, unit ? el("span", { class: "muted" }, ` [${unit}]`) : null),
    el("div", { class: "muted subtitle" }, series.method));
  if (!modes.length) return card.append(el("p", { class: "muted" }, "No finite values.")), card;
  const body = el("div");
  const render = (mode) => {
    body.replaceChildren();
    if (mode.pooled) {
      const { edges, counts } = mode.pooled.histogram;
      histogram(body, counts.map((count, i) => ({ lo: edges[i], hi: edges[i + 1], count })), { unit: mode.unit });
      body.append(statsTable(mode.pooled.stats, mode.unit));
    } else {
      histogram(body, binValues(mode.values, series.ordinals), {
        unit: mode.unit,
        onSelect: (range, ordinals) => onSelect(`${series.property} ${range}`, ordinals),
      });
      const v = mode.values;
      const mean = v.reduce((a, b) => a + b, 0) / v.length;
      body.append(statsTable({ n: v.length, min: Math.min(...v), max: Math.max(...v), mean,
        std: Math.sqrt(v.reduce((a, b) => a + (b - mean) ** 2, 0) / v.length) }, mode.unit));
    }
  };
  if (modes.length > 1) {
    const select = el("select", { "aria-label": "Distribution" }, modes.map((m, i) => el("option", { value: i }, m.label)));
    select.addEventListener("change", () => render(modes[select.value]));
    card.append(select);
  } else {
    card.append(el("div", { class: "muted subtitle" }, modes[0].label));
  }
  card.append(body);
  render(modes[0]);
  return card;
}

function coverageCard(summary) {
  const rows = summary.iterations.map((r) => ({ ...r, label: r.iteration ?? "untagged" }));
  const card = el("div", { class: "card chart-card" },
    el("h3", {}, "Evaluation coverage by iteration"),
    el("div", { class: "legend" },
      el("span", {}, el("i", { class: "swatch s1" }), "evaluated"),
      el("span", {}, el("i", { class: "swatch s2" }), "missing evaluation")));
  const { host, show, hide } = chartFrame(card);
  const height = 170, margin = { top: 10, right: 8, bottom: 30, left: 44 };
  drawWhenSized(host, (width) => {
    host.querySelector("svg")?.remove();
    const plotW = width - margin.left - margin.right, plotH = height - margin.top - margin.bottom;
    const maxTotal = Math.max(1, ...rows.map((r) => r.evaluated + r.missing));
    const yTicks = niceTicks(0, maxTotal, 4).filter((t) => Number.isInteger(t));
    const yMax = Math.max(maxTotal, yTicks[yTicks.length - 1]);
    const y = (v) => margin.top + plotH - (v / yMax) * plotH;
    const slot = plotW / rows.length;
    const barW = Math.min(24, slot * 0.6);
    const labelEvery = Math.ceil(rows.length / Math.max(1, Math.floor(plotW / 48)));
    const columns = rows.map((row, i) => {
      const cx = margin.left + slot * (i + 0.5);
      const x0 = cx - barW / 2;
      const evalTop = y(row.evaluated), totalTop = y(row.evaluated + row.missing);
      const segments = [];
      if (row.evaluated) {
        segments.push(row.missing
          ? svg("rect", { class: "bar s1", x: x0, y: evalTop, width: barW, height: y(0) - evalTop })
          : svg("path", { class: "bar s1", d: columnPath(x0, evalTop, barW, y(0) - evalTop) }));
      }
      if (row.missing) {
        const top = totalTop, bottom = row.evaluated ? evalTop - 2 : y(0);
        if (bottom > top) segments.push(svg("path", { class: "bar s2", d: columnPath(x0, top, barW, bottom - top) }));
      }
      const lines = [[row.label], [row.evaluated.toString(), "evaluated"], [row.missing.toString(), "missing evaluation"]];
      return svg("g", { class: "bin" }, segments,
        i % labelEvery === 0 ? svg("text", { class: "tick", x: cx, y: height - margin.bottom + 16, "text-anchor": "middle" }, document.createTextNode(row.label)) : null,
        svg("rect", { class: "hit", x: cx - slot / 2, y: margin.top, width: slot, height: plotH, tabindex: 0,
          onpointerenter: (e) => show(e, lines), onpointerleave: hide, onfocus: (e) => show(e, lines), onblur: hide }));
    });
    host.prepend(svg("svg", { width, height, role: "img", "aria-label": "Evaluation coverage by iteration" },
      yTicks.map((t) => svg("g", {},
        svg("line", { class: "grid", x1: margin.left, x2: width - margin.right, y1: y(t), y2: y(t) }),
        svg("text", { class: "tick", x: margin.left - 6, y: y(t), "text-anchor": "end", "dominant-baseline": "middle" }, document.createTextNode(t.toString())))),
      svg("line", { class: "axis", x1: margin.left, x2: width - margin.right, y1: y(0), y2: y(0) }),
      columns));
  });
  card.append(el("details", { class: "table-view" }, el("summary", {}, "Table"),
    el("table", { class: "stats" },
      el("thead", {}, el("tr", {}, el("th", {}, "iteration"), el("th", {}, "evaluated"), el("th", {}, "missing"))),
      el("tbody", {}, rows.map((r) => el("tr", {}, el("td", {}, r.label),
        el("td", { class: "num" }, r.evaluated.toString()), el("td", { class: "num" }, r.missing.toString())))))));
  return card;
}

function statTile(label, value, note) {
  return el("div", { class: "tile" }, el("div", { class: "tile-label" }, label),
    el("div", { class: "tile-value" }, value), note ? el("div", { class: "muted tile-note" }, note) : null);
}

function summarySection(aggregationId, onSelect) {
  const section = el("section", {}, el("h2", {}, "Summary"), el("p", { class: "muted" }, "Computing property distributions…"));
  api(`aggregations/${encodeURIComponent(aggregationId)}/summary`).then((summary) => {
    const methods = new Set(summary.properties.map((p) => p.method));
    const charts = [];
    if (summary.iterations.length > 1 || summary.missing) charts.push(coverageCard(summary));
    for (const series of summary.properties) charts.push(propertyCard(series, onSelect));
    section.replaceChildren(el("h2", {}, "Summary"),
      el("div", { class: "tiles" },
        statTile("Members", summary.members.toString()),
        statTile("Evaluated", summary.evaluated.toString(),
          summary.members ? `${Math.round((100 * summary.evaluated) / summary.members)}%` : null),
        statTile("Missing evaluation", summary.missing.toString()),
        statTile("Methods", methods.size.toString())),
      charts.length ? el("div", { class: "chart-grid" }, charts) : el("p", { class: "muted" }, "No numeric properties."));
  }).catch((error) => {
    section.replaceChildren(el("h2", {}, "Summary"), el("p", { class: "error" }, error.message));
  });
  return section;
}

// ---------------------------------------------------------------- extxyz export

// Groupings offered for splitting or filtering an export.
const EXPORT_GROUPINGS = {
  none: { label: "Whole aggregation" },
  formula: { label: "Stoichiometry", key: (m) => m.formula },
  iteration: { label: "Iteration", key: (m) => (m.iteration ? `iteration-${m.iteration}` : "untagged") },
  tag: { label: "Tag prefix…" },
};

// Export panel of an aggregation page. Exports all members (strict: each needs
// an evaluation) or the selected ones (those without an evaluation are written as
// structures only). Frames of a served extxyz file are copied verbatim.
// Returns { element, refresh, open(scope) }.
function exportPanel(agg, getPicks) {
  const view = { scope: "all", grouping: "none", prefix: "role:", output: "split", excluded: new Set() };
  const scopeChoice = el("div", { class: "export-output export-scope" });
  // Property names written into the extxyz file (the CLI's --energy-label, ...).
  const field = (name, label, value) => el("label", { title: `Name of the ${label.toLowerCase()} in the file (--${name.replaceAll("_", "-")})` },
    el("span", { class: "muted" }, label), el("input", { type: "text", name, value, spellcheck: "false" }));
  const status = el("span", { class: "muted" });
  const button = el("button", { class: "primary", type: "submit" }, "Download extxyz");
  // extxyz keeps evaluations; VASP (one POSCAR per member) and CIF hold geometry.
  const formatSelect = el("select", { "aria-label": "Format", class: "export-format" },
    [["extxyz", "extxyz"], ["vasp", "VASP POSCAR (geometry)"], ["cif", "CIF (geometry)"]].map(([value, label]) => el("option", { value }, label)));
  const geometryOnly = () => formatSelect.value !== "extxyz";
  const labelFields = el("div", { class: "export-labels" });
  const prefixInput = el("input", { type: "text", value: view.prefix, class: "prefix-input", spellcheck: "false", "aria-label": "Tag prefix" });
  const groupingSelect = el("select", { "aria-label": "Group by" },
    Object.entries(EXPORT_GROUPINGS).map(([value, g]) => el("option", { value }, g.label)));
  const groupBox = el("div", { class: "export-groups" });
  const outputChoice = el("div", { class: "export-output" },
    ["split", "single"].map((value) => el("label", { class: "check" },
      el("input", { type: "radio", name: "export-output", value, checked: view.output === value,
        onchange: () => { view.output = value; refresh(); } }),
      value === "split" ? "One file per group (zip)" : "Single file with the selected groups")));

  function keyOf(member) {
    if (view.grouping === "tag") {
      const tags = member.tags.filter((t) => t.startsWith(view.prefix)).map((t) => t.slice(view.prefix.length));
      return tags.length ? tags.join("+") : "(no tag)";
    }
    return EXPORT_GROUPINGS[view.grouping].key(member);
  }

  const scopeMembers = () => (view.scope === "picked" ? agg.members.filter((m) => getPicks().has(m.ordinal)) : agg.members);

  function groups() {
    const base = agg.name || agg.id;
    if (view.grouping === "none") return [{ key: view.scope === "picked" ? `${base.replace(/\.extxyz$/, "")}_selected` : base, members: scopeMembers() }];
    const map = new Map();
    for (const member of scopeMembers()) {
      const key = keyOf(member);
      if (!map.has(key)) map.set(key, []);
      map.get(key).push(member);
    }
    return [...map.entries()].map(([key, members]) => ({ key, members }))
      .sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true }));
  }

  function refresh() {
    const pickedCount = getPicks().size;
    if (view.scope === "picked" && !pickedCount) view.scope = "all";
    scopeChoice.replaceChildren(...[["all", `All members (${agg.members.length})`],
      ["picked", pickedCount ? `Selected members (${pickedCount})` : "Selected members (tick them in the table below)"]].map(([value, text]) =>
      el("label", { class: "check" }, el("input", { type: "radio", name: "export-scope", value, checked: view.scope === value,
        disabled: value === "picked" && !pickedCount, onchange: () => { view.scope = value; view.excluded.clear(); refresh(); } }), text)));
    const all = groups();
    const grouped = view.grouping !== "none";
    prefixInput.hidden = view.grouping !== "tag";
    outputChoice.hidden = !grouped;
    groupBox.replaceChildren();
    if (grouped) {
      const setAll = (include) => { for (const g of all) (include ? view.excluded.delete(g.key) : view.excluded.add(g.key)); refresh(); };
      groupBox.append(
        el("div", { class: "export-groups-head" }, el("span", { class: "muted" }, `${all.length} groups`),
          el("button", { type: "button", class: "small", onclick: () => setAll(true) }, "All"),
          el("button", { type: "button", class: "small", onclick: () => setAll(false) }, "None")),
        el("div", { class: "export-group-list" }, all.map((g) => {
          const missing = g.members.filter((m) => !m.evaluation_id).length;
          return el("label", { class: "check" },
            el("input", { type: "checkbox", checked: !view.excluded.has(g.key), onchange: (event) => {
              if (event.target.checked) view.excluded.delete(g.key); else view.excluded.add(g.key);
              refresh();
            } }),
            el("span", {}, el("code", {}, g.key), el("span", { class: "muted" },
              ` ${g.members.length} member${g.members.length === 1 ? "" : "s"}${missing ? `, ${missing} without evaluation` : ""}`)));
        })));
    }
    const selected = all.filter((g) => !grouped || !view.excluded.has(g.key));
    const members = selected.flatMap((g) => g.members);
    const missing = state.file || geometryOnly() ? 0 : members.filter((m) => !m.evaluation_id).length;
    const strict = view.scope === "all";
    const files = grouped && view.output === "split" ? selected.length : 1;
    labelFields.hidden = geometryOnly();
    const format = formatSelect.value === "vasp" ? "POSCAR" : formatSelect.value;
    const zipped = files > 1 || (formatSelect.value === "vasp" && members.length > 1);
    button.disabled = !members.length || (strict && missing > 0);
    button.textContent = zipped ? `Download zip (${members.length} structures, ${format})` : `Download ${format} (${members.length} frames)`;
    status.className = "muted";
    status.textContent = !members.length ? "No members selected."
      : strict && missing ? `Exporting all members needs an evaluation for each; ${missing} ${missing === 1 ? "has" : "have"} none. Select members to export them as structures only.`
        : missing ? `${missing} without an evaluation ${missing === 1 ? "is" : "are"} written as ${missing === 1 ? "a structure" : "structures"} only.` : "";
    return { selected, members, files };
  }

  groupingSelect.addEventListener("change", () => { view.grouping = groupingSelect.value; view.excluded.clear(); refresh(); });
  prefixInput.addEventListener("change", () => { view.prefix = prefixInput.value; view.excluded.clear(); refresh(); });

  formatSelect.addEventListener("change", refresh);
  labelFields.append(...(state.file
    ? [el("p", { class: "muted export-verbatim" }, "Frames are copied verbatim from the file, in file order.")]
    : [field("energy_label", "Energy property", "REF_energy"), field("forces_label", "Forces property", "REF_forces"),
      field("node_energy_label", "Per-atom energy property", "REF_node_energy"),
      el("label", { class: "check" }, el("input", { type: "checkbox", name: "include_node_energy", value: "1" }), "Include per-atom energies")]));
  const form = el("form", { class: "export-form" },
    scopeChoice,
    el("label", {}, el("span", { class: "muted" }, "Format"), formatSelect),
    labelFields,
    el("div", { class: "export-split" },
      el("div", { class: "inline-fields" }, el("span", { class: "muted" }, "Group by"), groupingSelect, prefixInput),
      groupBox, outputChoice),
    el("div", { class: "export-actions" }, button, status));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const { selected, members, files } = refresh();
    if (button.disabled) return;
    const base = (agg.name || agg.id).replace(/\.extxyz$/, "");
    const fileList = files > 1
      ? selected.map((g) => ({ name: `${base}_${g.key}`, ordinals: g.members.map((m) => m.ordinal) }))
      : [{ name: view.grouping !== "none" ? base : selected[0].key.replace(/\.extxyz$/, ""), ordinals: members.map((m) => m.ordinal) }];
    const data = new FormData(form);
    const payload = {
      ...(state.file ? {} : {
        energy_label: data.get("energy_label"), forces_label: data.get("forces_label"),
        node_energy_label: data.get("node_energy_label"), include_node_energy: data.get("include_node_energy") === "1",
      }),
      include_unevaluated: view.scope === "picked", archive_name: base, files: fileList, format: formatSelect.value,
    };
    button.disabled = true;
    status.className = "muted";
    status.textContent = "Exporting…";
    try {
      const filename = await downloadExport(`api/aggregations/${encodeURIComponent(agg.id)}/extxyz`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
      });
      refresh();
      status.textContent = `Downloaded ${filename} (${members.length} frames).`;
    } catch (error) {
      status.className = "error";
      status.textContent = error.message;
      button.disabled = false;
    }
  });
  refresh();
  const element = el("details", { class: "card export" }, el("summary", {}, "Export (extxyz, VASP, CIF)"), form);
  return {
    element,
    refresh,
    open(scope) {
      view.scope = scope;
      view.excluded.clear();
      refresh();
      element.open = true;
      element.scrollIntoView({ behavior: "smooth", block: "start" });
    },
  };
}

// ---------------------------------------------------------------- routing

function route() {
  const structure = location.hash.match(/^#\/structures\/([^?]+)(?:\?(.*))?$/);
  if (structure) {
    state.current = null;
    renderSidebar();
    renderStructurePage(decodeURIComponent(structure[1]), new URLSearchParams(structure[2] ?? ""));
    return;
  }
  leaveStructurePage();
  const match = location.hash.match(/^#\/aggregations\/(.+)$/);
  if (match) renderAggregation(decodeURIComponent(match[1]));
  else renderOverview();
}

// Sidebar visibility, remembered per browser.
function setupSidebarToggle() {
  const button = $("#sidebar-toggle");
  const apply = (hidden) => {
    document.body.classList.toggle("sidebar-hidden", hidden);
    button.setAttribute("aria-expanded", String(!hidden));
    button.title = hidden ? "Show sidebar" : "Hide sidebar";
  };
  // On a narrow screen the sidebar sits above the page: hidden until asked
  // for, and hidden again once an aggregation is picked. The choice made on a
  // wide screen is remembered.
  const narrow = window.matchMedia("(max-width: 760px)");
  let hidden = narrow.matches;
  if (!narrow.matches) try { hidden = localStorage.getItem("stoms.sidebar") === "hidden"; } catch { /* storage unavailable */ }
  apply(hidden);
  button.addEventListener("click", () => {
    hidden = !hidden;
    apply(hidden);
    if (!narrow.matches) try { localStorage.setItem("stoms.sidebar", hidden ? "hidden" : "shown"); } catch { /* storage unavailable */ }
  });
  window.addEventListener("hashchange", () => { if (narrow.matches && !hidden) { hidden = true; apply(hidden); } });
}

// -------------------------------------------------------- From SMILES modal

function isAdvancedViewerProfile() {
  const fromBridge = window.STOMS_VIEWER_BRIDGE?.getProfile?.();
  if (fromBridge) return fromBridge === "advanced";
  try {
    return localStorage.getItem("stoms.viewer.profile") === "advanced";
  } catch {
    return false;
  }
}

function openSmilesModal() {
  if (!state.canAdd) return;
  document.querySelector(".smiles-backdrop")?.remove();

  const previousFocus = document.activeElement;
  let busy = false;

  const smilesInput = el("input", {
    id: "smiles-input",
    type: "text",
    class: "smiles-input mono",
    placeholder: "e.g. CCO, A.B (mixture), or Reactants>>Products",
    spellcheck: "false",
    autocomplete: "off",
    required: true,
  });
  const nameInput = el("input", {
    id: "smiles-name",
    type: "text",
    class: "smiles-input",
    placeholder: "Optional name (defaults to SMILES)",
  });
  const addHsInput = el("input", {
    id: "smiles-add-hs",
    type: "checkbox",
    checked: true,
  });
  const embeddingSelect = el("select", { id: "smiles-embedding" },
    ["ETKDGv3", "ETKDGv2", "ETKDG", "KDG", "DG"].map((val) => el("option", { value: val }, val)));
  const ffSelect = el("select", { id: "smiles-force-field" }, [
    ["MMFF94", "MMFF94 (UFF fallback)"],
    ["MMFF94s", "MMFF94s (UFF fallback)"],
    ["UFF", "UFF"],
    ["none", "None"],
  ].map(([val, label]) => el("option", { value: val }, label)));
  const maxItersInput = el("input", {
    id: "smiles-max-iters",
    type: "number",
    min: "1",
    max: "5000",
    step: "1",
    value: "200",
    class: "smiles-input",
  });
  const numConfsInput = el("input", {
    id: "smiles-num-confs",
    type: "number",
    min: "1",
    max: "100",
    step: "1",
    value: "1",
    class: "smiles-input",
  });
  const seedInput = el("input", {
    id: "smiles-seed",
    type: "number",
    min: "0",
    step: "1",
    value: "42",
    placeholder: "blank = random",
    class: "smiles-input",
  });
  const smallRingInput = el("input", {
    id: "smiles-small-ring",
    type: "checkbox",
    checked: true,
  });
  const macrocycleInput = el("input", {
    id: "smiles-macrocycle",
    type: "checkbox",
    checked: true,
  });
  const separateFragmentsInput = el("input", {
    id: "smiles-separate-fragments",
    type: "checkbox",
    checked: false,
  });

  const advancedDetails = el("details", {
    class: "smiles-advanced",
    open: isAdvancedViewerProfile(),
  },
  el("summary", {}, "Advanced RDKit options"),
  el("div", { class: "smiles-advanced-grid" },
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Embedding algorithm"),
      embeddingSelect),
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Force-field optimization"),
      ffSelect),
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Max iterations"),
      maxItersInput),
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Number of conformers"),
      numConfsInput),
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Random seed (blank = random)"),
      seedInput),
    el("div", { class: "smiles-checks" },
      el("label", { class: "check" }, addHsInput, "Add hydrogens"),
      el("label", { class: "check" }, smallRingInput, "Small-ring torsions"),
      el("label", { class: "check" }, macrocycleInput, "Macrocycle torsions"),
      el("label", { class: "check" }, separateFragmentsInput, "Load disconnected fragments as separate frames"))));

  const errorBox = el("p", {
    class: "smiles-error error",
    role: "alert",
    hidden: true,
  });
  const cancelBtn = el("button", { type: "button", class: "small" }, "Cancel");
  const submitBtn = el("button", { type: "submit", class: "primary" }, "Generate 3D");

  const close = () => {
    document.removeEventListener("keydown", onKeyDown, true);
    backdrop.remove();
    if (previousFocus && typeof previousFocus.focus === "function") {
      try { previousFocus.focus(); } catch { /* ignore */ }
    }
  };
  const onKeyDown = (event) => {
    if (event.key === "Escape" && !busy) {
      event.preventDefault();
      event.stopPropagation();
      close();
    }
  };
  document.addEventListener("keydown", onKeyDown, true);
  cancelBtn.addEventListener("click", () => { if (!busy) close(); });

  const clearError = () => {
    errorBox.hidden = true;
    errorBox.textContent = "";
  };
  smilesInput.addEventListener("input", clearError);

  const form = el("form", { class: "smiles-form" },
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "SMILES string"),
      smilesInput),
    el("label", { class: "smiles-field" },
      el("span", { class: "muted" }, "Name (optional)"),
      nameInput),
    advancedDetails,
    errorBox,
    el("div", { class: "smiles-actions" }, cancelBtn, submitBtn));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const smiles = smilesInput.value.trim();
    if (!smiles) {
      errorBox.textContent = "Please enter a SMILES string.";
      errorBox.hidden = false;
      smilesInput.focus();
      return;
    }
    const maxIters = Number.parseInt(maxItersInput.value, 10);
    const numConfs = Number.parseInt(numConfsInput.value, 10);
    const rawSeed = seedInput.value.trim();
    const seed = rawSeed === "" ? null : Number.parseInt(rawSeed, 10);
    if (!Number.isInteger(maxIters) || maxIters < 1 || maxIters > 5000) {
      errorBox.textContent = "Max iterations must be an integer between 1 and 5000.";
      errorBox.hidden = false;
      return;
    }
    if (!Number.isInteger(numConfs) || numConfs < 1 || numConfs > 100) {
      errorBox.textContent = "Number of conformers must be an integer between 1 and 100.";
      errorBox.hidden = false;
      return;
    }
    if (seed !== null && (!Number.isInteger(seed) || seed < 0)) {
      errorBox.textContent = "Random seed must be blank or a non-negative integer.";
      errorBox.hidden = false;
      return;
    }

    busy = true;
    submitBtn.disabled = true;
    cancelBtn.disabled = true;
    submitBtn.textContent = "Generating\u2026";
    clearError();

    const payload = {
      smiles,
      ...(nameInput.value.trim() ? { name: nameInput.value.trim() } : {}),
      add_hs: addHsInput.checked,
      embedding: embeddingSelect.value,
      force_field: ffSelect.value,
      max_iters: maxIters,
      num_confs: numConfs,
      seed,
      use_small_ring_torsions: smallRingInput.checked,
      use_macrocycle_torsions: macrocycleInput.checked,
      separate_fragments: separateFragmentsInput.checked,
    };

    try {
      const response = await fetch("api/structures/from-smiles", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const added = await readJson(response);
      state.aggregations = await api("aggregations");
      renderSidebar();
      close();
      if (added.is_reaction && added.reactants_id && added.products_id) {
        location.hash = `#/structures/${encodeURIComponent(added.reactants_id)}?compare=${encodeURIComponent(added.products_id)}&from=${encodeURIComponent(added.id)}`;
      } else {
        location.hash = firstStructureHash([added]);
      }
    } catch (error) {
      busy = false;
      submitBtn.disabled = false;
      cancelBtn.disabled = false;
      submitBtn.textContent = "Generate 3D";
      errorBox.textContent = error.message || "Could not generate 3D structure from SMILES.";
      errorBox.hidden = false;
    }
  });

  const dialog = el("div", {
    class: "smiles-dialog",
    role: "dialog",
    "aria-modal": "true",
    "aria-labelledby": "smiles-dialog-title",
  },
  el("h2", { id: "smiles-dialog-title" }, "From SMILES"),
  el("p", { class: "smiles-summary muted" },
    "Generate 3D structures with RDKit from a single molecule, dot-separated mixture (A.B), or reaction SMILES (Reactants>>Products)."),
  form);

  const backdrop = el("div", {
    class: "smiles-backdrop",
    onclick: (event) => { if (event.target === backdrop && !busy) close(); },
  }, dialog);

  document.body.append(backdrop);
  smilesInput.focus();
}

window.STOMS_OPEN_SMILES_DIALOG = openSmilesModal;

// "Add structures" in the sidebar: open files, then show the first one's aggregation.
function setupAddFiles() {
  const input = $("#add-files-input"), button = $("#add-files");
  $("#from-smiles")?.addEventListener("click", () => openSmilesModal());
  button.addEventListener("click", () => input.click());
  input.addEventListener("change", async () => {
    const files = [...input.files];
    input.value = "";
    if (!files.length) return;
    button.disabled = true;
    button.textContent = "Adding…";
    const wasEmpty = state.empty && state.aggregations.length === 0;
    try {
      const added = await addStructureFiles(files);
      if (!added.length) return;
      location.hash = wasEmpty
        ? firstStructureHash(added)
        : `#/aggregations/${encodeURIComponent(added[0].id)}`;
    } catch (error) {
      window.alert(error.message);
      state.aggregations = await api("aggregations").catch(() => state.aggregations);
      renderSidebar();
    } finally {
      button.disabled = false;
      button.textContent = "+ Add structures";
    }
  });
}

async function start() {
  setupSidebarToggle();
  setupAddFiles();
  $("#agg-filter").addEventListener("input", renderSidebar);
  try {
    const [overview, aggregations] = await Promise.all([api("ledger"), api("aggregations")]);
    // Shortened at the start when it does not fit, so the file name stays.
    $("#ledger-label").replaceChildren(el("bdi", {}, overview.ledger));
    $("#ledger-label").title = overview.ledger;
    if (overview.version) $("#stoms-version").textContent = overview.version;
    state.file = Boolean(overview.file);
    state.empty = Boolean(overview.empty);
    state.canAdd = overview.can_add !== false;
    state.desktop = Boolean(overview.desktop);
    state.version = overview.version || "";
    state.desktopVariant = overview.desktop_variant ?? null;
    state.smilesAvailable = Boolean(overview.smiles_available);
    $("#add-files").hidden = !state.canAdd;
    const fromSmilesBtn = $("#from-smiles");
    if (fromSmilesBtn) fromSmilesBtn.hidden = !state.canAdd;
    state.aggregations = aggregations;
    if (state.desktop && typeof initDesktopMenu === "function") {
      initDesktopMenu({
        version: state.version,
        variant: state.desktopVariant,
        canAdd: () => state.canAdd,
        openFileFallback: () => { $("#add-files-input")?.click(); },
      });
    }
  } catch (error) {
    setMain(el("p", { class: "error" }, `Could not reach the STOMS server: ${error.message}`));
    return;
  }
  window.addEventListener("hashchange", route);
  route();
}

start();
