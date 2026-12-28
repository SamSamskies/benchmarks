(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const HIDDEN_MODELS_STORAGE_KEY = "local-eval-hidden-models";
  const THINK_LEVEL_ORDER = ["off", "minimal", "low", "medium", "high", "xhigh", "max", "thinking"];
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

  const state = {
    data: null,
    suiteVersion: null,
    scope: "overall", // "overall" or task.id
    highlightedModel: null,
    hiddenModels: new Set(),
    tableSyncWithFilter: true,
  };

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function svgEl(tag, attrs, text) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) node.setAttribute(k, String(v));
      }
    }
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function formatSeconds(sec) {
    if (!Number.isFinite(sec)) return "—";
    if (sec >= 100) return `${Math.round(sec)}s`;
    return `${sec.toFixed(1)}s`;
  }

  function scoreClass(score) {
    if (score >= 99.9) return "pass";
    if (score >= 50) return "warn";
    return "fail";
  }

  function getTaskEntry(model, taskId) {
    return (model.tasks || []).find((t) => t.id === taskId) || null;
  }

  function getScopedMetrics(model) {
    if (state.scope === "overall") {
      return {
        score: model.summary.intelligence_index,
        time: model.summary.mean_time_per_task_s,
        tps: model.summary.mean_tokens_per_sec,
        checksPassed: (model.tasks || []).reduce((acc, t) => acc + (t.grade?.passed_checks || 0), 0),
        checksTotal: (model.tasks || []).reduce((acc, t) => acc + (t.grade?.total_checks || 0), 0),
      };
    }
    const task = getTaskEntry(model, state.scope);
    if (!task) {
      return { score: 0, time: 0, tps: 0, checksPassed: 0, checksTotal: 10 };
    }
    return {
      score: task.grade?.score ?? 0,
      time: task.inference_time_s ?? 0,
      tps: task.tokens_per_sec ?? 0,
      checksPassed: task.grade?.passed_checks ?? 0,
      checksTotal: task.grade?.total_checks ?? 10,
    };
  }

  function initTheme() {
    const saved = localStorage.getItem("local-eval-theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const initial = saved || (prefersDark ? "dark" : "light");
    applyTheme(initial);

    const btn = document.getElementById("theme-toggle");
    btn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      const next = current === "dark" ? "light" : "dark";
      applyTheme(next);
      localStorage.setItem("local-eval-theme", next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const label = document.querySelector("#theme-toggle .theme-label");
    if (label) label.textContent = theme === "dark" ? "Light" : "Dark";
  }

  function roundedTopBarPath(x, y, w, h, r) {
    if (h <= 0) return `M ${x} ${y} H ${x + w}`;
    const radius = Math.min(r, w / 2, h);
    return [
      `M ${x} ${y + h}`,
      `V ${y + radius}`,
      `Q ${x} ${y} ${x + radius} ${y}`,
      `H ${x + w - radius}`,
      `Q ${x + w} ${y} ${x + w} ${y + radius}`,
      `V ${y + h}`,
      "Z",
    ].join(" ");
  }

  function niceMaxAndTicks(maxVal, targetTicks = 4) {
    if (maxVal <= 0) return { max: 10, ticks: [0, 2.5, 5, 7.5, 10] };
    const roughStep = maxVal / targetTicks;
    const mag = Math.pow(10, Math.floor(Math.log10(roughStep)));
    const norm = roughStep / mag;
    let step = mag;
    if (norm > 5) step = 10 * mag;
    else if (norm > 2) step = 5 * mag;
    else if (norm > 1) step = 2 * mag;

    const niceMax = Math.ceil((maxVal * 1.08) / step) * step;
    const ticks = [];
    for (let v = 0; v <= niceMax + step * 0.001; v += step) {
      ticks.push(Math.round(v * 100) / 100);
    }
    return { max: niceMax, ticks };
  }

  function entryKey(model) {
    return model.entry_id || model.model;
  }

  function getSuitesMap() {
    if (state.data?.suites && typeof state.data.suites === "object") {
      return state.data.suites;
    }
    if (state.data?.suite_version) {
      return { [state.data.suite_version]: state.data };
    }
    return {};
  }

  function getActiveSuite() {
    const map = getSuitesMap();
    if (state.suiteVersion && map[state.suiteVersion]) {
      return map[state.suiteVersion];
    }
    const def = state.data?.default_suite || state.data?.suite_version;
    if (def && map[def]) return map[def];
    const keys = Object.keys(map);
    return keys.length ? map[keys[0]] : { suite_version: "3.0.0", tasks: [], models: [] };
  }

  function hiddenStorageKey() {
    const ver = getActiveSuite().suite_version || "2.0.0";
    return ver === "2.0.0" ? HIDDEN_MODELS_STORAGE_KEY : `${HIDDEN_MODELS_STORAGE_KEY}-${ver}`;
  }

  function getAllModels() {
    return getActiveSuite().models || [];
  }

  function getVisibleModels() {
    return getAllModels().filter((m) => !state.hiddenModels.has(entryKey(m)));
  }

  function loadHiddenModels() {
    try {
      const raw = localStorage.getItem(hiddenStorageKey());
      if (!raw) {
        state.hiddenModels = new Set();
        return;
      }
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) {
        state.hiddenModels = new Set();
        return;
      }
      const validKeys = new Set(getAllModels().map(entryKey));
      state.hiddenModels = new Set(parsed.filter((k) => typeof k === "string" && validKeys.has(k)));
    } catch {
      state.hiddenModels = new Set();
    }
  }

  function saveHiddenModels() {
    const storageKey = hiddenStorageKey();
    try {
      if (state.hiddenModels.size === 0) {
        localStorage.removeItem(storageKey);
      } else {
        localStorage.setItem(storageKey, JSON.stringify([...state.hiddenModels]));
      }
    } catch {
      // Ignore storage quota / privacy mode errors
    }
  }

  function setVisibleKeys(visibleSet, announcement) {
    const allKeys = getAllModels().map(entryKey);
    state.hiddenModels = new Set(allKeys.filter((k) => !visibleSet.has(k)));
    saveHiddenModels();

    if (state.highlightedModel && state.hiddenModels.has(state.highlightedModel)) {
      state.highlightedModel = null;
    }

    renderModelFilterUI();
    renderCharts();
    applyTableFilter();
    syncRowHighlight();

    const status = document.getElementById("model-filter-status");
    if (status && announcement) {
      status.textContent = announcement;
    }
  }

  function resetModelFilter() {
    const allKeys = new Set(getAllModels().map(entryKey));
    setVisibleKeys(allKeys, `Showing all ${allKeys.size} models`);
  }

  function showTooltip(evt, model, metrics) {
    const tip = document.getElementById("chart-tooltip");
    tip.innerHTML = "";
    tip.appendChild(el("div", { class: "tooltip-title" }, model.display_name || model.model));

    const rows = [
      ["Score", `${metrics.score.toFixed(1)} / 100 (${metrics.checksPassed}/${metrics.checksTotal})`],
      ["Time / Task", `${metrics.time.toFixed(2)}s`],
      ["Decode Speed", `${metrics.tps.toFixed(1)} tok/s`],
    ];
    if (model.think_level) {
      rows.push(["Thinking", model.think_level]);
    }
    if (model.model_info?.parameter_size) {
      rows.push(["Size / Quant", `${model.model_info.parameter_size} · ${model.model_info.quantization_level || "—"}`]);
    }
    for (const [k, v] of rows) {
      const row = el("div", { class: "tooltip-row" });
      row.appendChild(el("span", null, k));
      row.appendChild(el("strong", null, v));
      tip.appendChild(row);
    }

    tip.hidden = false;
    positionTooltip(evt);
  }

  function positionTooltip(evt) {
    const tip = document.getElementById("chart-tooltip");
    if (tip.hidden) return;
    const pad = 14;
    const rect = tip.getBoundingClientRect();
    let x = evt.clientX + pad;
    let y = evt.clientY - rect.height - pad;
    if (x + rect.width > window.innerWidth - 10) x = evt.clientX - rect.width - pad;
    if (y < 10) y = evt.clientY + pad;
    tip.style.left = `${x}px`;
    tip.style.top = `${y}px`;
  }

  function hideTooltip() {
    document.getElementById("chart-tooltip").hidden = true;
  }

  function toggleHighlight(modelName) {
    state.highlightedModel = state.highlightedModel === modelName ? null : modelName;
    renderCharts();
    syncRowHighlight();
  }

  function syncRowHighlight() {
    const rows = document.querySelectorAll("#table-body tr");
    for (const tr of rows) {
      tr.classList.toggle("row-highlighted", tr.dataset.model === state.highlightedModel);
    }
  }

  const LABEL_FONT_PRIMARY = '500 11.5px -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif';
  const LABEL_FONT_SECONDARY = '400 10.5px "SF Mono", ui-monospace, Menlo, Consolas, monospace';
  const TILT_ANGLE_DEG = 36;
  const TILT_ANGLE_RAD = (TILT_ANGLE_DEG * Math.PI) / 180;
  const UPRIGHT_MAX_BARS = 8;
  let measureCtx = null;

  function measureLabelWidth(text, font, fallbackCharW) {
    if (!text) return 0;
    try {
      if (!measureCtx) {
        const canvas = document.createElement("canvas");
        measureCtx = canvas.getContext("2d");
      }
      if (measureCtx) {
        measureCtx.font = font;
        return measureCtx.measureText(text).width * 1.06;
      }
    } catch {
      // Fall back to heuristic below
    }
    return text.length * fallbackCharW;
  }

  function getBarLabelLines(model, n) {
    const primary = model.base_name || model.display_base || model.model || "";
    let secondary = "";
    if (model.think_level && n <= 3 && model.tag_name) {
      secondary = `${model.think_level} · ${model.tag_name}`;
    } else if (model.think_level) {
      secondary = model.think_level;
    } else if (n <= 3 && model.tag_name) {
      secondary = model.tag_name;
    }
    return { primary, secondary };
  }

  function renderBarChart({ containerId, models, metricKey, valueFormatter, sortDesc, fixedMax }) {
    const container = document.getElementById(containerId);
    container.innerHTML = "";

    const items = models
      .map((m) => ({ model: m, metrics: getScopedMetrics(m) }))
      .sort((a, b) => {
        const diff = a.metrics[metricKey] - b.metrics[metricKey];
        if (Math.abs(diff) > 1e-9) return sortDesc ? -diff : diff;
        return collator.compare(entryKey(a.model), entryKey(b.model));
      });

    const rawMax = Math.max(...items.map((it) => it.metrics[metricKey]), 0);
    const scale = fixedMax
      ? { max: fixedMax, ticks: [0, 25, 50, 75, 100] }
      : niceMaxAndTicks(rawMax, 4);

    const n = items.length;
    const labels = items.map(({ model }) => {
      const lines = getBarLabelLines(model, n);
      return {
        ...lines,
        primaryW: measureLabelWidth(lines.primary, LABEL_FONT_PRIMARY, 6.4),
        secondaryW: measureLabelWidth(lines.secondary, LABEL_FONT_SECONDARY, 6.5),
      };
    });
    const maxLineW = labels.reduce((m, l) => Math.max(m, l.primaryW, l.secondaryW), 0);
    const hasSecondary = labels.some((l) => Boolean(l.secondary));
    const useTiltedLabels = n > UPRIGHT_MAX_BARS;

    const plotH = 225;
    const badgeGap = 10;
    const badgeSize = 24;
    const labelTopOffset = 15;
    const secondaryLineGap = 14;
    const topMargin = 20;
    const rightMargin = 20;

    let leftMargin = 42;
    let slotW;
    let bottomMargin;

    if (!useTiltedLabels) {
      slotW = Math.max(96, Math.ceil(maxLineW + 18));
      const minPlotW = 540 - leftMargin - rightMargin;
      const plotW = Math.max(minPlotW, n * slotW);
      slotW = plotW / Math.max(1, n);
      const labelDepth = labelTopOffset + (hasSecondary ? secondaryLineGap : 0) + 14;
      bottomMargin = badgeGap + badgeSize + labelDepth;
    } else {
      slotW = 96;
      const cos = Math.cos(TILT_ANGLE_RAD);
      const sin = Math.sin(TILT_ANGLE_RAD);
      const line2Offset = hasSecondary ? secondaryLineGap : 0;

      let maxDown = 0;
      labels.forEach((lbl, idx) => {
        const w1 = lbl.primaryW;
        const w2 = lbl.secondaryW;
        // SVG rotate(-θ): (x, y) -> (x cos θ + y sin θ, -x sin θ + y cos θ)
        const leftReach = Math.max(w1 * cos, w2 * cos - line2Offset * sin);
        const anchorX = leftMargin + slotW * (idx + 0.5) + 4;
        const neededLeft = leftReach + 12 - (anchorX - leftMargin);
        if (neededLeft > leftMargin) leftMargin = Math.ceil(neededLeft);

        const down1 = w1 * sin + 3 * cos;
        const down2 = lbl.secondary ? w2 * sin + (line2Offset + 3) * cos : 0;
        maxDown = Math.max(maxDown, down1, down2);
      });
      bottomMargin = Math.ceil(badgeGap + badgeSize + labelTopOffset + maxDown + 12);
    }

    const plotW = Math.max(540 - 42 - rightMargin, n * slotW);
    const chartWidth = leftMargin + plotW + rightMargin;
    const margin = { top: topMargin, right: rightMargin, bottom: bottomMargin, left: leftMargin };
    const chartHeight = margin.top + plotH + margin.bottom;

    const svg = svgEl("svg", {
      viewBox: `0 0 ${chartWidth} ${chartHeight}`,
      class: "bar-chart-svg",
      role: "img",
      "aria-label": `${metricKey} comparison chart`,
    });

    // Horizontal dotted gridlines
    for (const tick of scale.ticks) {
      const y = margin.top + plotH - (tick / scale.max) * plotH;
      svg.appendChild(
        svgEl("line", {
          x1: margin.left,
          x2: chartWidth - margin.right,
          y1: y,
          y2: y,
          class: "grid-line",
        })
      );
      const labelTxt = fixedMax ? String(tick) : `${tick}s`;
      svg.appendChild(
        svgEl(
          "text",
          {
            x: margin.left - 8,
            y: y + 4,
            "text-anchor": "end",
            class: "axis-label",
          },
          labelTxt
        )
      );
    }

    slotW = plotW / Math.max(1, n);
    const barW = Math.min(62, Math.max(28, slotW * 0.56));

    items.forEach(({ model, metrics }, idx) => {
      const val = metrics[metricKey];
      const barH = Math.max(0, (val / scale.max) * plotH);
      const cx = margin.left + slotW * (idx + 0.5);
      const bx = cx - barW / 2;
      const by = margin.top + plotH - barH;
      const color = model.brand?.color || "#6d4aff";

      const key = entryKey(model);
      const isDimmed = state.highlightedModel && state.highlightedModel !== key;
      const isHi = state.highlightedModel === key;
      const group = svgEl("g", {
        class: `bar-group${isDimmed ? " dimmed" : ""}${isHi ? " highlighted" : ""}`,
        tabindex: "0",
        role: "button",
        "aria-label": `${model.display_name || model.model}: ${valueFormatter(val)}`,
      });

      const barPath = svgEl("path", {
        d: roundedTopBarPath(bx, by, barW, barH, 8),
        fill: color,
        class: "bar-rect",
      });
      group.appendChild(barPath);

      // Value label centered inside bar (or above if bar is short)
      const labelInside = barH >= 32;
      group.appendChild(
        svgEl(
          "text",
          {
            x: cx,
            y: labelInside ? by + barH / 2 + 5 : by - 8,
            "text-anchor": "middle",
            class: labelInside ? "bar-value-inside" : "bar-value-above",
          },
          valueFormatter(val)
        )
      );

      // Family monogram badge directly under baseline (like Artificial Analysis icons)
      const badgeY = margin.top + plotH + badgeGap;
      group.appendChild(
        svgEl("rect", {
          x: cx - badgeSize / 2,
          y: badgeY,
          width: badgeSize,
          height: badgeSize,
          rx: 6,
          fill: color,
          "fill-opacity": "0.14",
          stroke: color,
          "stroke-opacity": "0.35",
          "stroke-width": "1",
        })
      );
      group.appendChild(
        svgEl(
          "text",
          {
            x: cx,
            y: badgeY + 15.5,
            "text-anchor": "middle",
            fill: color,
            class: "monogram-text",
          },
          model.brand?.monogram || "LM"
        )
      );

      // Two-line model label below badge (upright when <= 8 bars, tilted -36deg with dynamic margins above that)
      const labelY = badgeY + badgeSize + labelTopOffset;
      const { primary, secondary } = labels[idx];
      if (!useTiltedLabels) {
        group.appendChild(
          svgEl(
            "text",
            {
              x: cx,
              y: labelY,
              "text-anchor": "middle",
              class: "bar-model-label",
            },
            primary
          )
        );
        if (secondary) {
          group.appendChild(
            svgEl(
              "text",
              {
                x: cx,
                y: labelY + secondaryLineGap,
                "text-anchor": "middle",
                class: "bar-model-tag",
              },
              secondary
            )
          );
        }
      } else {
        const labelGroup = svgEl("g", {
          transform: `translate(${cx + 4} ${labelY}) rotate(-${TILT_ANGLE_DEG})`,
        });
        labelGroup.appendChild(
          svgEl(
            "text",
            {
              x: 0,
              y: 0,
              "text-anchor": "end",
              class: "bar-model-label",
            },
            primary
          )
        );
        if (secondary) {
          labelGroup.appendChild(
            svgEl(
              "text",
              {
                x: 0,
                y: secondaryLineGap,
                "text-anchor": "end",
                class: "bar-model-tag",
              },
              secondary
            )
          );
        }
        group.appendChild(labelGroup);
      }

      group.addEventListener("mouseenter", (e) => showTooltip(e, model, metrics));
      group.addEventListener("mousemove", positionTooltip);
      group.addEventListener("mouseleave", hideTooltip);
      group.addEventListener("click", () => toggleHighlight(key));
      group.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          toggleHighlight(key);
        }
      });

      svg.appendChild(group);
    });

    container.appendChild(svg);
  }

  function renderFrontierChart(models) {
    const container = document.getElementById("frontier-chart");
    container.innerHTML = "";

    const points = models.map((m) => ({
      model: m,
      metrics: getScopedMetrics(m),
    }));

    const maxT = Math.max(...points.map((p) => p.metrics.time), 1);
    const xScale = niceMaxAndTicks(maxT, 4);
    const width = 560;
    const height = 250;
    const margin = { top: 20, right: 26, bottom: 40, left: 46 };
    const plotW = width - margin.left - margin.right;
    const plotH = height - margin.top - margin.bottom;

    const svg = svgEl("svg", {
      viewBox: `0 0 ${width} ${height}`,
      class: "frontier-svg",
      role: "img",
      "aria-label": "Speed versus intelligence scatter plot",
    });

    // Y gridlines (0..100)
    for (const yVal of [0, 25, 50, 75, 100]) {
      const y = margin.top + plotH - (yVal / 100) * plotH;
      svg.appendChild(
        svgEl("line", {
          x1: margin.left,
          x2: width - margin.right,
          y1: y,
          y2: y,
          class: "grid-line",
        })
      );
      svg.appendChild(
        svgEl(
          "text",
          { x: margin.left - 8, y: y + 4, "text-anchor": "end", class: "axis-label" },
          String(yVal)
        )
      );
    }

    // X ticks
    for (const xVal of xScale.ticks) {
      const x = margin.left + (xVal / xScale.max) * plotW;
      svg.appendChild(
        svgEl("line", {
          x1: x,
          x2: x,
          y1: margin.top,
          y2: margin.top + plotH,
          class: "grid-line",
        })
      );
      svg.appendChild(
        svgEl(
          "text",
          { x, y: margin.top + plotH + 16, "text-anchor": "middle", class: "axis-label" },
          `${xVal}s`
        )
      );
    }

    svg.appendChild(
      svgEl(
        "text",
        {
          x: margin.left + plotW / 2,
          y: height - 4,
          "text-anchor": "middle",
          class: "axis-label",
        },
        "Mean Inference Time per Task (seconds, lower is faster)"
      )
    );

    // Pareto frontier (sorted by time ascending, tracking rising score)
    const sortedByTime = [...points].sort((a, b) => a.metrics.time - b.metrics.time);
    const frontierPts = [];
    let bestScore = -1;
    for (const pt of sortedByTime) {
      if (pt.metrics.score > bestScore) {
        frontierPts.push(pt);
        bestScore = pt.metrics.score;
      }
    }
    if (frontierPts.length >= 2) {
      const d = frontierPts
        .map((pt, i) => {
          const px = margin.left + (pt.metrics.time / xScale.max) * plotW;
          const py = margin.top + plotH - (pt.metrics.score / 100) * plotH;
          return `${i === 0 ? "M" : "L"} ${px} ${py}`;
        })
        .join(" ");
      svg.appendChild(svgEl("path", { d, class: "frontier-line" }));
    }

    const pointNodes = new Map();
    const legendNodes = new Map();

    function setHoverPreview(targetKey) {
      const activeKey = targetKey ?? state.highlightedModel;
      for (const [k, node] of pointNodes.entries()) {
        node.classList.toggle("dimmed", Boolean(activeKey && activeKey !== k));
        node.classList.toggle("highlighted", activeKey === k);
      }
      for (const [k, btn] of legendNodes.entries()) {
        btn.classList.toggle("dimmed", Boolean(activeKey && activeKey !== k));
        btn.classList.toggle("highlighted", activeKey === k);
      }
    }

    for (const { model, metrics } of points) {
      const key = entryKey(model);
      const px = margin.left + (metrics.time / xScale.max) * plotW;
      const py = margin.top + plotH - (metrics.score / 100) * plotH;
      const color = model.brand?.color || "#6d4aff";
      const isDimmed = state.highlightedModel && state.highlightedModel !== key;
      const isHi = state.highlightedModel === key;
      const isHighRing = model.think_level === "high" || model.think_level === "xhigh" || model.think_level === "max";

      const g = svgEl("g", {
        class: `frontier-point${isDimmed ? " dimmed" : ""}${isHi ? " highlighted" : ""}`,
        tabindex: "0",
        role: "button",
        "aria-label": `${model.display_name || model.model}: score ${metrics.score}, time ${metrics.time}s`,
      });
      g.appendChild(
        svgEl("circle", {
          cx: px,
          cy: py,
          r: 14,
          stroke: color,
          class: "frontier-halo",
        })
      );
      g.appendChild(
        svgEl("circle", {
          cx: px,
          cy: py,
          r: 8,
          fill: color,
          class: "frontier-dot",
        })
      );
      if (isHighRing) {
        g.appendChild(
          svgEl("circle", {
            cx: px,
            cy: py,
            r: 4,
            class: "frontier-inner-ring",
          })
        );
      }
      g.appendChild(
        svgEl("circle", {
          cx: px,
          cy: py,
          r: 16,
          class: "frontier-hit",
        })
      );

      g.addEventListener("mouseenter", (e) => {
        showTooltip(e, model, metrics);
        setHoverPreview(key);
      });
      g.addEventListener("mousemove", positionTooltip);
      g.addEventListener("mouseleave", () => {
        hideTooltip();
        setHoverPreview(null);
      });
      g.addEventListener("click", () => toggleHighlight(key));
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          toggleHighlight(key);
        }
      });

      pointNodes.set(key, g);
      svg.appendChild(g);
    }

    container.appendChild(svg);

    const legend = el("div", { class: "frontier-legend", role: "group", "aria-label": "Frontier chart legend" });
    const sortedLegend = [...points].sort((a, b) => {
      const diff = b.metrics.score - a.metrics.score;
      if (Math.abs(diff) > 1e-9) return diff;
      return a.metrics.time - b.metrics.time;
    });
    for (const { model, metrics } of sortedLegend) {
      const key = entryKey(model);
      const color = model.brand?.color || "#6d4aff";
      const isDimmed = state.highlightedModel && state.highlightedModel !== key;
      const isHi = state.highlightedModel === key;
      const isHighRing = model.think_level === "high" || model.think_level === "xhigh" || model.think_level === "max";

      const btn = el("button", {
        type: "button",
        class: `frontier-legend-item${isDimmed ? " dimmed" : ""}${isHi ? " highlighted" : ""}`,
        "aria-pressed": isHi ? "true" : "false",
      });
      btn.appendChild(
        el("span", {
          class: `frontier-legend-swatch${isHighRing ? " ringed" : ""}`,
          style: isHighRing ? `color:${color};background:${color}` : `background:${color}`,
          "aria-hidden": "true",
        })
      );
      btn.appendChild(el("span", { class: "frontier-legend-name" }, model.display_base || model.base_name));
      btn.appendChild(
        el(
          "span",
          { class: "frontier-legend-stats" },
          `${metrics.score.toFixed(1)} · ${formatSeconds(metrics.time)}`
        )
      );

      btn.addEventListener("mouseenter", () => setHoverPreview(key));
      btn.addEventListener("mouseleave", () => setHoverPreview(null));
      btn.addEventListener("focus", () => setHoverPreview(key));
      btn.addEventListener("blur", () => setHoverPreview(null));
      btn.addEventListener("click", () => toggleHighlight(key));

      legendNodes.set(key, btn);
      legend.appendChild(btn);
    }

    container.appendChild(legend);
  }

  const FULL_ROW_THRESHOLD = 5;

  function renderChartEmptyState(containerId) {
    const container = document.getElementById(containerId);
    container.innerHTML = "";
    const box = el("div", { class: "chart-empty-state" });
    box.appendChild(el("p", null, "No models selected."));
    const btn = el("button", { type: "button", class: "scope-pill active" }, "Show all models");
    btn.addEventListener("click", resetModelFilter);
    box.appendChild(btn);
    container.appendChild(box);
  }

  function renderCharts() {
    const allModels = getAllModels();
    if (!allModels.length) return;
    const models = getVisibleModels();

    const intelSubtitle = document.getElementById("intel-subtitle");
    const timeSubtitle = document.getElementById("time-subtitle");
    if (state.scope === "overall") {
      intelSubtitle.textContent = "Real-World Engineering Index (0–100) · Higher is better";
      timeSubtitle.textContent = "Mean inference time (seconds) per task · Lower is better";
    } else {
      const task = (getActiveSuite().tasks || []).find((t) => t.id === state.scope);
      intelSubtitle.textContent = `${task ? task.title : state.scope} (0–100) · Higher is better`;
      timeSubtitle.textContent = `Inference time (seconds) for ${task ? task.short_label : state.scope} · Lower is better`;
    }

    const heroGrid = document.getElementById("hero-charts");
    if (models.length === 0) {
      heroGrid.classList.remove("is-stacked");
      renderChartEmptyState("intelligence-chart");
      renderChartEmptyState("time-chart");
      renderChartEmptyState("frontier-chart");
      return;
    }

    // Stack charts full-width once there are enough models that half-width text gets tiny
    heroGrid.classList.toggle("is-stacked", models.length > FULL_ROW_THRESHOLD);

    renderBarChart({
      containerId: "intelligence-chart",
      models,
      metricKey: "score",
      valueFormatter: (v) => (Number.isInteger(v) ? String(v) : v.toFixed(1)),
      sortDesc: true,
      fixedMax: 100,
    });

    renderBarChart({
      containerId: "time-chart",
      models,
      metricKey: "time",
      valueFormatter: (v) => formatSeconds(v),
      sortDesc: false,
      fixedMax: null,
    });

    renderFrontierChart(models);
  }

  function sortModelsForChecklist(models) {
    return [...models].sort((a, b) => {
      const baseCmp = collator.compare(a.base_name || a.model, b.base_name || b.model);
      if (baseCmp !== 0) return baseCmp;

      const tagCmp = collator.compare(a.tag_name || "", b.tag_name || "");
      if (tagCmp !== 0) return tagCmp;

      const la = (a.think_level || "").toLowerCase();
      const lb = (b.think_level || "").toLowerCase();
      const ia = THINK_LEVEL_ORDER.indexOf(la);
      const ib = THINK_LEVEL_ORDER.indexOf(lb);
      if (ia !== -1 && ib !== -1 && ia !== ib) return ia - ib;
      if (ia !== -1 && ib === -1) return -1;
      if (ib !== -1 && ia === -1) return 1;
      const levelCmp = collator.compare(la, lb);
      if (levelCmp !== 0) return levelCmp;

      return collator.compare(entryKey(a), entryKey(b));
    });
  }

  function renderModelFilterUI() {
    const all = getAllModels();
    const totalCount = all.length;
    const visibleKeys = new Set(getVisibleModels().map(entryKey));
    const visibleCount = visibleKeys.size;
    const isFiltered = visibleCount < totalCount;

    const countBadge = document.getElementById("model-filter-count");
    const selectAllBtn = document.getElementById("model-filter-select-all");
    const clearAllBtn = document.getElementById("model-filter-clear-all");
    const grid = document.getElementById("model-filter-grid");

    if (countBadge) {
      countBadge.textContent = `${visibleCount} of ${totalCount} shown`;
      countBadge.classList.toggle("is-filtered", isFiltered);
    }
    if (selectAllBtn) selectAllBtn.disabled = visibleCount === totalCount;
    if (clearAllBtn) clearAllBtn.disabled = visibleCount === 0;
    if (!grid) return;

    grid.innerHTML = "";
    const sorted = sortModelsForChecklist(all);
    const labelCounts = new Map();
    for (const m of sorted) {
      const baseLabel = m.display_base || m.base_name || m.model;
      labelCounts.set(baseLabel, (labelCounts.get(baseLabel) || 0) + 1);
    }

    for (const model of sorted) {
      const key = entryKey(model);
      const isChecked = visibleKeys.has(key);
      const color = model.brand?.color || "#6d4aff";
      const baseLabel = model.display_base || model.base_name || model.model;
      const displayLabel = (labelCounts.get(baseLabel) || 0) > 1 ? model.display_name || model.model : baseLabel;

      const label = el("label", {
        class: "model-check-card",
        title: model.display_name || model.model,
      });

      const checkbox = el("input", { type: "checkbox", class: "filter-checkbox" });
      checkbox.checked = isChecked;
      checkbox.addEventListener("change", () => {
        const next = new Set(getVisibleModels().map(entryKey));
        if (checkbox.checked) next.add(key);
        else next.delete(key);
        setVisibleKeys(next);
      });

      label.appendChild(checkbox);
      label.appendChild(el("span", { class: "model-check-dot", style: `background:${color}`, "aria-hidden": "true" }));
      label.appendChild(el("span", { class: "model-check-label" }, displayLabel));
      grid.appendChild(label);
    }
  }

  function setupModelFilter() {
    const selectAllBtn = document.getElementById("model-filter-select-all");
    const clearAllBtn = document.getElementById("model-filter-clear-all");
    const tableToggle = document.getElementById("table-filter-toggle");
    const tableEmptyBtn = document.querySelector('#table-empty-state [data-action="reset-model-filter"]');

    if (selectAllBtn) {
      selectAllBtn.addEventListener("click", resetModelFilter);
    }
    if (clearAllBtn) {
      clearAllBtn.addEventListener("click", () => {
        setVisibleKeys(new Set(), "All models hidden");
      });
    }
    if (tableEmptyBtn) {
      tableEmptyBtn.addEventListener("click", resetModelFilter);
    }
    if (tableToggle) {
      tableToggle.addEventListener("click", () => {
        state.tableSyncWithFilter = !state.tableSyncWithFilter;
        applyTableFilter();
      });
    }
  }

  function renderSuitePills() {
    const bar = document.getElementById("suite-bar");
    const wrap = document.getElementById("suite-pills");
    if (!wrap || !bar) return;
    wrap.innerHTML = "";
    const suites = Object.values(getSuitesMap());
    if (suites.length <= 1) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;

    for (const suite of suites) {
      const ver = suite.suite_version;
      const isActive = getActiveSuite().suite_version === ver;
      const count = (suite.models || []).length;
      const btn = el("button", {
        type: "button",
        class: `scope-pill${isActive ? " active" : ""}`,
        "aria-pressed": isActive ? "true" : "false",
      });
      btn.appendChild(el("span", null, suite.label || `v${ver}`));
      btn.appendChild(el("span", { class: "suite-pill-count" }, String(count)));
      btn.addEventListener("click", () => {
        if (state.suiteVersion === ver) return;
        state.suiteVersion = ver;
        state.scope = "overall";
        state.highlightedModel = null;
        renderSuiteView();
      });
      wrap.appendChild(btn);
    }
  }

  function renderScopePills() {
    const wrap = document.getElementById("scope-pills");
    wrap.innerHTML = "";
    const suiteTasks = getActiveSuite().tasks || [];
    const scopes = [{ id: "overall", label: `Overall (All ${suiteTasks.length} Tasks)` }].concat(
      suiteTasks.map((t) => ({ id: t.id, label: t.short_label }))
    );

    for (const sc of scopes) {
      const btn = el(
        "button",
        {
          type: "button",
          class: `scope-pill${state.scope === sc.id ? " active" : ""}`,
          "aria-pressed": state.scope === sc.id ? "true" : "false",
        },
        sc.label
      );
      btn.addEventListener("click", () => {
        state.scope = sc.id;
        renderScopePills();
        renderCharts();
      });
      wrap.appendChild(btn);
    }
  }

  function renderTaskOverview() {
    const list = document.getElementById("task-overview-list");
    list.innerHTML = "";
    for (const task of getActiveSuite().tasks || []) {
      const li = el("li", { class: "task-overview-item" });
      const left = el("div");
      left.appendChild(el("div", { class: "task-overview-name" }, task.title));
      left.appendChild(el("div", { class: "task-overview-desc" }, task.description));
      li.appendChild(left);
      li.appendChild(el("span", { class: "task-cat-chip" }, task.short_label));
      list.appendChild(li);
    }
  }

  function sortIconSvg() {
    const svg = svgEl("svg", {
      viewBox: "0 0 12 12",
      class: "sort-icon",
      "aria-hidden": "true",
    });
    svg.appendChild(
      svgEl("path", {
        d: "M6 2.2 L9.5 7.2 H2.5 Z",
        fill: "currentColor",
      })
    );
    return svg;
  }

  function buildTable() {
    const headRow = document.getElementById("table-head-row");
    const tbody = document.getElementById("table-body");
    headRow.innerHTML = "";
    tbody.innerHTML = "";

    const suite = getActiveSuite();
    const tasks = suite.tasks || [];
    const columns = [
      { key: "model", label: "Model", type: "text" },
      { key: "intelligence", label: "Intelligence", type: "number", defaultSort: "descending" },
      { key: "time", label: "Time / Task", type: "number" },
      { key: "tps", label: "Decode Speed", type: "number" },
      ...tasks.map((t) => ({ key: t.id, label: t.short_label, type: "number" })),
    ];

    for (const col of columns) {
      const th = el("th", {
        scope: "col",
        "data-type": col.type,
      });
      if (col.defaultSort) th.setAttribute("aria-sort", col.defaultSort);

      const btn = el("button", {
        type: "button",
        commandfor: "breakdown-table",
        command: "--sort",
      });
      btn.appendChild(el("span", null, col.label));
      btn.appendChild(sortIconSvg());
      th.appendChild(btn);
      headRow.appendChild(th);
    }

    for (const model of getAllModels()) {
      const key = entryKey(model);
      const tr = el("tr", { "data-model": key });

      const rowHead = el("th", { scope: "row", "data-value": model.display_name || model.model });
      const cellWrap = el("div", { class: "model-cell" });
      cellWrap.appendChild(
        el(
          "span",
          {
            class: "model-badge-pill",
            style: `background:${model.brand?.color || "#6d4aff"}`,
            "aria-hidden": "true",
          },
          model.brand?.monogram || "LM"
        )
      );
      const textWrap = el("div", { class: "model-cell-text" });
      textWrap.appendChild(el("span", { class: "model-cell-name" }, model.display_base || model.base_name));
      const subParts = [model.tag_name, model.model_info?.quantization_level].filter(Boolean);
      textWrap.appendChild(el("span", { class: "model-cell-sub" }, subParts.join(" · ") || model.model));
      cellWrap.appendChild(textWrap);
      rowHead.appendChild(cellWrap);
      tr.appendChild(rowHead);

      const tdIntel = el("td", {
        "data-label": "Intelligence",
        "data-value": model.summary.intelligence_index,
      });
      tdIntel.appendChild(el("span", { class: "metric-strong" }, `${model.summary.intelligence_index.toFixed(1)}`));
      tdIntel.appendChild(
        el(
          "span",
          { class: "metric-sub" },
          `${model.summary.tasks_perfect}/${model.summary.tasks_total} perfect`
        )
      );
      tr.appendChild(tdIntel);

      const tdTime = el("td", {
        "data-label": "Time / Task",
        "data-value": model.summary.mean_time_per_task_s,
      });
      tdTime.appendChild(el("span", { class: "metric-strong" }, `${model.summary.mean_time_per_task_s.toFixed(1)}s`));
      tdTime.appendChild(el("span", { class: "metric-sub" }, `${model.summary.total_time_s.toFixed(1)}s total`));
      tr.appendChild(tdTime);

      const tdTps = el("td", {
        "data-label": "Decode Speed",
        "data-value": model.summary.mean_tokens_per_sec,
      });
      tdTps.appendChild(el("span", { class: "metric-strong" }, `${model.summary.mean_tokens_per_sec.toFixed(1)}`));
      tdTps.appendChild(el("span", { class: "metric-sub" }, "tok/s"));
      tr.appendChild(tdTps);

      for (const taskDef of tasks) {
        const entry = getTaskEntry(model, taskDef.id);
        const score = entry?.grade?.score ?? 0;
        const sec = entry?.inference_time_s ?? 0;
        const td = el("td", {
          "data-label": taskDef.short_label,
          "data-value": score,
        });

        const btn = el("button", {
          type: "button",
          class: "task-score-btn",
          "aria-label": `Inspect ${model.display_name || model.model} on ${taskDef.title}: score ${score} in ${sec}s`,
        });
        const pillRow = el("span", { class: "score-pill-row" });
        pillRow.appendChild(el("span", { class: `score-pill ${scoreClass(score)}` }, `${score.toFixed(0)}`));
        const reason = entry?.done_reason;
        if (reason === "timeout") {
          pillRow.appendChild(el("span", { class: "done-badge to", title: "Wall-clock timeout" }, "TO"));
        } else if (reason === "length") {
          pillRow.appendChild(el("span", { class: "done-badge len", title: "Hit max output tokens" }, "LEN"));
        } else if (reason === "unsupported_tools") {
          pillRow.appendChild(el("span", { class: "done-badge notools", title: "Model does not support native tools" }, "NO-TOOLS"));
        }
        btn.appendChild(pillRow);
        btn.appendChild(el("span", { class: "score-time" }, formatSeconds(sec)));
        btn.addEventListener("click", () => openTaskModal(model, taskDef, entry));
        td.appendChild(btn);
        tr.appendChild(td);
      }

      tbody.appendChild(tr);
    }

    wireSortableTable();
  }

  function wireSortableTable() {
    const table = document.getElementById("breakdown-table");
    const tbody = table.tBodies[0];
    const status = document.getElementById("table-sort-status");

    function handleSort(button) {
      const th = button.closest("th");
      if (!th) return;
      const currentSort = th.getAttribute("aria-sort");
      const direction =
        currentSort === "ascending"
          ? "descending"
          : currentSort === "descending"
          ? "ascending"
          : th.dataset.type === "number"
          ? "descending"
          : "ascending";

      for (const header of table.tHead.rows[0].cells) {
        header.removeAttribute("aria-sort");
      }
      th.setAttribute("aria-sort", direction);

      const index = th.cellIndex;
      const type = th.dataset.type;
      const factor = direction === "ascending" ? 1 : -1;

      const rows = [...tbody.rows];
      const getVal = (row) => row.cells[index].dataset.value ?? row.cells[index].textContent.trim();

      rows.sort((a, b) => {
        if (type === "number") {
          return factor * (Number(getVal(a)) - Number(getVal(b)));
        }
        return factor * collator.compare(getVal(a), getVal(b));
      });

      // Reorder existing <tr> elements directly in tbody (per sortable-table guidance)
      for (const row of rows) {
        if (typeof tbody.moveBefore === "function") {
          tbody.moveBefore(row, null);
        } else {
          tbody.appendChild(row);
        }
      }

      status.textContent = `Sorted by ${button.textContent.trim()}, ${direction}, ${rows.filter((r) => !r.hidden).length} rows`;
    }

    if (!table.dataset.sortWired) {
      table.dataset.sortWired = "true";
      table.addEventListener("command", (event) => {
        if (event.command !== "--sort" || !event.source) return;
        handleSort(event.source);
      });

      // Fallback for browsers without Invoker Commands support
      if (!("commandForElement" in HTMLButtonElement.prototype)) {
        table.addEventListener("click", (event) => {
          const btn = event.target.closest('thead th button[command="--sort"]');
          if (btn) handleSort(btn);
        });
      }
    }
  }

  function applyTableFilter() {
    const tbody = document.getElementById("table-body");
    const wrapper = document.getElementById("table-wrapper");
    const emptyState = document.getElementById("table-empty-state");
    const toggle = document.getElementById("table-filter-toggle");
    if (!tbody) return;

    const totalCount = getAllModels().length;
    const isFiltered = state.hiddenModels.size > 0;
    let visibleRows = 0;

    for (const tr of tbody.rows) {
      const shouldHide = state.tableSyncWithFilter && state.hiddenModels.has(tr.dataset.model);
      tr.hidden = shouldHide;
      if (!shouldHide) visibleRows += 1;
    }

    if (wrapper) wrapper.hidden = visibleRows === 0;
    if (emptyState) emptyState.hidden = visibleRows > 0;

    if (toggle) {
      if (!isFiltered) {
        toggle.hidden = true;
      } else {
        toggle.hidden = false;
        const chartVisibleCount = getVisibleModels().length;
        toggle.classList.toggle("active", !state.tableSyncWithFilter);
        toggle.setAttribute("aria-pressed", state.tableSyncWithFilter ? "false" : "true");
        toggle.textContent = state.tableSyncWithFilter
          ? `Filtered (${chartVisibleCount}/${totalCount}) · Show all`
          : `Showing all ${totalCount} · Match charts`;
      }
    }
  }

  function setupModalFallback() {
    const dialog = document.getElementById("task-modal");
    // Mandatory fallback for browsers without <dialog closedby="any"> support (e.g. Safari)
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const isOutside = (e) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = isOutside(e);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && isOutside(e)) dialog.close();
      });
    }
    dialog.addEventListener("close", () => {
      dialog.returnValue = "";
    });
  }

  function openTaskModal(model, taskDef, entry) {
    const dialog = document.getElementById("task-modal");
    const badges = document.getElementById("modal-badges");
    badges.innerHTML = "";
    badges.appendChild(el("span", { class: "modal-chip" }, model.model));
    if (model.think_level) {
      badges.appendChild(el("span", { class: "modal-chip" }, `think: ${model.think_level}`));
    }
    badges.appendChild(el("span", { class: "modal-chip" }, taskDef.category));

    document.getElementById("modal-title").textContent = taskDef.title;
    document.getElementById("modal-subtitle").textContent = taskDef.description;

    const metrics = document.getElementById("modal-metrics");
    metrics.innerHTML = "";
    const grade = entry?.grade || { score: 0, passed_checks: 0, total_checks: 10, checks: [] };
    const metricBoxes = [
      ["Score", `${grade.score.toFixed(1)} / 100 (${grade.passed_checks}/${grade.total_checks})`],
      ["Inference Time", `${(entry?.inference_time_s ?? 0).toFixed(2)}s`],
      ["Decode Speed", `${(entry?.tokens_per_sec ?? 0).toFixed(1)} tok/s`],
      ["Tokens / Stop", `${entry?.eval_count ?? 0} · ${entry?.done_reason || "—"}`],
    ];
    for (const [label, val] of metricBoxes) {
      const box = el("div", { class: "modal-metric-box" });
      box.appendChild(el("span", { class: "modal-metric-label" }, label));
      box.appendChild(el("span", { class: "modal-metric-value" }, val));
      metrics.appendChild(box);
    }

    const checksList = document.getElementById("modal-checks");
    checksList.innerHTML = "";
    for (const chk of grade.checks || []) {
      const li = el("li", { class: `check-item ${chk.passed ? "pass" : "fail"}` });
      li.appendChild(el("span", { class: "check-mark", "aria-hidden": "true" }, chk.passed ? "✓" : "✗"));
      const textCol = el("div");
      textCol.appendChild(el("div", { class: "check-name" }, chk.name));
      textCol.appendChild(el("div", { class: "check-detail" }, chk.detail || ""));
      li.appendChild(textCol);
      checksList.appendChild(li);
    }

    document.getElementById("modal-output").textContent =
      entry?.content || entry?.grade?.extracted || "(empty output)";

    const toolsWrap = document.getElementById("modal-tools-wrap");
    const toolsSummary = document.getElementById("modal-tools-summary");
    const toolsList = document.getElementById("modal-tools");
    if (toolsWrap && toolsList) {
      const trace = Array.isArray(entry?.tool_trace) ? entry.tool_trace : [];
      if (trace.length > 0) {
        toolsWrap.hidden = false;
        toolsWrap.open = false;
        if (toolsSummary) {
          toolsSummary.textContent = `Tool Call Trace (${trace.length} call${trace.length === 1 ? "" : "s"}, ${entry?.turns ?? "?"} turn${entry?.turns === 1 ? "" : "s"})`;
        }
        toolsList.innerHTML = "";
        trace.forEach((step, idx) => {
          const li = el("li", { class: `tool-trace-item ${step.ok === false ? "fail" : "ok"}` });
          const head = el("div", { class: "tool-trace-head" });
          head.appendChild(el("span", { class: "tool-trace-step" }, `#${idx + 1} ${step.tool || "tool"}`));
          head.appendChild(el("span", { class: "tool-trace-status" }, step.ok === false ? "error" : "ok"));
          li.appendChild(head);
          li.appendChild(el("pre", { class: "tool-trace-args" }, JSON.stringify(step.args ?? {})));
          if (step.result_preview) {
            li.appendChild(el("pre", { class: "tool-trace-res" }, String(step.result_preview)));
          }
          toolsList.appendChild(li);
        });
      } else {
        toolsWrap.hidden = true;
        toolsList.innerHTML = "";
      }
    }

    const thinkingWrap = document.getElementById("modal-thinking-wrap");
    const thinkingEl = document.getElementById("modal-thinking");
    if (entry?.thinking) {
      thinkingWrap.hidden = false;
      thinkingWrap.open = false;
      thinkingEl.textContent = entry.thinking;
    } else {
      thinkingWrap.hidden = true;
      thinkingEl.textContent = "";
    }

    document.getElementById("modal-prompt").textContent = taskDef.prompt || "";
    dialog.showModal();
  }

  function renderMeta() {
    const data = state.data;
    const suite = getActiveSuite();
    const models = suite.models || [];
    const tasks = suite.tasks || [];
    const totalChecks = tasks.length * 10;

    const headerSub = document.getElementById("header-subtitle");
    if (headerSub) {
      headerSub.textContent = suite.subtitle || `Deterministic ${tasks.length}-task suite · Intelligence Index vs. Inference Time per Task`;
    }
    const intelMeta = document.getElementById("intel-meta-text");
    if (intelMeta) {
      intelMeta.textContent = `${totalChecks} deterministic checks · Local Ollama · model default sampling`;
    }
    const suiteTasksHeading = document.getElementById("suite-tasks-heading");
    if (suiteTasksHeading) {
      suiteTasksHeading.textContent = `Suite Tasks (${totalChecks} Checks)`;
    }

    const pills = document.getElementById("meta-pills");
    pills.innerHTML = "";

    const firstModel = models[0];
    const hw = firstModel?.hardware || {};
    const uniqueModels = new Set(models.map((m) => m.model)).size;
    const countLabel =
      uniqueModels === models.length
        ? `${models.length} model${models.length === 1 ? "" : "s"}`
        : `${uniqueModels} models · ${models.length} configs`;
    const items = [
      `Suite v${suite.suite_version}`,
      countLabel,
    ];
    if (firstModel?.ollama_version) items.push(`Ollama ${firstModel.ollama_version}`);
    if (hw.memory_gb) items.push(`${hw.memory_gb} GB RAM`);
    if (hw.cores) items.push(`${hw.cores} cores`);

    for (const label of items) {
      pills.appendChild(el("span", { class: "meta-pill" }, label));
    }

    const footerInfo = document.getElementById("footer-info");
    const tempLabel = firstModel?.options?.temperature ?? "default";
    footerInfo.textContent = `Updated ${data.generated_at_utc} · seed=42 · temp=${tempLabel}`;
  }

  function renderSuiteView() {
    const suite = getActiveSuite();
    const hasModels = (suite.models || []).length > 0;
    const emptyState = document.getElementById("empty-state");
    const emptyTitle = document.getElementById("empty-state-title");
    const emptyDesc = document.getElementById("empty-state-desc");
    const emptyCmd = document.getElementById("empty-state-cmd");

    renderSuitePills();
    renderMeta();
    renderScopePills();

    if (!hasModels) {
      emptyState.hidden = false;
      if (emptyTitle) emptyTitle.textContent = `No evaluation runs found for Suite v${suite.suite_version} yet`;
      if (emptyDesc) emptyDesc.textContent = `Run Suite v${suite.suite_version} on an installed Ollama model to populate these charts:`;
      if (emptyCmd) {
        const flag = suite.short_name === "v2" ? " --suite v2" : "";
        emptyCmd.textContent = `python3 evals/runner.py inkling-2-mini:26b-a5b-nvfp4 --think minimal${flag}`;
      }
      for (const id of [
        "intelligence-chart",
        "time-chart",
        "frontier-chart",
        "table-body",
        "model-filter-grid",
      ]) {
        const node = document.getElementById(id);
        if (node) node.innerHTML = "";
      }
      renderTaskOverview();
      document.getElementById("model-filter-panel").hidden = true;
      document.getElementById("hero-charts").hidden = true;
      document.getElementById("secondary-grid").hidden = true;
      document.getElementById("matrix-section").hidden = true;
      return;
    }

    emptyState.hidden = true;
    document.getElementById("model-filter-panel").hidden = false;
    document.getElementById("hero-charts").hidden = false;
    document.getElementById("secondary-grid").hidden = false;
    document.getElementById("matrix-section").hidden = false;

    loadHiddenModels();
    renderModelFilterUI();
    renderCharts();
    renderTaskOverview();
    buildTable();
    applyTableFilter();
  }

  async function loadData() {
    if (window.BENCHMARK_DATA && (window.BENCHMARK_DATA.suites || Array.isArray(window.BENCHMARK_DATA.models))) {
      return window.BENCHMARK_DATA;
    }
    const resp = await fetch("data.json", { cache: "no-store" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    return resp.json();
  }

  async function init() {
    initTheme();
    setupModalFallback();
    try {
      state.data = await loadData();
    } catch (err) {
      document.getElementById("empty-state").hidden = false;
      document.getElementById("model-filter-panel").hidden = true;
      document.getElementById("hero-charts").hidden = true;
      document.getElementById("secondary-grid").hidden = true;
      document.getElementById("matrix-section").hidden = true;
      return;
    }

    const suites = getSuitesMap();
    const anyModels = Object.values(suites).some((s) => (s.models || []).length > 0);
    if (!anyModels) {
      renderSuiteView();
      return;
    }

    state.suiteVersion = state.data.default_suite || state.data.suite_version || Object.keys(suites)[0];
    setupModelFilter();
    renderSuiteView();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
