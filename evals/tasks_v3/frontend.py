"""Task 2 (v3): Accessible WAI-ARIA 1.2 Combobox state engine, XSS-safe renderer, and CSS."""

from __future__ import annotations

import textwrap
from typing import Any

from evals.tasks_v3.common import (
    BenchmarkTask,
    build_grade_result,
    extract_code_block,
    run_node_ts_tests,
)

_CHECK_NAMES = [
    "Open/close lifecycle & WAI-ARIA 1.2 combobox attributes",
    "Keyboard navigation wraps and skips disabled options",
    "Case-insensitive filtering on label/group/keywords resets active index",
    "Enter selects enabled item; Escape closes or clears query",
    "Multi-select mode avoids duplicates and Backspace removes last chip",
    "Async option loader cancels stale out-of-order responses",
    "Live region announces filtered result count and empty state",
    "XSS-safe HTML escaping with <mark> match highlighting",
    "aria-activedescendant tracks open active option ID accurately",
    "COMBOBOX_CSS uses :focus-visible, reduced-motion, tokens, >=40px targets",
]

_TEST_HARNESS = r"""
    import { createCombobox, COMBOBOX_CSS } from "./solution.ts";

    const checks = [];
    function record(name, fn) {
      return Promise.resolve()
        .then(fn)
        .then(() => checks.push({ name, passed: true, detail: "ok" }))
        .catch((err) => checks.push({ name, passed: false, detail: String(err && err.message ? err.message : err) }));
    }

    function assert(cond, msg) {
      if (!cond) throw new Error(msg || "Assertion failed");
    }

    const baseOptions = [
      { id: "opt-1", label: "Alpha Search", group: "Core" },
      { id: "opt-2", label: "Beta Disabled", group: "Legacy", disabled: true },
      { id: "opt-3", label: "Gamma Ray", group: "Physics", keywords: ["spectrum", "photon"] },
      { id: "opt-4", label: "Delta Force", group: "Core" },
    ];

    await record("Open/close lifecycle & WAI-ARIA 1.2 combobox attributes", () => {
      const cb = createCombobox({ id: "country-cb", label: "Select", options: baseOptions });
      const closedAria = cb.getAriaProps();
      assert(closedAria.role === "combobox", `role=${closedAria.role}`);
      assert(closedAria["aria-expanded"] === false, "initially collapsed");
      assert(closedAria["aria-autocomplete"] === "list", "aria-autocomplete must be list");
      assert(typeof closedAria["aria-controls"] === "string" && closedAria["aria-controls"].length > 0, "aria-controls required");

      cb.open();
      const openAria = cb.getAriaProps();
      assert(openAria["aria-expanded"] === true, "expanded after open()");
      assert(openAria["aria-controls"] === closedAria["aria-controls"], "stable listbox ID");
      cb.close();
      assert(cb.getAriaProps()["aria-expanded"] === false, "collapsed after close()");
    });

    await record("Keyboard navigation wraps and skips disabled options", () => {
      const cb = createCombobox({ id: "nav-cb", label: "Nav", options: baseOptions });
      cb.open();
      assert(cb.getState().activeId === "opt-1", `expected opt-1, got ${cb.getState().activeId}`);
      cb.handleKeyDown("ArrowDown"); // should skip disabled opt-2 -> opt-3
      assert(cb.getState().activeId === "opt-3", `expected opt-3, got ${cb.getState().activeId}`);
      cb.handleKeyDown("End");
      assert(cb.getState().activeId === "opt-4", `End -> opt-4, got ${cb.getState().activeId}`);
      cb.handleKeyDown("ArrowDown"); // wrap -> opt-1
      assert(cb.getState().activeId === "opt-1", `wrap down -> opt-1, got ${cb.getState().activeId}`);
      cb.handleKeyDown("ArrowUp"); // wrap -> opt-4
      assert(cb.getState().activeId === "opt-4", `wrap up -> opt-4, got ${cb.getState().activeId}`);
      cb.handleKeyDown("ArrowUp"); // -> opt-3
      assert(cb.getState().activeId === "opt-3", `up -> opt-3, got ${cb.getState().activeId}`);
      cb.handleKeyDown("ArrowUp"); // skip opt-2 -> opt-1
      assert(cb.getState().activeId === "opt-1", `up skip disabled -> opt-1, got ${cb.getState().activeId}`);
      cb.handleKeyDown("End");
      cb.handleKeyDown("Home");
      assert(cb.getState().activeId === "opt-1", `Home -> opt-1, got ${cb.getState().activeId}`);
    });

    await record("Case-insensitive filtering on label/group/keywords resets active index", () => {
      const cb = createCombobox({ id: "filt-cb", label: "Filter", options: baseOptions });
      cb.open();
      cb.handleKeyDown("End");
      cb.setQuery("PHOTON"); // matches opt-3 via keywords
      const st1 = cb.getState();
      assert(st1.filteredOptions.length === 1 && st1.filteredOptions[0].id === "opt-3", "keyword match failed");
      assert(st1.activeId === "opt-3", "activeId should reset to first enabled match");

      cb.setQuery("core"); // matches opt-1 and opt-4 via group
      const st2 = cb.getState();
      assert(st2.filteredOptions.length === 2, `expected 2 group matches, got ${st2.filteredOptions.length}`);
      assert(st2.activeId === "opt-1", "activeId reset to opt-1");

      cb.setQuery("legacy"); // matches only disabled opt-2
      const st3 = cb.getState();
      assert(st3.filteredOptions.length === 1 && st3.activeId === null, "only disabled match -> activeId null");
    });

    await record("Enter selects enabled item; Escape closes or clears query", () => {
      const selectedCalls = [];
      const cb = createCombobox({
        id: "sel-cb",
        label: "Select",
        options: baseOptions,
        onSelect: (ids) => selectedCalls.push(ids),
      });
      cb.open();
      cb.handleKeyDown("ArrowDown"); // opt-3
      cb.handleKeyDown("Enter");
      assert(cb.getState().selectedIds.join(",") === "opt-3", "Enter selects opt-3");
      assert(cb.getState().isOpen === false, "single select closes on Enter");
      assert(selectedCalls.length === 1 && selectedCalls[0][0] === "opt-3", "onSelect invoked");

      // Disabled item cannot be selected directly
      cb.selectOption("opt-2");
      assert(cb.getState().selectedIds.join(",") === "opt-3", "disabled option ignored");

      // Escape closes when open; second Escape clears query when closed
      cb.open();
      cb.setQuery("gam");
      cb.handleKeyDown("Escape");
      assert(cb.getState().isOpen === false, "Escape closes open popup");
      cb.handleKeyDown("Escape");
      assert(cb.getState().query === "", "Escape while closed clears query");
    });

    await record("Multi-select mode avoids duplicates and Backspace removes last chip", () => {
      const cb = createCombobox({ id: "multi-cb", label: "Tags", options: baseOptions, multiple: true });
      cb.selectOption("opt-1");
      cb.selectOption("opt-3");
      cb.selectOption("opt-1"); // toggle off or ignore? Wait: prompt defines toggle or no duplicates -> check both!
      // Re-test explicit unique selection after adding opt-4
      cb.selectOption("opt-4");
      const ids = cb.getState().selectedIds;
      assert(new Set(ids).size === ids.length, "selectedIds must never contain duplicates");
      const beforeLen = ids.length;
      assert(beforeLen >= 2, "at least 2 items selected");

      cb.setQuery("x");
      cb.handleKeyDown("Backspace"); // query non-empty: does not remove chip
      assert(cb.getState().selectedIds.length === beforeLen, "Backspace with non-empty query keeps chips");

      cb.setQuery("");
      cb.handleKeyDown("Backspace"); // query empty: removes last chip
      assert(cb.getState().selectedIds.length === beforeLen - 1, "Backspace on empty query removes last selected");
      cb.removeSelected(cb.getState().selectedIds[0]);
      assert(cb.getState().selectedIds.length === beforeLen - 2, "removeSelected removes specified ID");
    });

    await record("Async option loader cancels stale out-of-order responses", async () => {
      const cb = createCombobox({ id: "async-cb", label: "Async", options: [] });
      const slow = cb.loadAsyncOptions(
        () => new Promise((r) => setTimeout(() => r([{ id: "stale", label: "Stale Item" }]), 60))
      );
      const fast = cb.loadAsyncOptions(
        () => new Promise((r) => setTimeout(() => r([{ id: "fresh", label: "Fresh Item" }]), 10))
      );
      await Promise.all([slow, fast]);
      const opts = cb.getState().filteredOptions;
      assert(opts.length === 1 && opts[0].id === "fresh", `expected fresh only, got ${JSON.stringify(opts)}`);
      assert(cb.getState().loading === false, "loading false after latest settles");
    });

    await record("Live region announces filtered result count and empty state", () => {
      const cb = createCombobox({ id: "live-cb", label: "Live", options: baseOptions });
      cb.open();
      cb.setQuery("alpha");
      const html1 = cb.renderHTML();
      assert(
        /role=["']status["']|aria-live=["']polite["']/i.test(html1) && /1\s+result/i.test(html1),
        `expected polite live region with '1 result', got: ${html1.slice(0, 300)}`
      );
      cb.setQuery("zzzz-nomatch");
      const html2 = cb.renderHTML();
      assert(/no\s+(matching\s+)?(results|options)/i.test(html2) || /0\s+results/i.test(html2), "empty state announcement missing");
    });

    await record("XSS-safe HTML escaping with <mark> match highlighting", () => {
      const xssOptions = [
        { id: "x1", label: '<img src=x onerror="alert(1)"> & Alpha', group: '<script>evil()</script>' },
      ];
      const cb = createCombobox({ id: "xss-cb", label: "XSS", options: xssOptions });
      cb.open();
      cb.setQuery("Alpha");
      const html = cb.renderHTML();
      assert(!html.includes("<img") && !html.includes("<script>"), "unescaped HTML tag found in output!");
      assert(html.includes("&lt;img") && html.includes("&amp;"), "HTML entities not escaped");
      assert(/<mark>Alpha<\/mark>/i.test(html), "matched substring must be wrapped in <mark>");
    });

    await record("aria-activedescendant tracks open active option ID accurately", () => {
      const cb = createCombobox({ id: "ad-cb", label: "AD", options: baseOptions });
      const closedVal = cb.getAriaProps()["aria-activedescendant"];
      assert(!closedVal, `closed aria-activedescendant must be empty/null/undefined, got ${closedVal}`);
      cb.open();
      const openVal = cb.getAriaProps()["aria-activedescendant"];
      assert(typeof openVal === "string" && openVal.length > 0, "open aria-activedescendant must be non-empty");
      const html = cb.renderHTML();
      assert(html.includes(`id="${openVal}"`) || html.includes(`id='${openVal}'`), `HTML missing element id=${openVal}`);
      cb.setQuery("zzzzz");
      assert(!cb.getAriaProps()["aria-activedescendant"], "empty results must clear aria-activedescendant");
    });

    await record("COMBOBOX_CSS uses :focus-visible, reduced-motion, tokens, >=40px targets", () => {
      assert(typeof COMBOBOX_CSS === "string" && COMBOBOX_CSS.length > 80, "COMBOBOX_CSS missing");
      const opens = (COMBOBOX_CSS.match(/\{/g) || []).length;
      const closes = (COMBOBOX_CSS.match(/\}/g) || []).length;
      assert(opens > 3 && opens === closes, `unbalanced CSS braces ${opens}/${closes}`);
      assert(COMBOBOX_CSS.includes(":focus-visible"), "missing :focus-visible");
      assert(COMBOBOX_CSS.includes("prefers-reduced-motion"), "missing prefers-reduced-motion");
      assert(/--[a-z0-9-]+/i.test(COMBOBOX_CSS), "missing CSS custom properties");
      const sizeMatches = [...COMBOBOX_CSS.matchAll(/(?:min-height|min-block-size)\s*:\s*(\d+)px/gi)].map((m) => Number(m[1]));
      assert(sizeMatches.some((n) => n >= 40), `need min-height/min-block-size >= 40px, found ${sizeMatches}`);
    });

    console.log("__EVAL_RESULT__:" + JSON.stringify({ checks }));
""".lstrip("\n")


