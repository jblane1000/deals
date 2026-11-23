"use strict";

(function () {
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function formatMoney(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "n/a";
    return "$" + Number(value).toFixed(2);
  }

  function formatDate(isoStr) {
    if (!isoStr) return "";
    return String(isoStr).slice(0, 10);
  }

  // Register minimal service worker if available
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/static/sw.js").catch(function () {});
  }

  // Postal override toggle & submit
  const postalPill = document.getElementById("postal-pill");
  const postalForm = document.getElementById("postal-form");
  const postalInput = document.getElementById("postal-input");
  const postalDisplay = document.getElementById("postal-display");
  const postalFeedback = document.getElementById("postal-feedback");

  if (postalPill && postalForm) {
    postalPill.addEventListener("click", function () {
      const hidden = postalForm.classList.toggle("hidden");
      postalPill.setAttribute("aria-expanded", String(!hidden));
      if (!hidden && postalInput) postalInput.focus();
    });

    postalForm.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      if (!postalInput) return;
      postalFeedback.textContent = "Saving...";
      try {
        const res = await fetch("/api/user/postal", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ postal_code: postalInput.value }),
        });
        const data = await res.json();
        if (!res.ok) {
          postalFeedback.textContent = data.detail || "Invalid postal code";
          return;
        }
        postalDisplay.textContent = data.postal_code;
        postalInput.value = data.postal_code;
        postalFeedback.textContent = "Saved.";
        postalForm.classList.add("hidden");
        postalPill.setAttribute("aria-expanded", "false");
      } catch (_err) {
        postalFeedback.textContent = "Network error.";
      }
    });
  }

  // Search page
  const searchForm = document.getElementById("search-form");
  const searchInput = document.getElementById("search-input");
  const sortSelect = document.getElementById("sort-select");
  const dealsResults = document.getElementById("deals-results");
  const dealsStatus = document.getElementById("deals-status");
  const degradedBanner = document.getElementById("degraded-banner");
  const listsDataEl = document.getElementById("user-lists-data");

  let userLists = [];
  if (listsDataEl) {
    try {
      userLists = JSON.parse(listsDataEl.textContent || "[]");
    } catch (_err) {
      userLists = [];
    }
  }

  async function toggleHistory(itemName, container, btn) {
    if (!container.classList.contains("hidden")) {
      container.classList.add("hidden");
      btn.textContent = "History";
      return;
    }
    btn.textContent = "Loading...";
    container.textContent = "";
    try {
      const res = await fetch("/api/history?item=" + encodeURIComponent(itemName));
      const rows = await res.json();
      if (!rows.length) {
        container.appendChild(el("p", "muted", "No price history recorded yet."));
      } else {
        const ul = el("ul", "");
        rows.slice(0, 12).forEach(function (r) {
          const line =
            formatMoney(r.price) +
            " at " +
            (r.merchant || "Unknown") +
            " (" +
            formatDate(r.observed_at) +
            (r.valid_to ? ", ends " + formatDate(r.valid_to) : "") +
            ")";
          ul.appendChild(el("li", "", line));
        });
        container.appendChild(ul);
      }
      container.classList.remove("hidden");
      btn.textContent = "Hide history";
    } catch (_err) {
      container.appendChild(el("p", "muted", "Failed to load history."));
      container.classList.remove("hidden");
      btn.textContent = "History";
    }
  }

  function renderDealCard(item) {
    const card = el("article", "card");
    const head = el("div", "card-head");
    head.appendChild(el("strong", "", item.name));
    if (item.merchant) {
      head.appendChild(el("span", "badge badge-neutral", item.merchant));
    }
    card.appendChild(head);

    const priceRow = el("div", "price-row");
    priceRow.appendChild(el("span", "price-now", formatMoney(item.price)));
    if (item.was !== null && item.was !== undefined) {
      priceRow.appendChild(el("span", "price-was", formatMoney(item.was)));
    }
    if (item.discount_pct !== null && item.discount_pct !== undefined) {
      priceRow.appendChild(el("span", "badge badge-ok", "-" + item.discount_pct + "%"));
    }
    if (item.unit_price !== null && item.unit_price !== undefined) {
      const unitLabel = item.unit ? "/" + item.unit : "/unit";
      priceRow.appendChild(el("span", "badge badge-neutral", formatMoney(item.unit_price) + unitLabel));
    }
    card.appendChild(priceRow);

    const metaBits = [];
    if (item.type) metaBits.push(item.type);
    if (item.category) metaBits.push(item.category);
    if (item.sale_story) metaBits.push(item.sale_story);
    if (item.valid_to) metaBits.push("until " + formatDate(item.valid_to));
    if (metaBits.length) {
      card.appendChild(el("div", "meta-row", metaBits.join(" • ")));
    }

    const actions = el("div", "card-actions");
    if (userLists.length) {
      const listSelect = el("select", "");
      userLists.forEach(function (lst) {
        const opt = el("option", "", lst.name + " (" + lst.kind + ")");
        opt.value = String(lst.id);
        listSelect.appendChild(opt);
      });
      const addBtn = el("button", "btn-primary", "+ Add");
      addBtn.type = "button";
      addBtn.addEventListener("click", async function () {
        addBtn.disabled = true;
        addBtn.textContent = "Adding...";
        try {
          const res = await fetch("/api/list/items", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              list_id: Number(listSelect.value),
              name: item.name,
              qty: "",
              note: item.merchant ? item.merchant + " " + formatMoney(item.price) : "",
            }),
          });
          addBtn.textContent = res.ok ? "Added" : "Error";
        } catch (_err) {
          addBtn.textContent = "Error";
        }
        setTimeout(function () {
          addBtn.disabled = false;
          addBtn.textContent = "+ Add";
        }, 1200);
      });
      actions.appendChild(listSelect);
      actions.appendChild(addBtn);
    }

    const historyBox = el("div", "history-box hidden");
    const histBtn = el("button", "btn-secondary", "History");
    histBtn.type = "button";
    histBtn.addEventListener("click", function () {
      toggleHistory(item.name, historyBox, histBtn);
    });
    actions.appendChild(histBtn);
    card.appendChild(actions);
    card.appendChild(historyBox);
    return card;
  }

  async function runSearch() {
    if (!searchInput || !dealsResults) return;
    const q = searchInput.value.trim();
    const sort = sortSelect ? sortSelect.value : "unit-price-asc";
    if (!q) return;

    dealsStatus.textContent = "Searching...";
    dealsResults.textContent = "";
    if (degradedBanner) degradedBanner.classList.add("hidden");

    try {
      const res = await fetch(
        "/api/deals?q=" + encodeURIComponent(q) + "&sort=" + encodeURIComponent(sort)
      );
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json();
      if (!res.ok) {
        dealsStatus.textContent = data.detail || "Search failed.";
        return;
      }
      const headerDegraded = res.headers.get("X-Deals-Degraded") === "true";
      const anyRowDegraded = Array.isArray(data) && data.some(function (row) {
        return Boolean(row.degraded);
      });
      if (degradedBanner && (headerDegraded || anyRowDegraded)) {
        degradedBanner.classList.remove("hidden");
      }
      dealsStatus.textContent = data.length + " result(s)";
      if (!data.length) {
        dealsResults.appendChild(el("p", "muted", "No matching deals found."));
        return;
      }
      data.forEach(function (item) {
        dealsResults.appendChild(renderDealCard(item));
      });
    } catch (_err) {
      dealsStatus.textContent = "Search request failed.";
    }
  }

  if (searchForm) {
    searchForm.addEventListener("submit", function (ev) {
      ev.preventDefault();
      runSearch();
    });
    if (searchInput && searchInput.value.trim()) {
      runSearch();
    }
  }

  // Shopping list page
  const listsContainer = document.getElementById("lists-container");
  if (listsContainer) {
    listsContainer.addEventListener("submit", async function (ev) {
      const form = ev.target.closest(".add-item-form");
      if (!form) return;
      ev.preventDefault();
      const listId = Number(form.dataset.listId);
      const nameInput = form.querySelector("input[name='name']");
      const qtyInput = form.querySelector("input[name='qty']");
      const noteInput = form.querySelector("input[name='note']");
      if (!nameInput || !nameInput.value.trim()) return;

      const res = await fetch("/api/list/items", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          list_id: listId,
          name: nameInput.value.trim(),
          qty: qtyInput ? qtyInput.value.trim() : "",
          note: noteInput ? noteInput.value.trim() : "",
        }),
      });
      if (res.ok) {
        window.location.reload();
      }
    });

    listsContainer.addEventListener("change", async function (ev) {
      const checkbox = ev.target.closest(".item-check");
      if (!checkbox) return;
      const row = checkbox.closest(".list-item-row");
      if (!row) return;
      const itemId = Number(row.dataset.itemId);
      const res = await fetch("/api/list/items/" + itemId, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ checked: checkbox.checked }),
      });
      if (res.ok) {
        row.classList.toggle("is-checked", checkbox.checked);
      } else {
        checkbox.checked = !checkbox.checked;
      }
    });

    listsContainer.addEventListener("click", async function (ev) {
      const delBtn = ev.target.closest(".item-delete");
      if (!delBtn) return;
      const row = delBtn.closest(".list-item-row");
      if (!row) return;
      const itemId = Number(row.dataset.itemId);
      const res = await fetch("/api/list/items/" + itemId, { method: "DELETE" });
      if (res.ok) {
        row.remove();
      }
    });
  }

  // Watchlist page
  const watchlistForm = document.getElementById("watchlist-form");
  const watchlistItems = document.getElementById("watchlist-items");
  const watchlistDegraded = document.getElementById("watchlist-degraded");

  async function refreshWatchlistMatches() {
    if (!watchlistItems) return;
    try {
      const res = await fetch("/api/watchlist/matches");
      if (!res.ok) return;
      const rows = await res.json();
      watchlistItems.textContent = "";
      let anyDegraded = false;
      if (!rows.length) {
        watchlistItems.appendChild(el("p", "muted", "No staples on your watchlist yet."));
        if (watchlistDegraded) watchlistDegraded.classList.add("hidden");
        return;
      }
      rows.forEach(function (row) {
        if (row.degraded) anyDegraded = true;
        const card = el("article", "card");
        const head = el("div", "card-head");
        head.appendChild(el("strong", "", row.name));
        if (row.meets_target) {
          head.appendChild(el("span", "badge badge-ok", "Meets target"));
        } else if (row.degraded) {
          head.appendChild(el("span", "badge badge-warn", "Degraded"));
        } else if (row.best) {
          head.appendChild(el("span", "badge badge-err", "Above target"));
        } else {
          head.appendChild(el("span", "badge badge-neutral", "No match"));
        }
        card.appendChild(head);

        const targetLine = "Target: " + formatMoney(row.target_price);
        let dealLine = "No current matching deal.";
        if (row.best) {
          dealLine =
            "Best: " +
            formatMoney(row.best.price) +
            " at " +
            (row.best.merchant || "Unknown") +
            (row.best.valid_to ? " (until " + formatDate(row.best.valid_to) + ")" : "");
        }
        card.appendChild(el("div", "meta-row", targetLine + " • " + dealLine));

        const actions = el("div", "card-actions");
        const delBtn = el("button", "btn-danger", "Remove");
        delBtn.type = "button";
        delBtn.addEventListener("click", async function () {
          const delRes = await fetch("/api/watchlist/" + row.id, { method: "DELETE" });
          if (delRes.ok) refreshWatchlistMatches();
        });
        actions.appendChild(delBtn);
        card.appendChild(actions);
        watchlistItems.appendChild(card);
      });
      if (watchlistDegraded) {
        watchlistDegraded.classList.toggle("hidden", !anyDegraded);
      }
    } catch (_err) {
      // keep initial SSR content
    }
  }

  if (watchlistForm && watchlistItems) {
    refreshWatchlistMatches();
    watchlistForm.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const nameEl = document.getElementById("staple-name");
      const targetEl = document.getElementById("staple-target");
      if (!nameEl || !targetEl) return;
      const res = await fetch("/api/watchlist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: nameEl.value.trim(),
          target_price: Number(targetEl.value),
        }),
      });
      if (res.ok) {
        nameEl.value = "";
        targetEl.value = "";
        refreshWatchlistMatches();
      }
    });
  }
})();
