/* Citation details use only the JSON embedded by Jekyll. No visitor API calls. */
document.addEventListener("DOMContentLoaded", () => {
  const page = document.querySelector(".publications-page");
  const detail = document.getElementById("publication-citation-detail");
  const dataElement = document.getElementById("publication-citation-data");
  if (!page || !detail || !dataElement) return;

  let papers;
  try {
    papers = JSON.parse(dataElement.textContent) || {};
  } catch {
    return;
  }

  const sidebar = page.querySelector(".publication-insights");
  const snapshot = document.getElementById("publication-snapshot");
  const chart = document.getElementById("publication-detail-chart");
  const empty = document.getElementById("publication-detail-empty");
  const closeButton = detail.querySelector(".publication-citation-close");
  const backdrop = document.querySelector(".publication-citation-backdrop");
  const triggers = Array.from(page.querySelectorAll(".publication-citation-trigger"));
  const smallScreen = window.matchMedia("(max-width: 960px)");
  const hoverPointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  const createYearNavigation = (yearChart) => {
    const controls = document.createElement("div");
    controls.className = "publication-year-navigation";
    controls.hidden = true;
    const earlier = document.createElement("button");
    const later = document.createElement("button");
    const range = document.createElement("span");
    range.className = "publication-year-range";
    range.setAttribute("aria-live", "polite");
    range.setAttribute("aria-atomic", "true");
    [earlier, later].forEach((button, index) => {
      button.type = "button";
      button.textContent = index === 0 ? "Earlier" : "Later";
      button.setAttribute("aria-label", `Show ${index === 0 ? "earlier" : "later"} citation years`);
      button.setAttribute("aria-controls", yearChart.id);
    });
    controls.append(earlier, range, later);
    yearChart.after(controls);

    const yearStep = () => {
      const items = yearChart.children;
      return items.length > 1 ? items[1].getBoundingClientRect().left - items[0].getBoundingClientRect().left : 0;
    };
    const update = () => {
      if (controls.hidden || yearChart.clientWidth === 0) return;
      const items = Array.from(yearChart.children);
      const first = Math.max(0, Math.min(items.length - 5, Math.round(yearChart.scrollLeft / yearStep())));
      const firstYear = items[first].querySelector(".publication-year-label").textContent;
      const lastYear = items[first + 4].querySelector(".publication-year-label").textContent;
      const label = `${firstYear}–${lastYear}`;
      if (range.textContent !== label) range.textContent = label;
      earlier.disabled = yearChart.scrollLeft <= 1;
      later.disabled = yearChart.scrollWidth - yearChart.clientWidth - yearChart.scrollLeft <= 1;
    };
    [earlier, later].forEach((button, index) => {
      button.addEventListener("click", () => {
        yearChart.scrollBy({ left: (index === 0 ? -1 : 1) * yearStep(), behavior: reducedMotion.matches ? "instant" : "smooth" });
      });
    });
    yearChart.addEventListener("scroll", update, { passive: true });
    new ResizeObserver(update).observe(yearChart);

    const refresh = () => {
      const count = yearChart.children.length;
      yearChart.style.setProperty("--publication-visible-years", Math.max(1, Math.min(5, count)));
      controls.hidden = count <= 5 || yearChart.hidden;
      // Details are rendered while hidden; measure after their panel is shown.
      window.requestAnimationFrame(() => {
        yearChart.scrollLeft = yearChart.scrollWidth;
        update();
      });
    };
    refresh();
    return { refresh };
  };

  createYearNavigation(document.getElementById("publication-citation-chart"));
  const detailYearNavigation = createYearNavigation(chart);
  let activeButton = null;
  let pinned = false;
  let openTimer;
  let closeTimer;
  let inertElements = [];

  const clearTimers = () => {
    window.clearTimeout(openTimer);
    window.clearTimeout(closeTimer);
  };

  const syncModal = () => {
    const modal = Boolean(activeButton && smallScreen.matches);
    backdrop.hidden = !modal;
    document.body.classList.toggle("publication-citation-modal-open", modal);
    detail.setAttribute("role", modal ? "dialog" : "region");
    if (modal) {
      detail.setAttribute("aria-modal", "true");
      if (inertElements.length === 0) {
        inertElements = Array.from(document.querySelectorAll(".publication-list-panel, .publication-page-hero, body > header, body > footer")).filter(
          (element) => !element.inert
        );
        inertElements.forEach((element) => {
          element.inert = true;
        });
      }
    } else {
      detail.removeAttribute("aria-modal");
      inertElements.forEach((element) => {
        element.inert = false;
      });
      inertElements = [];
    }
  };

  const close = (restoreFocus = false) => {
    clearTimers();
    const previousButton = activeButton;
    if (previousButton) {
      previousButton.setAttribute("aria-expanded", "false");
      previousButton.closest("li").classList.remove("is-citation-active");
    }
    activeButton = null;
    pinned = false;
    page.classList.remove("is-citation-open", "is-citation-pinned");
    detail.hidden = true;
    snapshot.hidden = false;
    sidebar.setAttribute("aria-labelledby", "publication-insights-title");
    syncModal();
    if (restoreFocus) previousButton?.focus({ preventScroll: true });
  };

  const scheduleClose = () => {
    window.clearTimeout(openTimer);
    window.clearTimeout(closeTimer);
    if (!pinned) closeTimer = window.setTimeout(() => close(detail.contains(document.activeElement)), 650);
  };

  const renderChart = (history, publicationYear, updated) => {
    chart.replaceChildren();
    const years = Object.keys(history)
      .map(Number)
      .filter((year) => Number.isInteger(year) && year >= 1800);
    const thisYear = Number(updated.slice(0, 4));
    const startYear = years.length ? Math.min(...years) : Number(publicationYear) || thisYear;
    const endYear = Math.max(thisYear, ...years);
    const values = Array.from({ length: Math.min(200, Math.max(1, endYear - startYear + 1)) }, (_, i) => {
      const year = startYear + i;
      return { year, count: Math.max(0, Number(history[year]) || 0) };
    });
    const maximum = Math.max(0, ...values.map((item) => item.count));
    values.forEach(({ year, count }) => {
      const item = document.createElement("li");
      const bar = document.createElement("button");
      bar.type = "button";
      bar.className = "publication-year-bar";
      bar.setAttribute("aria-label", `${year}: ${count} citations`);
      const value = document.createElement("span");
      value.className = "publication-year-value";
      value.textContent = count;
      const track = document.createElement("span");
      track.className = "publication-year-track";
      track.setAttribute("aria-hidden", "true");
      const fill = document.createElement("span");
      fill.className = "publication-year-fill";
      fill.style.setProperty("--publication-bar-ratio", `${maximum ? (count / maximum) * 100 : 0}%`);
      if (count === 0) fill.style.height = "0";
      track.append(fill);
      const label = document.createElement("span");
      label.className = "publication-year-label";
      label.textContent = year;
      bar.append(value, track, label);
      item.append(bar);
      chart.append(item);
    });
  };

  const open = (button, pin) => {
    clearTimers();
    if (activeButton && activeButton !== button) {
      activeButton.setAttribute("aria-expanded", "false");
      activeButton.closest("li").classList.remove("is-citation-active");
    }
    activeButton = button;
    pinned = pin;
    const entry = button.closest(".publication-entry-column");
    const paperId = entry.dataset.scholarId;
    const paper = papers[paperId];
    const hasHistory = paper?.citations_by_year != null && Boolean(paper.history_updated);
    document.getElementById("publication-detail-paper").textContent = entry.querySelector(".title").textContent.trim();
    document.getElementById("publication-detail-total").textContent = hasHistory ? paper.history_total : (paper?.citations ?? "—");
    document.getElementById("publication-detail-updated").textContent = hasHistory ? `Citation data updated ${paper.history_updated}.` : "";
    chart.hidden = !hasHistory;
    empty.hidden = hasHistory && paper.history_total !== 0;
    empty.textContent = hasHistory ? "No citations yet." : "Annual citation data is not available yet.";
    if (hasHistory) renderChart(paper.citations_by_year, entry.dataset.publicationYear, paper.history_updated);
    else chart.replaceChildren();

    const scholarLink = document.getElementById("publication-detail-scholar");
    scholarLink.hidden = !paperId;
    if (paperId) {
      const params = new URLSearchParams({ view_op: "view_citation", hl: "en", user: paperId.split(":")[0], citation_for_view: paperId });
      scholarLink.href = `https://scholar.google.com/citations?${params}`;
    } else scholarLink.removeAttribute("href");

    snapshot.hidden = true;
    detail.hidden = false;
    sidebar.setAttribute("aria-labelledby", "publication-detail-title");
    button.setAttribute("aria-expanded", "true");
    button.closest("li").classList.add("is-citation-active");
    page.classList.add("is-citation-open");
    page.classList.toggle("is-citation-pinned", pinned);
    syncModal();
    detailYearNavigation.refresh();
    if (pin) closeButton.focus({ preventScroll: true });
  };

  triggers.forEach((button) => {
    button.hidden = false;
    button.addEventListener("pointerenter", () => {
      if (pinned || smallScreen.matches || !hoverPointer.matches) return;
      clearTimers();
      openTimer = window.setTimeout(() => open(button, false), 300);
    });
    button.addEventListener("pointerleave", scheduleClose);
    button.addEventListener("click", () => {
      if (activeButton === button && pinned) close(true);
      else open(button, true);
    });
    const item = button.closest("li");
    item.addEventListener("pointerenter", () => {
      if (activeButton === button) window.clearTimeout(closeTimer);
    });
    item.addEventListener("pointerleave", () => {
      if (activeButton === button) scheduleClose();
    });
  });

  sidebar.addEventListener("pointerenter", () => window.clearTimeout(closeTimer));
  sidebar.addEventListener("pointerleave", () => {
    if (!detail.contains(document.activeElement)) scheduleClose();
  });
  detail.addEventListener("focusin", () => window.clearTimeout(closeTimer));
  detail.addEventListener("focusout", (event) => {
    if (!detail.contains(event.relatedTarget)) scheduleClose();
  });
  closeButton.addEventListener("click", () => close(true));
  backdrop.addEventListener("click", () => close(true));
  document.addEventListener("click", (event) => {
    if (activeButton && !sidebar.contains(event.target) && !event.target.closest(".publication-citation-trigger")) close();
  });
  document.addEventListener("keydown", (event) => {
    if (!activeButton) {
      if (event.key === "Escape") clearTimers();
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      close(true);
    } else if (event.key === "Tab" && smallScreen.matches) {
      const focusable = Array.from(detail.querySelectorAll("button, a[href]")).filter((element) => !element.disabled && !element.closest("[hidden]"));
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });
  smallScreen.addEventListener("change", () => {
    if (activeButton) close(true);
  });
});