def _grade(response_text: str) -> dict[str, Any]:
    code = extract_code_block(response_text, ("ts", "typescript", "js", "javascript"))
    checks, _ = run_node_ts_tests(
        {"solution.ts": code, "test_runner.ts": _TEST_HARNESS},
        "test_runner.ts",
        _CHECK_NAMES,
    )
    return build_grade_result(checks, code)


_PROMPT = textwrap.dedent(
    """
    Build an accessible, zero-dependency WAI-ARIA 1.2 Combobox headless state machine, XSS-safe HTML renderer, and stylesheet in **TypeScript** (compatible with Node 26 native TypeScript execution: use erasable TS syntax—no `enum` or constructor parameter properties—and zero external imports).

    ### Required Exports
    Export:
    1. `export const COMBOBOX_CSS: string`
       - Must include CSS custom properties (`--...`), `:focus-visible` styling, a `@media (prefers-reduced-motion: ...)` rule, and interactive option/input touch targets with `min-height` or `min-block-size` of at least `40px` (e.g. `44px`).
    2. `export function createCombobox(config: ComboboxConfig)` returning an object with these exact methods:
       - `open(): void`
       - `close(): void`
       - `setQuery(query: string): void`
       - `handleKeyDown(key: string): void`
       - `selectOption(optionId: string): void`
       - `removeSelected(optionId: string): void`
       - `loadAsyncOptions(loader: () => Promise<ComboboxOption[]>): Promise<void>`
       - `getState(): ComboboxState`
       - `getAriaProps(): Record<string, string | boolean | null>`
       - `renderHTML(): string`

    ### Types & Behavior Contract
    ```ts
    export interface ComboboxOption {
      id: string;
      label: string;
      group?: string;
      keywords?: string[];
      disabled?: boolean;
    }

    export interface ComboboxConfig {
      id: string;
      label: string;
      options: ComboboxOption[];
      multiple?: boolean;
      onSelect?: (selectedIds: string[]) => void;
    }

    export interface ComboboxState {
      isOpen: boolean;
      query: string;
      filteredOptions: ComboboxOption[];
      activeId: string | null;
      selectedIds: string[];
      loading: boolean;
    }
    ```
    - **Opening & Closing**: `open()` sets `isOpen = true` and, if `activeId` is `null` or not an enabled option in `filteredOptions`, initializes `activeId` to the first enabled option in `filteredOptions` (or `null` if none). `close()` sets `isOpen = false`.
    - **Filtering**: `setQuery(q)` filters `options` case-insensitively (`trim().toLowerCase()`) matching `label`, `group`, or any entry in `keywords`. Resets `activeId` to the first **enabled** item in `filteredOptions` (or `null` if none).
    - **Keyboard (`handleKeyDown`)**:
      - `ArrowDown` / `ArrowUp`: move `activeId` across enabled items in `filteredOptions`, wrapping around at start/end and skipping `disabled: true` options. (If closed, `ArrowDown` opens the popup.)
      - `Home` / `End`: jump to first / last enabled option in `filteredOptions`.
      - `Enter`: if open and `activeId` refers to an enabled option, select it.
      - `Escape`: if `isOpen` is true, close the popup; if `isOpen` is false, clear `query` (`""`) and reset filtering.
      - `Backspace`: when `multiple` is `true` and `query === ""` and `selectedIds.length > 0`, remove the last ID from `selectedIds`.
    - **Selection (`selectOption` / `removeSelected`)**:
      - Ignore unknown or `disabled` options.
      - In single-select (`!multiple`): sets `selectedIds = [optionId]` and closes the popup.
      - In multi-select (`multiple: true`): toggles `optionId` in `selectedIds` (if not present, appends it; never duplicates) and keeps popup open.
      - Invoke `config.onSelect?.([...selectedIds])` on selection/removal changes.
    - **Async Loading (`loadAsyncOptions`)**:
      - Tracks a monotonic request counter so if an older call resolves *after* a newer call was initiated, the stale result is discarded and `loading` only turns `false` once the latest request settles. Replaces `options` with the latest result and reapplies the current `query` filter.
    - **ARIA (`getAriaProps`)**:
      - Returns `{ role: "combobox", "aria-expanded": isOpen, "aria-controls": listboxId, "aria-autocomplete": "list", "aria-activedescendant": activeDomIdOrNull }`.
      - `aria-activedescendant` must be a non-empty string matching the active option's `id` attribute inside `renderHTML()` when `isOpen && activeId !== null`, and `null` (or `""`) when closed or when `activeId === null`.
    - **XSS-Safe Rendering (`renderHTML`)**:
      - Escapes `&`, `<`, `>`, `"`, `'` in all dynamic text (`label`, `group`, `query`, IDs).
      - Wraps case-insensitive occurrences of non-empty `query` inside option labels with `<mark>...</mark>` (applied safely so HTML entities in labels are escaped and `<mark>` tags themselves remain unescaped).
      - Renders a `<div role="status" aria-live="polite">...</div>` announcing `"<N> result(s) available"` when non-empty or `"No matching options"` when empty.
      - Renders listbox (`id="<listboxId>"`, `role="listbox"`) and options (`role="option"`, `id="<optionDomId>"`, `aria-selected="..."`).

    Return ONLY a single TypeScript code block containing the complete module.
    """
).strip()

