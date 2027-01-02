(() => {
  const state = {
    cabinets: [],
    tags: [],
    stats: { cabinet_count: 0, drawer_count: 0, item_count: 0 },
    activeCabinetId: null,
    activeDrawerId: null,
    highlightDrawerId: null,
    activeTag: "",
    searchQuery: "",
    editLayout: false,
    viewMode: localStorage.getItem("hw_view") || (window.innerWidth <= 600 ? "list" : "grid"),
  };

  const $ = (id) => document.getElementById(id);

  // Theme
  const savedTheme = localStorage.getItem("hw_theme") || "dark";
  document.documentElement.setAttribute("data-theme", savedTheme);
  $("btnTheme").textContent = savedTheme === "dark" ? "☀️" : "🌙";

  $("btnTheme").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("hw_theme", next);
    $("btnTheme").textContent = next === "dark" ? "☀️" : "🌙";
  });

  function toast(msg, type = "info") {
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3000);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const isJson = (res.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await res.json() : null;
    if (!res.ok) {
      throw new Error((data && data.error) || `Request failed (${res.status})`);
    }
    return data;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function getActiveCabinet() {
    return state.cabinets.find((c) => c.id === state.activeCabinetId) || null;
  }

  function findDrawer(drawerId) {
    for (const cab of state.cabinets) {
      const d = cab.drawers.find((dr) => dr.id === drawerId);
      if (d) return { cabinet: cab, drawer: d };
    }
    return null;
  }

  // Load Catalog
  async function loadCatalog(keepDrawerOpen = false) {
    const data = await api("/api/catalog");
    state.cabinets = data.cabinets;
    state.tags = data.tags;
    state.stats = data.stats;

    if (!state.activeCabinetId || !state.cabinets.some((c) => c.id === state.activeCabinetId)) {
      state.activeCabinetId = state.cabinets[0] ? state.cabinets[0].id : null;
    }

    renderStats();
    renderTags();
    renderCabinets();

    if (state.searchQuery || state.activeTag) {
      await runSearch();
    }
    if (keepDrawerOpen && state.activeDrawerId) {
      const found = findDrawer(state.activeDrawerId);
      if (found) renderDrawerPanel(found.cabinet, found.drawer);
      else closeDrawerPanel();
    }
  }

  function renderStats() {
    const s = state.stats;
    $("statsText").textContent = `${s.cabinet_count} cab · ${s.drawer_count} drawers · ${s.item_count} items`;
  }

  function renderTags() {
    const strip = $("tagStrip");
    strip.innerHTML = "";
    const topTags = state.tags.slice(0, 18);
    topTags.forEach(({ tag, count }) => {
      const btn = document.createElement("button");
      btn.className = `tag-chip${state.activeTag.toLowerCase() === tag.toLowerCase() ? " active" : ""}`;
      btn.textContent = `${tag} (${count})`;
      btn.addEventListener("click", () => {
        state.activeTag = state.activeTag.toLowerCase() === tag.toLowerCase() ? "" : tag;
        renderTags();
        if (state.activeTag || state.searchQuery) {
          runSearch();
        } else {
          hideSearchView();
        }
      });
      strip.appendChild(btn);
    });
  }

  function renderCabinets() {
    const tabs = $("cabinetTabs");
    const gridWrap = $("cabinetGridWrap");
    const header = $("cabinetHeader");
    const empty = $("emptyState");
    const toolbar = $("cabinetToolbar");

    tabs.innerHTML = "";
    if (state.cabinets.length === 0) {
      empty.hidden = false;
      gridWrap.hidden = true;
      header.hidden = true;
      toolbar.hidden = true;
      $("layoutHint").hidden = true;
      return;
    }

    empty.hidden = true;
    gridWrap.hidden = false;
    header.hidden = false;
    toolbar.hidden = false;
    $("layoutHint").hidden = !state.editLayout;
    $("btnEditLayout").textContent = state.editLayout ? "Done Editing" : "Edit Layout";

    state.cabinets.forEach((cab) => {
      const btn = document.createElement("button");
      btn.className = `cab-tab${cab.id === state.activeCabinetId ? " active" : ""}`;
      btn.innerHTML = `<span class="letter-badge">${escapeHtml(cab.letter)}</span><span>${escapeHtml(cab.name || `Cabinet ${cab.letter}`)}</span>`;
      btn.addEventListener("click", () => {
        state.activeCabinetId = cab.id;
        state.highlightDrawerId = null;
        renderCabinets();
      });
      tabs.appendChild(btn);
    });

    const cab = getActiveCabinet();
    if (!cab) return;

    header.innerHTML = `
      <h2>Cabinet ${escapeHtml(cab.letter)}${cab.name ? ` — ${escapeHtml(cab.name)}` : ""}</h2>
      <span>${cab.cols} cols × ${cab.rows} rows · ${cab.drawer_count} drawers · ${cab.item_count} items</span>
    `;

    $("btnViewGrid").classList.toggle("active", state.viewMode === "grid");
    $("btnViewList").classList.toggle("active", state.viewMode === "list");

    gridWrap.innerHTML = "";

    // In Layout Editor mode, always show the visual Grid so spans are clear
    if (state.viewMode === "list" && !state.editLayout) {
      const list = document.createElement("div");
      list.className = "cabinet-list";

      const byRow = new Map();
      cab.drawers.forEach((d) => {
        if (!byRow.has(d.row_num)) byRow.set(d.row_num, []);
        byRow.get(d.row_num).push(d);
      });

      Array.from(byRow.keys())
        .sort((a, b) => a - b)
        .forEach((rowNum) => {
          const group = document.createElement("div");
          group.className = "list-row-group";
          const rowDrawers = byRow.get(rowNum).sort((a, b) => a.col_num - b.col_num);
          const lbl = document.createElement("div");
          lbl.className = "list-row-label";
          lbl.textContent = `Row ${rowNum} (${rowDrawers.length} ${rowDrawers.length === 1 ? "drawer" : "drawers"})`;
          group.appendChild(lbl);

          rowDrawers.forEach((d) => {
            const card = document.createElement("button");
            card.type = "button";
            const isHighlight = state.highlightDrawerId === d.id;
            card.className = `list-drawer-card${d.items.length === 0 ? " empty" : ""}${isHighlight ? " highlight" : ""}`;
            const sizeBadge =
              d.col_span > 1 || d.row_span > 1 ? ` <span class="mini-tag">${d.col_span}×${d.row_span}</span>` : "";
            const itemsHtml =
              d.items.length === 0
                ? `<div class="preview-more">Empty</div>`
                : `<div class="list-drawer-items">${d.items
                    .map((it) => {
                      const posBadge =
                        it.position && it.position !== "Full"
                          ? `<span class="pos-mini">${escapeHtml(it.position)}</span>`
                          : "";
                      return `<div class="preview-item">${posBadge}${escapeHtml(it.name)}</div>`;
                    })
                    .join("")}</div>`;

            card.innerHTML = `
              <div class="list-drawer-head">
                <div><span class="drawer-code">${escapeHtml(d.code)}</span>${sizeBadge}</div>
                ${d.items.length > 0 ? `<span class="drawer-count">${d.items.length}</span>` : ""}
              </div>
              ${itemsHtml}
            `;
            card.addEventListener("click", () => openDrawerPanel(cab, d));
            group.appendChild(card);
          });
          list.appendChild(group);
        });

      gridWrap.appendChild(list);
      return;
    }

    const grid = document.createElement("div");
    grid.className = `cabinet-grid${state.editLayout ? " editing" : ""}`;
    grid.style.gridTemplateColumns = `repeat(${cab.cols}, minmax(0, 1fr))`;

    cab.drawers.forEach((d) => {
      const cell = document.createElement("button");
      cell.type = "button";
      const isLarge = d.col_span >= 3 || d.row_span >= 2;
      const isHighlight = state.highlightDrawerId === d.id;
      cell.className = `drawer-cell${d.items.length === 0 ? " empty" : ""}${isLarge ? " large" : ""}${isHighlight ? " highlight" : ""}`;
      cell.style.gridColumn = `${d.col_num} / span ${d.col_span}`;
      cell.style.gridRow = `${d.row_num} / span ${d.row_span}`;

      const shownItems = d.items;
      const remaining = 0;

      let previewStyle = "";
      let previewClass = "drawer-preview";
      if (shownItems.length > 2) {
        const maxCols = d.col_span >= 4 ? 4 : d.col_span >= 2 ? Math.min(d.col_span, 3) : 2;
        const rowsNeeded = Math.max(2, Math.ceil(shownItems.length / maxCols));
        previewClass = d.col_span >= 2 ? "drawer-preview multi-col" : "drawer-preview multi-col compact";
        previewStyle = ` style="grid-template-rows: repeat(${rowsNeeded}, minmax(0, auto));"`;
      }

      let previewHtml = "";
      if (d.items.length === 0) {
        previewHtml = `<div class="preview-more">Empty</div>`;
      } else {
        previewHtml = shownItems
          .map((it) => {
            const posBadge =
              it.position && it.position !== "Full"
                ? `<span class="pos-mini">${escapeHtml(it.position)}</span>`
                : "";
            return `<div class="preview-item">${posBadge}${escapeHtml(it.name)}</div>`;
          })
          .join("");
        if (remaining > 0) {
          previewHtml += `<div class="preview-more">+${remaining} more</div>`;
        }
      }

      const spanChip =
        state.editLayout && (d.col_span > 1 || d.row_span > 1)
          ? `<span class="span-chip">${d.col_span}×${d.row_span}</span>`
          : "";

      cell.innerHTML = `
        <div class="drawer-top">
          <span class="drawer-code">${escapeHtml(d.code)}</span>
          ${d.items.length > 0 ? `<span class="drawer-count">${d.items.length}</span>` : ""}
        </div>
        <div class="${previewClass}"${previewStyle}>${previewHtml}</div>
        <div class="drawer-handle" aria-hidden="true"></div>
        ${spanChip}
      `;

      cell.addEventListener("click", () => openDrawerPanel(cab, d));
      grid.appendChild(cell);
    });

    gridWrap.appendChild(grid);
  }

  // Fuzzy Search
  let searchTimer = null;
  $("searchInput").addEventListener("input", (e) => {
    state.searchQuery = e.target.value.trim();
    $("btnClearSearch").hidden = !state.searchQuery;
    clearTimeout(searchTimer);
    if (!state.searchQuery && !state.activeTag) {
      hideSearchView();
      return;
    }
    searchTimer = setTimeout(runSearch, 110);
  });

  $("btnClearSearch").addEventListener("click", () => {
    $("searchInput").value = "";
    state.searchQuery = "";
    $("btnClearSearch").hidden = true;
    if (!state.activeTag) hideSearchView();
    else runSearch();
  });

  $("btnCloseSearch").addEventListener("click", () => {
    $("searchInput").value = "";
    state.searchQuery = "";
    state.activeTag = "";
    $("btnClearSearch").hidden = true;
    renderTags();
    hideSearchView();
  });

  function hideSearchView() {
    $("searchSection").hidden = true;
    $("cabinetsSection").hidden = false;
  }

  async function runSearch() {
    const params = new URLSearchParams();
    if (state.searchQuery) params.set("q", state.searchQuery);
    if (state.activeTag) params.set("tag", state.activeTag);

    const data = await api(`/api/search?${params.toString()}`);
    $("searchSection").hidden = false;
    $("cabinetsSection").hidden = true;

    const results = data.results || [];
    const label = state.searchQuery
      ? `Results for "${state.searchQuery}"${state.activeTag ? ` · #${state.activeTag}` : ""} (${results.length})`
      : `Tagged "${state.activeTag}" (${results.length})`;
    $("searchTitle").textContent = label;

    const wrap = $("searchResults");
    if (results.length === 0) {
      wrap.innerHTML = `<div class="empty-state"><p>No matching hardware items found. Try fewer letters or a different tag.</p></div>`;
      return;
    }

    wrap.innerHTML = "";
    results.forEach((r) => {
      const card = document.createElement("div");
      card.className = "result-card";
      const tagsHtml = (r.item.tags_list || [])
        .map((t) => `<span class="mini-tag">${escapeHtml(t)}</span>`)
        .join("");

      card.innerHTML = `
        <div class="result-top">
          <span class="drawer-code-pill">${escapeHtml(r.drawer.code)}</span>
          <span class="result-pos">${escapeHtml(r.item.position)}</span>
        </div>
        <div class="result-name">${escapeHtml(r.item.name)}</div>
        ${tagsHtml ? `<div class="result-tags">${tagsHtml}</div>` : ""}
        <div class="result-cab">Cabinet ${escapeHtml(r.cabinet.letter)}${r.cabinet.name ? ` · ${escapeHtml(r.cabinet.name)}` : ""} · Row ${r.drawer.row_num}</div>
      `;
      card.addEventListener("click", () => {
        state.activeCabinetId = r.cabinet.id;
        state.highlightDrawerId = r.drawer.id;
        hideSearchView();
        renderCabinets();
        const found = findDrawer(r.drawer.id);
        if (found) openDrawerPanel(found.cabinet, found.drawer);
      });
      wrap.appendChild(card);
    });
  }

  // Drawer Slide-Over Panel
  function openDrawerPanel(cab, drawer) {
    state.activeDrawerId = drawer.id;
    resetItemForm();
    renderDrawerPanel(cab, drawer);
    $("drawerBackdrop").hidden = false;
    $("drawerPanel").hidden = false;
  }

  function closeDrawerPanel() {
    state.activeDrawerId = null;
    $("drawerBackdrop").hidden = true;
    $("drawerPanel").hidden = true;
  }

  function renderDrawerPanel(cab, drawer) {
    $("panelDrawerCode").textContent = drawer.code;
    const spanText = drawer.col_span > 1 || drawer.row_span > 1 ? ` · ${drawer.col_span}×${drawer.row_span} span` : "";
    $("panelDrawerMeta").textContent = `Cabinet ${cab.letter}${cab.name ? ` (${cab.name})` : ""} · Row ${drawer.row_num}${spanText}`;

    // Layout editor controls
    $("panelLayoutTools").hidden = !state.editLayout;
    $("customLabelInput").value = drawer.custom_label || "";
    $("btnSplitDrawer").disabled = drawer.col_span === 1 && drawer.row_span === 1;

    // Populate move drawer dropdown
    const sel = $("itemDrawerSelect");
    sel.innerHTML = "";
    state.cabinets.forEach((c) => {
      c.drawers.forEach((dr) => {
        const opt = document.createElement("option");
        opt.value = dr.id;
        opt.textContent = `${dr.code}${c.name ? ` (${c.name})` : ""}`;
        if (dr.id === drawer.id) opt.selected = true;
        sel.appendChild(opt);
      });
    });

    // Items list
    const list = $("panelItemsList");
    if (drawer.items.length === 0) {
      list.innerHTML = `<p class="help-text">No items in this drawer yet. Add one below.</p>`;
      return;
    }

    list.innerHTML = "";
    drawer.items.forEach((it) => {
      const row = document.createElement("div");
      row.className = "item-row";
      const tagsHtml = (it.tags_list || [])
        .map((t) => `<span class="mini-tag">${escapeHtml(t)}</span>`)
        .join("");

      row.innerHTML = `
        <div class="item-row-main">
          <div class="item-row-name">${escapeHtml(it.name)}</div>
          <div class="item-row-meta">
            <span class="pos-mini">${escapeHtml(it.position)}</span>
            ${tagsHtml}
          </div>
        </div>
        <div class="item-row-actions">
          <button type="button" class="btn btn-ghost btn-sm" data-act="edit">Edit</button>
          <button type="button" class="btn btn-danger btn-sm" data-act="del">✕</button>
        </div>
      `;

      row.querySelector('[data-act="edit"]').addEventListener("click", () => startEditItem(it));
      row.querySelector('[data-act="del"]').addEventListener("click", async () => {
        if (!confirm(`Delete "${it.name}" from ${drawer.code}?`)) return;
        try {
          await api(`/api/items/${it.id}`, { method: "DELETE" });
          toast("Item deleted");
          await loadCatalog(true);
        } catch (err) {
          toast(err.message, "error");
        }
      });

      list.appendChild(row);
    });
  }

  function startEditItem(it) {
    $("editItemId").value = it.id;
    $("itemNameInput").value = it.name;
    $("itemPosSelect").value = it.position || "Full";
    $("itemTagsInput").value = it.tags || "";
    $("itemDrawerSelect").value = it.drawer_id;
    $("moveDrawerWrap").hidden = false;
    $("itemFormTitle").textContent = "Edit Item";
    $("btnSaveItem").textContent = "Save Changes";
    $("btnCancelEdit").hidden = false;
    $("itemNameInput").focus();
  }

  function resetItemForm() {
    $("editItemId").value = "";
    $("itemForm").reset();
    $("itemPosSelect").value = "Full";
    $("moveDrawerWrap").hidden = true;
    $("itemFormTitle").textContent = "Add Item";
    $("btnSaveItem").textContent = "Add Item";
    $("btnCancelEdit").hidden = true;
  }

  $("btnCancelEdit").addEventListener("click", resetItemForm);
  $("btnClosePanel").addEventListener("click", closeDrawerPanel);
  $("drawerBackdrop").addEventListener("click", closeDrawerPanel);

  $("itemForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("editItemId").value;
    const payload = {
      name: $("itemNameInput").value.trim(),
      position: $("itemPosSelect").value,
      tags: $("itemTagsInput").value.trim(),
      drawer_id: editId ? Number($("itemDrawerSelect").value) : state.activeDrawerId,
    };
    try {
      if (editId) {
        await api(`/api/items/${editId}`, { method: "PUT", body: JSON.stringify(payload) });
        toast("Item updated", "success");
      } else {
        await api("/api/items", { method: "POST", body: JSON.stringify(payload) });
        toast("Item added", "success");
      }
      resetItemForm();
      await loadCatalog(true);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // View Mode Toggle (Grid / List)
  $("btnViewGrid").addEventListener("click", () => {
    state.viewMode = "grid";
    localStorage.setItem("hw_view", "grid");
    renderCabinets();
  });
  $("btnViewList").addEventListener("click", () => {
    state.viewMode = "list";
    localStorage.setItem("hw_view", "list");
    renderCabinets();
  });

  // Layout Editing Actions
  $("btnEditLayout").addEventListener("click", () => {
    state.editLayout = !state.editLayout;
    renderCabinets();
  });
  $("btnDoneLayout").addEventListener("click", () => {
    state.editLayout = false;
    renderCabinets();
  });

  async function drawerLayoutAction(endpoint, successMsg) {
    if (!state.activeDrawerId) return;
    try {
      await api(`/api/drawers/${state.activeDrawerId}/${endpoint}`, { method: "POST" });
      toast(successMsg, "success");
      await loadCatalog(true);
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("btnMergeRight").addEventListener("click", () => drawerLayoutAction("merge-right", "Merged right"));
  $("btnMergeDown").addEventListener("click", () => drawerLayoutAction("merge-down", "Merged down"));
  $("btnSplitDrawer").addEventListener("click", () => drawerLayoutAction("split", "Split drawer"));

  $("labelForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDrawerId) return;
    try {
      await api(`/api/drawers/${state.activeDrawerId}`, {
        method: "PUT",
        body: JSON.stringify({ custom_label: $("customLabelInput").value.trim() }),
      });
      toast("Label saved", "success");
      await loadCatalog(true);
    } catch (err) {
      toast(err.message, "error");
    }
  });

  async function addRow(style) {
    const cab = getActiveCabinet();
    if (!cab) return;
    try {
      await api(`/api/cabinets/${cab.id}/add-row`, {
        method: "POST",
        body: JSON.stringify({ style }),
      });
      toast("Row added", "success");
      await loadCatalog();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  $("btnAddRowSmall").addEventListener("click", () => addRow("small"));
  $("btnAddRowMed3").addEventListener("click", () => addRow("medium3"));
  $("btnAddRowLarge").addEventListener("click", () => addRow("large1"));
  $("btnRemoveRow").addEventListener("click", async () => {
    const cab = getActiveCabinet();
    if (!cab) return;
    try {
      await api(`/api/cabinets/${cab.id}/remove-row`, { method: "POST" });
      toast("Bottom row removed");
      await loadCatalog();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Cabinet Modal (Create / Edit / Delete)
  function openCabinetModal(editingCab = null) {
    $("modalBackdrop").hidden = false;
    $("cabinetModal").hidden = false;
    if (editingCab) {
      $("cabModalTitle").textContent = `Cabinet ${editingCab.letter} Settings`;
      $("editCabId").value = editingCab.id;
      $("cabLetterInput").value = editingCab.letter;
      $("cabNameInput").value = editingCab.name || "";
      $("cabGridFields").hidden = true;
      $("btnDeleteCabinet").hidden = false;
      $("btnSubmitCab").textContent = "Save Changes";
    } else {
      $("cabModalTitle").textContent = "Add Cabinet";
      $("editCabId").value = "";
      $("cabinetForm").reset();
      // Suggest next letter
      const used = new Set(state.cabinets.map((c) => c.letter));
      const nextLetter = "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").find((ch) => !used.has(ch)) || "";
      $("cabLetterInput").value = nextLetter;
      $("cabColsInput").value = 6;
      $("cabRowsInput").value = 5;
      $("cabGridFields").hidden = false;
      $("btnDeleteCabinet").hidden = true;
      $("btnSubmitCab").textContent = "Create Cabinet";
    }
    $("cabLetterInput").focus();
  }

  function closeCabinetModal() {
    $("modalBackdrop").hidden = true;
    $("cabinetModal").hidden = true;
  }

  $("btnNewCabinet").addEventListener("click", () => openCabinetModal(null));
  $("btnEmptyNewCab").addEventListener("click", () => openCabinetModal(null));
  $("btnCabSettings").addEventListener("click", () => openCabinetModal(getActiveCabinet()));
  $("btnCloseCabModal").addEventListener("click", closeCabinetModal);
  $("btnCancelCabModal").addEventListener("click", closeCabinetModal);
  $("modalBackdrop").addEventListener("click", closeCabinetModal);

  $("cabinetForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("editCabId").value;
    const letter = $("cabLetterInput").value.trim().toUpperCase();
    const name = $("cabNameInput").value.trim();

    try {
      if (editId) {
        await api(`/api/cabinets/${editId}`, {
          method: "PUT",
          body: JSON.stringify({ letter, name }),
        });
        toast("Cabinet updated", "success");
      } else {
        const res = await api("/api/cabinets", {
          method: "POST",
          body: JSON.stringify({
            letter,
            name,
            cols: Number($("cabColsInput").value),
            rows: Number($("cabRowsInput").value),
            preset: $("cabPresetSelect").value,
          }),
        });
        state.activeCabinetId = res.id;
        toast(`Cabinet ${letter} created`, "success");
      }
      closeCabinetModal();
      await loadCatalog();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("btnDeleteCabinet").addEventListener("click", async () => {
    const cab = getActiveCabinet();
    if (!cab) return;
    if (!confirm(`Delete Cabinet ${cab.letter} and ALL ${cab.item_count} items inside it? This cannot be undone.`)) return;
    try {
      await api(`/api/cabinets/${cab.id}`, { method: "DELETE" });
      state.activeCabinetId = null;
      state.editLayout = false;
      closeCabinetModal();
      toast(`Cabinet ${cab.letter} deleted`);
      await loadCatalog();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  // Sync Live Backup to GitHub
  const btnSyncGitHub = $("btnSyncGitHub");
  if (btnSyncGitHub) {
    btnSyncGitHub.addEventListener("click", async () => {
      const orig = btnSyncGitHub.textContent;
      btnSyncGitHub.disabled = true;
      btnSyncGitHub.textContent = "Syncing...";
      try {
        const res = await fetch("/api/github-sync", { method: "POST" });
        const payload = await res.json();
        if (res.ok && payload.ok) {
          toast(`Synced backup to ${payload.repo}`, "success");
        } else {
          toast(payload.error || "GitHub sync failed", "error");
        }
      } catch (err) {
        toast(`GitHub sync failed: ${err.message}`, "error");
      } finally {
        btnSyncGitHub.disabled = false;
        btnSyncGitHub.textContent = orig;
      }
    });
  }

  // Backup Dropdown & JSON Restore
  $("btnBackupMenu").addEventListener("click", (e) => {
    e.stopPropagation();
    const open = $("backupMenu").hidden;
    $("backupMenu").hidden = !open;
    $("btnBackupMenu").setAttribute("aria-expanded", String(open));
  });
  document.addEventListener("click", () => {
    $("backupMenu").hidden = true;
    $("btnBackupMenu").setAttribute("aria-expanded", "false");
  });

  $("btnImportJson").addEventListener("click", () => {
    $("importFileInput").value = "";
    $("importFileInput").click();
  });

  $("importFileInput").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (!confirm("Restoring a JSON backup will replace all current cabinets and items. Continue?")) return;
    try {
      const text = await file.text();
      const json = JSON.parse(text);
      await api("/api/import/json", { method: "POST", body: JSON.stringify(json) });
      state.activeCabinetId = null;
      toast("Backup restored!", "success");
      await loadCatalog();
    } catch (err) {
      toast(`Restore failed: ${err.message}`, "error");
    }
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") {
      e.preventDefault();
      $("searchInput").focus();
    } else if (e.key === "Escape") {
      if (!$("cabinetModal").hidden) closeCabinetModal();
      else if (!$("drawerPanel").hidden) closeDrawerPanel();
    }
  });

  // Initial load
  loadCatalog().catch((err) => toast(err.message, "error"));
})();
