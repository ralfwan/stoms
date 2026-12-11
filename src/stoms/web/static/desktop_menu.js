"use strict";

// Live in-app desktop menu bar for `stoms app` (standalone desktop GUI only).
// Only mounted when `initDesktopMenu()` is called from `app.js` after
// `/api/ledger` reports `desktop: true`. Never shown in `stoms web`, Jupyter,
// or standalone HTML exports.

function initDesktopMenu(options = {}) {
  if (document.getElementById("desktop-menubar")) return;

  const isMac = /mac/i.test(navigator.platform || navigator.userAgent || "");
  const modKey = isMac ? "⌘" : "Ctrl+";
  const canAdd = typeof options.canAdd === "function" ? options.canAdd : () => true;
  const openFileFallback = typeof options.openFileFallback === "function"
    ? options.openFileFallback
    : () => { document.getElementById("add-files-input")?.click(); };

  let openMenuKey = null;
  let pluginState = { loaded: false, loading: false, error: null, data: null };
  const busyPlugins = new Set();
  let statusTimer = 0;

  const getBridge = () => window.STOMS_VIEWER_BRIDGE || null;

  const statusEl = el("span", {
    class: "desktop-menu-status",
    role: "status",
    "aria-live": "polite",
  });

  function showStatus(message, { error = false, persist = false } = {}) {
    clearTimeout(statusTimer);
    statusEl.textContent = message || "";
    statusEl.classList.toggle("is-error", Boolean(error));
    if (message && !persist) {
      statusTimer = setTimeout(() => {
        statusEl.textContent = "";
        statusEl.classList.remove("is-error");
      }, 5000);
    }
  }

  async function refreshPlugins() {
    if (pluginState.loading) return;
    pluginState.loading = true;
    try {
      const response = await fetch("api/plugins");
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        throw new Error(body?.error || `HTTP ${response.status}`);
      }
      pluginState.data = await response.json();
      pluginState.error = null;
      pluginState.loaded = true;
    } catch (error) {
      pluginState.error = error.message;
    } finally {
      pluginState.loading = false;
      if (openMenuKey === "features") renderDropdown("features");
    }
  }

  async function runPluginAction(plugin, action) {
    if (busyPlugins.has(plugin.name)) return;
    busyPlugins.add(plugin.name);
    const verb = action === "uninstall" ? "Removing" : action === "update" ? "Updating" : "Activating";
    showStatus(`${verb} ${plugin.label}…`, { persist: true });
    if (openMenuKey === "features") renderDropdown("features");
    try {
      const endpoint = action === "uninstall" ? "api/plugins/uninstall" : "api/plugins/install";
      const payload = action === "uninstall"
        ? { name: plugin.name }
        : { name: plugin.name, upgrade: action === "update" };
      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await response.json().catch(() => null);
      if (!response.ok) {
        throw new Error(body?.error || `HTTP ${response.status}`);
      }
      const doneVerb = action === "uninstall" ? "removed" : action === "update" ? "updated" : "activated";
      showStatus(`${plugin.label} ${doneVerb}.`);
    } catch (error) {
      showStatus(`${plugin.label}: ${error.message}`, { error: true });
    } finally {
      busyPlugins.delete(plugin.name);
      await refreshPlugins();
    }
  }

  function triggerOpenFile() {
    if (window.pywebview?.api?.open_file) {
      try {
        const res = window.pywebview.api.open_file();
        if (res && typeof res.catch === "function") {
          res.catch((error) => showStatus(`Open file failed: ${error?.message || error}`, { error: true }));
        }
      } catch (error) {
        showStatus(`Open file failed: ${error?.message || error}`, { error: true });
      }
      return;
    }
    openFileFallback();
  }

  function triggerQuit() {
    if (window.pywebview?.api?.quit) {
      try {
        window.pywebview.api.quit();
      } catch { /* ignore */ }
    }
  }

  function openAboutModal() {
    closeMenu();
    document.getElementById("desktop-about-backdrop")?.remove();

    const variantRaw = pluginState.data?.variant || options.variant || "desktop";
    const variantLabel = variantRaw === "full"
      ? "Full (all optional features bundled)"
      : variantRaw === "lite"
        ? "Lite (on-demand features)"
        : String(variantRaw);
    const versionText = options.version || document.getElementById("stoms-version")?.textContent || "—";
    const serverUrl = window.location.origin;

    const closeBtn = el("button", { type: "button", class: "primary desktop-about-close" }, "Close");
    const dialog = el("div", {
      class: "desktop-about-dialog",
      role: "dialog",
      "aria-modal": "true",
      "aria-labelledby": "desktop-about-title",
    },
      el("h2", { id: "desktop-about-title" }, "About STOMS"),
      el("p", { class: "muted" }, "Standalone desktop atomic structure viewer and builder."),
      el("dl", { class: "facts desktop-about-facts" },
        el("dt", {}, "Version"), el("dd", {}, versionText),
        el("dt", {}, "Build variant"), el("dd", {}, variantLabel),
        el("dt", {}, "Local server"), el("dd", {}, el("code", {}, serverUrl))),
      el("div", { class: "desktop-about-actions" }, closeBtn));

    const backdrop = el("div", {
      id: "desktop-about-backdrop",
      class: "desktop-about-backdrop",
    }, dialog);

    const dismiss = () => {
      backdrop.remove();
      window.removeEventListener("keydown", onAboutKey, true);
    };
    const onAboutKey = (event) => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        dismiss();
      }
    };
    closeBtn.addEventListener("click", dismiss);
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) dismiss();
    });
    window.addEventListener("keydown", onAboutKey, true);
    document.body.append(backdrop);
    closeBtn.focus();
  }

  function menuItemsFor(key) {
    const bridge = getBridge();
    const hasViewer = Boolean(bridge);

    if (key === "file") {
      return [
        { id: "file.open", label: "Open File…", shortcut: `${modKey}O`, action: triggerOpenFile },
        {
          id: "file.from-smiles",
          label: "From SMILES…",
          disabled: !canAdd(),
          action: () => window.STOMS_OPEN_SMILES_DIALOG?.(),
        },
        { sep: true },
        { id: "file.export-png", label: "Export PNG…", disabled: !hasViewer, action: () => bridge?.exportPng() },
        { id: "file.export-svg", label: "Export SVG…", disabled: !hasViewer, action: () => bridge?.exportSvg() },
        { id: "file.export-structure", label: "Export Structure…", disabled: !hasViewer, action: () => bridge?.exportStructure() },
        { id: "file.export-povray", label: "Export POV-Ray (.zip)…", disabled: !hasViewer, action: () => bridge?.exportPovray() },
        {
          id: "file.save-copy",
          label: "Save Copy to Session",
          disabled: !(hasViewer && bridge.isEditing() && canAdd()),
          action: () => bridge?.saveCopyToSession(),
        },
        { sep: true },
        { id: "file.quit", label: "Quit", shortcut: `${modKey}Q`, action: triggerQuit },
      ];
    }

    if (key === "edit") {
      const editing = Boolean(bridge?.isEditing());
      const selCount = bridge ? bridge.selectedCount() : 0;
      return [
        editing
          ? { id: "edit.discard", label: "Discard Copy", disabled: !hasViewer, action: () => bridge?.discardEditing() }
          : { id: "edit.start", label: "Start Editing a Copy", disabled: !hasViewer, action: () => bridge?.startEditing() },
        { sep: true },
        { id: "edit.undo", label: "Undo", shortcut: `${modKey}Z`, disabled: !(hasViewer && bridge.canUndo()), action: () => bridge?.undo() },
        { id: "edit.redo", label: "Redo", shortcut: isMac ? "⇧⌘Z" : "Ctrl+Shift+Z", disabled: !(hasViewer && bridge.canRedo()), action: () => bridge?.redo() },
        { sep: true },
        { id: "edit.select-all", label: "Select All Shown", disabled: !hasViewer, action: () => bridge?.selectAllShown() },
        { id: "edit.clear-selection", label: "Clear Selection", disabled: !(hasViewer && selCount > 0), action: () => bridge?.clearSelection() },
        { id: "edit.delete-selected", label: "Delete Selected", disabled: !(hasViewer && editing && selCount > 0), action: () => bridge?.deleteSelected() },
      ];
    }

    if (key === "view") {
      const model = bridge?.getModel();
      const profile = bridge?.getProfile();
      const comparing = Boolean(bridge?.isComparing());
      const sidebarVisible = !document.body.classList.contains("sidebar-hidden");
      return [
        {
          id: "view.sidebar",
          label: "Show Sidebar",
          shortcut: "Ctrl+B",
          checked: sidebarVisible,
          action: () => document.getElementById("sidebar-toggle")?.click(),
        },
        { id: "view.reset", label: "Reset View", disabled: !hasViewer, action: () => bridge?.resetView() },
        { sep: true },
        {
          id: "view.bonds",
          label: "Show Bonds",
          checked: hasViewer && bridge.getShowBonds(),
          disabled: !(hasViewer && bridge.canToggleBonds()),
          action: () => bridge?.toggleBonds(),
        },
        {
          id: "view.cell",
          label: "Show Unit Cell",
          checked: hasViewer && bridge.getShowCell(),
          disabled: !hasViewer,
          action: () => bridge?.toggleCell(),
        },
        {
          id: "view.axes",
          label: "Show Axes",
          checked: hasViewer && bridge.getShowAxes(),
          disabled: !hasViewer,
          action: () => bridge?.toggleAxes(),
        },
        {
          id: "view.labels",
          label: "Show Atom Labels",
          checked: hasViewer && bridge.getShowLabels(),
          disabled: !hasViewer,
          action: () => bridge?.toggleLabels(),
        },
        { sep: true },
        { id: "view.model.ball-and-stick", label: "Ball & Stick", checked: hasViewer && model === "ball-and-stick", disabled: !hasViewer, action: () => bridge?.setModel("ball-and-stick") },
        { id: "view.model.space-filling", label: "Spacefill", checked: hasViewer && model === "space-filling", disabled: !hasViewer, action: () => bridge?.setModel("space-filling") },
        { id: "view.model.stick", label: "Licorice", checked: hasViewer && model === "stick", disabled: !hasViewer, action: () => bridge?.setModel("stick") },
        { id: "view.model.wireframe", label: "Wireframe", checked: hasViewer && model === "wireframe", disabled: !hasViewer, action: () => bridge?.setModel("wireframe") },
        { sep: true },
        {
          id: "view.diff",
          label: "Highlight Differences",
          checked: comparing && bridge.isDiffHighlighted(),
          disabled: !comparing,
          action: () => bridge?.toggleHighlightDifferences(),
        },
        { id: "view.profile.simple", label: "Simple Profile", checked: hasViewer && profile === "simple", disabled: !hasViewer, action: () => bridge?.setProfile("simple") },
        { id: "view.profile.advanced", label: "Advanced Profile", checked: hasViewer && profile === "advanced", disabled: !hasViewer, action: () => bridge?.setProfile("advanced") },
      ];
    }

    if (key === "tools") {
      const activeTab = bridge?.getActiveTab();
      const tabDefs = [
        ["style", "Style"],
        ["select", "Select"],
        ["measure", "Measure"],
        ["info", "Symmetry"],
        ["planes", "Planes"],
        ["build", "Build"],
        ["save", "Save"],
      ];
      return tabDefs.map(([tabKey, label]) => ({
        id: `tools.${tabKey}`,
        label,
        checked: hasViewer && activeTab === tabKey,
        disabled: !(hasViewer && bridge.hasTab(tabKey)),
        action: () => bridge?.showTab(tabKey),
      }));
    }

    if (key === "features") {
      if (pluginState.loading && !pluginState.loaded) {
        return [{ id: "features.loading", label: "Loading features…", disabled: true }];
      }
      if (pluginState.error && !pluginState.data) {
        return [{ id: "features.error", label: `Features unavailable (${pluginState.error})`, disabled: true }];
      }
      const plugins = pluginState.data?.plugins || [];
      if (!plugins.length) {
        return [{ id: "features.none", label: "No optional features configured", disabled: true }];
      }
      const items = [];
      plugins.forEach((plugin, idx) => {
        if (idx > 0) items.push({ sep: true });
        const busy = busyPlugins.has(plugin.name);
        if (plugin.status === "built-in") {
          items.push({
            id: `features.${plugin.name}.builtin`,
            label: `${plugin.label} — Built-in`,
            checked: true,
            disabled: true,
          });
        } else if (plugin.status === "installed") {
          items.push({
            id: `features.${plugin.name}.installed`,
            label: `${plugin.label} — Installed`,
            checked: true,
            disabled: true,
          });
          items.push({
            id: `features.${plugin.name}.update`,
            label: busy ? `Updating ${plugin.label}…` : `Update ${plugin.label}`,
            disabled: busy,
            action: () => runPluginAction(plugin, "update"),
          });
          items.push({
            id: `features.${plugin.name}.remove`,
            label: busy ? `Removing ${plugin.label}…` : `Remove ${plugin.label}`,
            disabled: busy,
            action: () => runPluginAction(plugin, "uninstall"),
          });
        } else {
          items.push({
            id: `features.${plugin.name}.activate`,
            label: busy ? `Activating ${plugin.label}…` : `Activate ${plugin.label}…`,
            disabled: busy,
            action: () => runPluginAction(plugin, "install"),
          });
        }
      });
      return items;
    }

    if (key === "help") {
      return [
        { id: "help.search", label: "Search Controls…", shortcut: "/", disabled: !hasViewer, action: () => bridge?.focusSearch() },
        { sep: true },
        { id: "help.about", label: "About STOMS", action: openAboutModal },
      ];
    }

    return [];
  }

  const MENU_DEFS = [
    ["file", "File"],
    ["edit", "Edit"],
    ["view", "View"],
    ["tools", "Tools"],
    ["features", "Features"],
    ["help", "Help"],
  ];

  const menuEntries = new Map();
  const bar = el("nav", {
    id: "desktop-menubar",
    class: "desktop-menubar",
    role: "menubar",
    "aria-label": "Application menu",
  });

  function renderDropdown(key) {
    const entry = menuEntries.get(key);
    if (!entry) return;
    const { dropdown } = entry;
    dropdown.replaceChildren();
    for (const item of menuItemsFor(key)) {
      if (item.sep) {
        dropdown.append(el("div", { class: "desktop-menu-sep", role: "separator" }));
        continue;
      }
      const btn = el("button", {
        type: "button",
        class: "desktop-menu-item",
        role: item.checked !== undefined ? "menuitemcheckbox" : "menuitem",
        "data-menu-item": item.id,
        disabled: Boolean(item.disabled),
        ...(item.checked !== undefined ? { "aria-checked": String(Boolean(item.checked)) } : {}),
        onclick: (event) => {
          event.stopPropagation();
          if (item.disabled) return;
          closeMenu();
          item.action?.();
        },
      },
        el("span", { class: "desktop-menu-check", "aria-hidden": "true" }, item.checked ? "✓" : ""),
        el("span", { class: "desktop-menu-label" }, item.label),
        item.shortcut ? el("span", { class: "desktop-menu-shortcut" }, item.shortcut) : null);
      dropdown.append(btn);
    }
  }

  function closeMenu() {
    if (!openMenuKey) return;
    const entry = menuEntries.get(openMenuKey);
    if (entry) {
      entry.trigger.setAttribute("aria-expanded", "false");
      entry.group.classList.remove("open");
      entry.dropdown.hidden = true;
    }
    openMenuKey = null;
  }

  function openMenu(key) {
    if (openMenuKey && openMenuKey !== key) closeMenu();
    const entry = menuEntries.get(key);
    if (!entry) return;
    openMenuKey = key;
    if (key === "features") refreshPlugins();
    renderDropdown(key);
    entry.trigger.setAttribute("aria-expanded", "true");
    entry.group.classList.add("open");
    entry.dropdown.hidden = false;
  }

  for (const [key, label] of MENU_DEFS) {
    const trigger = el("button", {
      type: "button",
      class: "desktop-menu-trigger",
      role: "menuitem",
      "data-menu": key,
      "aria-haspopup": "true",
      "aria-expanded": "false",
      onclick: (event) => {
        event.stopPropagation();
        if (openMenuKey === key) closeMenu();
        else openMenu(key);
      },
      onmouseenter: () => {
        if (openMenuKey && openMenuKey !== key) openMenu(key);
      },
    }, label);
    const dropdown = el("div", {
      class: "desktop-menu-dropdown",
      role: "menu",
      "aria-label": label,
      hidden: true,
    });
    const group = el("div", { class: "desktop-menu-group" }, trigger, dropdown);
    menuEntries.set(key, { trigger, dropdown, group });
    bar.append(group);
  }

  bar.append(statusEl);

  document.addEventListener("click", (event) => {
    if (openMenuKey && !bar.contains(event.target)) closeMenu();
  });

  window.addEventListener("keydown", (event) => {
    // Escape closes any open dropdown.
    if (event.key === "Escape" && openMenuKey) {
      event.preventDefault();
      const prevKey = openMenuKey;
      closeMenu();
      menuEntries.get(prevKey)?.trigger.focus();
      return;
    }

    // Arrow navigation while a menu is open.
    if (openMenuKey && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
      event.preventDefault();
      const keys = MENU_DEFS.map(([k]) => k);
      const idx = keys.indexOf(openMenuKey);
      const nextIdx = (idx + (event.key === "ArrowRight" ? 1 : -1) + keys.length) % keys.length;
      openMenu(keys[nextIdx]);
      menuEntries.get(keys[nextIdx])?.trigger.focus();
      return;
    }

    if (openMenuKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      const entry = menuEntries.get(openMenuKey);
      const items = [...(entry?.dropdown.querySelectorAll("button.desktop-menu-item:not(:disabled)") ?? [])];
      if (!items.length) return;
      event.preventDefault();
      const activeIdx = items.indexOf(document.activeElement);
      const nextIdx = activeIdx < 0
        ? (event.key === "ArrowDown" ? 0 : items.length - 1)
        : (activeIdx + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items[nextIdx].focus();
      return;
    }

    // Desktop keyboard shortcuts: Ctrl+O / Cmd+O (Open File), Ctrl+Q / Cmd+Q (Quit).
    const mod = event.ctrlKey || event.metaKey;
    if (mod && !event.altKey && !event.shiftKey) {
      const lower = event.key.toLowerCase();
      if (lower === "b") {
        event.preventDefault();
        closeMenu();
        document.getElementById("sidebar-toggle")?.click();
        return;
      }
      if (lower === "o") {
        event.preventDefault();
        closeMenu();
        triggerOpenFile();
        return;
      }
      if (lower === "q" && window.pywebview?.api?.quit) {
        event.preventDefault();
        closeMenu();
        triggerQuit();
      }
    }
  });

  document.body.classList.add("desktop-mode");
  document.body.prepend(bar);
  refreshPlugins();
}