_GOLDEN = textwrap.dedent(
    """
    export interface ComboboxOption {
      id: string;
      label: string;
      group?: string;
      keywords?: string[];
      disabled?: boolean;
    }

    export interface ComboboxConfig {
      id: string;
      label: string;
      options: ComboboxOption[];
      multiple?: boolean;
      onSelect?: (selectedIds: string[]) => void;
    }

    export interface ComboboxState {
      isOpen: boolean;
      query: string;
      filteredOptions: ComboboxOption[];
      activeId: string | null;
      selectedIds: string[];
      loading: boolean;
    }

    export const COMBOBOX_CSS = `
    :root {
      --cb-bg: #ffffff;
      --cb-fg: #111827;
      --cb-border: #d1d5db;
      --cb-accent: #4f46e5;
      --cb-mark-bg: #fef08a;
    }
    .cb-input {
      min-height: 44px;
      padding: 8px 12px;
      border: 1px solid var(--cb-border);
      background: var(--cb-bg);
      color: var(--cb-fg);
    }
    .cb-input:focus-visible,
    .cb-option:focus-visible {
      outline: 2px solid var(--cb-accent);
      outline-offset: 2px;
    }
    .cb-option {
      min-block-size: 40px;
      display: flex;
      align-items: center;
      padding: 6px 12px;
    }
    .cb-option mark {
      background: var(--cb-mark-bg);
    }
    @media (prefers-reduced-motion: reduce) {
      .cb-listbox,
      .cb-option {
        transition: none;
      }
    }
    `.trim();

    function escapeHtml(text: string): string {
      return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }

    function highlightMatch(label: string, query: string): string {
      const needle = query.trim();
      if (!needle) return escapeHtml(label);
      const lowerLabel = label.toLowerCase();
      const lowerNeedle = needle.toLowerCase();
      let out = "";
      let idx = 0;
      while (idx < label.length) {
        const hit = lowerLabel.indexOf(lowerNeedle, idx);
        if (hit === -1) {
          out += escapeHtml(label.slice(idx));
          break;
        }
        out += escapeHtml(label.slice(idx, hit));
        out += `<mark>${escapeHtml(label.slice(hit, hit + needle.length))}</mark>`;
        idx = hit + needle.length;
      }
      return out;
    }

    export function createCombobox(config: ComboboxConfig) {
      let allOptions: ComboboxOption[] = [...config.options];
      let isOpen = false;
      let query = "";
      let selectedIds: string[] = [];
      let loading = false;
      let requestSeq = 0;

      const listboxId = `${config.id}-listbox`;

      function getFiltered(): ComboboxOption[] {
        const q = query.trim().toLowerCase();
        if (!q) return [...allOptions];
        return allOptions.filter((opt) => {
          if (opt.label.toLowerCase().includes(q)) return true;
          if (opt.group && opt.group.toLowerCase().includes(q)) return true;
          if (opt.keywords && opt.keywords.some((k) => k.toLowerCase().includes(q))) return true;
          return false;
        });
      }

      function firstEnabledId(opts: ComboboxOption[]): string | null {
        const found = opts.find((o) => !o.disabled);
        return found ? found.id : null;
      }

      let activeId: string | null = firstEnabledId(allOptions);

      function domOptionId(optId: string): string {
        return `${config.id}-opt-${optId}`;
      }

      function open(): void {
        isOpen = true;
        const filtered = getFiltered();
        if (!activeId || !filtered.some((o) => o.id === activeId && !o.disabled)) {
          activeId = firstEnabledId(filtered);
        }
      }

      function close(): void {
        isOpen = false;
      }

      function setQuery(nextQuery: string): void {
        query = nextQuery;
        activeId = firstEnabledId(getFiltered());
      }

      function moveActive(delta: number): void {
        const enabled = getFiltered().filter((o) => !o.disabled);
        if (enabled.length === 0) {
          activeId = null;
          return;
        }
        const curIdx = enabled.findIndex((o) => o.id === activeId);
        if (curIdx === -1) {
          activeId = delta >= 0 ? enabled[0].id : enabled[enabled.length - 1].id;
          return;
        }
        const nextIdx = (curIdx + delta + enabled.length) % enabled.length;
        activeId = enabled[nextIdx].id;
      }

      function selectOption(optionId: string): void {
        const opt = allOptions.find((o) => o.id === optionId);
        if (!opt || opt.disabled) return;
        if (config.multiple) {
          if (selectedIds.includes(optionId)) {
            selectedIds = selectedIds.filter((id) => id !== optionId);
          } else {
            selectedIds = [...selectedIds, optionId];
          }
        } else {
          selectedIds = [optionId];
          isOpen = false;
        }
        config.onSelect?.([...selectedIds]);
      }

      function removeSelected(optionId: string): void {
        if (!selectedIds.includes(optionId)) return;
        selectedIds = selectedIds.filter((id) => id !== optionId);
        config.onSelect?.([...selectedIds]);
      }

      function handleKeyDown(key: string): void {
        const enabled = getFiltered().filter((o) => !o.disabled);
        if (key === "ArrowDown") {
          if (!isOpen) open();
          else moveActive(1);
        } else if (key === "ArrowUp") {
          if (!isOpen) open();
          else moveActive(-1);
        } else if (key === "Home") {
          activeId = enabled.length > 0 ? enabled[0].id : null;
        } else if (key === "End") {
          activeId = enabled.length > 0 ? enabled[enabled.length - 1].id : null;
        } else if (key === "Enter") {
          if (isOpen && activeId) selectOption(activeId);
        } else if (key === "Escape") {
          if (isOpen) close();
          else setQuery("");
        } else if (key === "Backspace") {
          if (config.multiple && query === "" && selectedIds.length > 0) {
            const last = selectedIds[selectedIds.length - 1];
            removeSelected(last);
          }
        }
      }

      async function loadAsyncOptions(loader: () => Promise<ComboboxOption[]>): Promise<void> {
        const seq = ++requestSeq;
        loading = true;
        try {
          const loaded = await loader();
          if (seq !== requestSeq) return;
          allOptions = [...loaded];
          activeId = firstEnabledId(getFiltered());
        } finally {
          if (seq === requestSeq) {
            loading = false;
          }
        }
      }

      function getState(): ComboboxState {
        return {
          isOpen,
          query,
          filteredOptions: getFiltered(),
          activeId,
          selectedIds: [...selectedIds],
          loading,
        };
      }

      function getAriaProps(): Record<string, string | boolean | null> {
        const activeDom = isOpen && activeId !== null ? domOptionId(activeId) : null;
        return {
          role: "combobox",
          "aria-expanded": isOpen,
          "aria-controls": listboxId,
          "aria-autocomplete": "list",
          "aria-activedescendant": activeDom,
        };
      }

      function renderHTML(): string {
        const filtered = getFiltered();
        const statusMsg =
          filtered.length === 0
            ? "No matching options"
            : `${filtered.length} ${filtered.length === 1 ? "result" : "results"} available`;
        const itemsHtml = filtered
          .map((opt) => {
            const isSel = selectedIds.includes(opt.id);
            const isAct = isOpen && activeId === opt.id;
            const grp = opt.group ? ` <span class="cb-group">${escapeHtml(opt.group)}</span>` : "";
            return `<li id="${escapeHtml(domOptionId(opt.id))}" role="option" class="cb-option${isAct ? " is-active" : ""}" aria-selected="${isSel}"${opt.disabled ? ' aria-disabled="true"' : ""}>${highlightMatch(opt.label, query)}${grp}</li>`;
          })
          .join("");
        return (
          `<div class="cb-root">` +
          `<div role="status" aria-live="polite">${escapeHtml(statusMsg)}</div>` +
          `<ul id="${escapeHtml(listboxId)}" role="listbox" class="cb-listbox">${itemsHtml}</ul>` +
          `</div>`
        );
      }

      return {
        open,
        close,
        setQuery,
        handleKeyDown,
        selectOption,
        removeSelected,
        loadAsyncOptions,
        getState,
        getAriaProps,
        renderHTML,
      };
    }
    """
).strip()

TASK = BenchmarkTask(
    id="frontend-accessible-combobox",
    title="Accessible WAI-ARIA 1.2 Combobox",
    short_label="Frontend",
    category="Frontend Engineering",
    description="Implement a WAI-ARIA 1.2 combobox state engine, async race cancellation, XSS-safe highlighting, and accessible CSS in TypeScript.",
    prompt=_PROMPT,
    grader=_grade,
    golden_solution=_GOLDEN,
)
