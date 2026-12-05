/* global document, localStorage, window */
// The smallest main window, 640×480 (half of a 1280-wide screen), in the studio
// fixture. Rem's pane, the project pane, a workflow graph, the board and Settings
// open in turn. None may make the page wider than the window, the top bar's
// buttons stay on screen, and an open side pane lies over the main view with its
// close button on screen instead of squeezing the main view.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const WIDTH = 640;
const HEIGHT = 480;

// The page's sideways overflow, the open side pane and its close button, the main
// view's width, and whether each top bar button can be seen and clicked.
function measure() {
  const root = document.documentElement;
  const visible = el => Boolean(el?.getClientRects().length);
  const box = el => { const b = el.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width }; };
  const clickable = (el) => {
    if (!visible(el)) return false;
    const b = el.getBoundingClientRect();
    if (b.left < -0.5 || b.top < -0.5 || b.right > window.innerWidth + 0.5 || b.bottom > window.innerHeight + 0.5) return false;
    const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    return Boolean(hit && (hit === el || el.contains(hit)));
  };
  const panes = document.querySelector(".studio-panes");
  const open = panes.getAttribute("data-compact-pane") || "";
  const pane = open === "project" ? panes.querySelector(":scope > .studio-sidebar")
    : open === "assistant" ? [...panes.querySelectorAll(".studio-chat, .studio-rem-pane")].find(visible) : null;
  const close = panes.querySelector(":scope > [data-compact-pane-close]");
  const toolbar = [...document.querySelectorAll("[aria-label='Application toolbar'] button")].filter(visible)
    .map(button => ({ name: button.getAttribute("aria-label") || button.getAttribute("title") || button.textContent.trim(), clickable: clickable(button) }));
  // What sticks out past the window's right edge, to name it when the page is too wide.
  const wide = [...document.querySelectorAll("body *")].filter(el => visible(el) && el.getBoundingClientRect().right > window.innerWidth + 1)
    .slice(0, 6).map(el => `${el.tagName.toLowerCase()}.${String(el.className?.baseVal ?? el.className).slice(0, 60)} to ${Math.round(el.getBoundingClientRect().right)} px`);
  return {
    scrollWidth: root.scrollWidth, clientWidth: root.clientWidth, open,
    pane: pane ? box(pane) : null, main: box(panes.querySelector(":scope > section")),
    close: close ? { label: close.getAttribute("aria-label"), clickable: clickable(close) } : null,
    threadsShown: [...document.querySelectorAll(".studio-chat, .studio-rem-pane")].some(visible),
    toolbar, wide,
  };
}

module.exports = async function exerciseCompactWindow({ windowRef, evaluate, waitFor, wait, screenshots = "" }) {
  windowRef.setContentSize(WIDTH, HEIGHT);
  await waitFor(() => evaluate(size => window.innerWidth === size.width && window.innerHeight === size.height, { width: WIDTH, height: HEIGHT }), 25, "a 640×480 window");
  const click = selector => evaluate(value => { const el = document.querySelector(value); if (!el) throw new Error(`Missing ${value}`); el.click(); }, selector);
  const openPane = () => evaluate(() => document.querySelector(".studio-panes").getAttribute("data-compact-pane") || "");
  const steps = [];

  async function check(step, pane = "", { swapped = false } = {}) {
    await wait(250);
    const layout = await evaluate(measure);
    if (screenshots) fs.writeFileSync(path.join(screenshots, `compact-${step.replace(/[^a-z]+/gi, "-").replace(/^-|-$/g, "").toLowerCase()}.png`), (await windowRef.webContents.capturePage()).toPNG());
    const where = `with ${step} open at ${WIDTH}×${HEIGHT}`;
    assert.ok(layout.scrollWidth <= layout.clientWidth, `the page is ${layout.scrollWidth} px wide in a ${layout.clientWidth} px window ${where}: ${layout.wide.join("; ")}`);
    assert.ok(layout.toolbar.length >= 8, `the top bar shows its menus and buttons ${where}`);
    for (const button of layout.toolbar) assert.ok(button.clickable, `the top bar's ${button.name} button is on screen and not covered ${where}`);
    // The main view keeps the window's width, less the activity rail, whatever pane is open.
    const [mainLeft, mainRight] = swapped ? [0, WIDTH - 41] : [41, WIDTH];
    assert.ok(layout.main.left <= mainLeft + 1 && layout.main.right >= mainRight - 1, `the main view spans ${Math.round(layout.main.left)}-${Math.round(layout.main.right)} px ${where}`);
    assert.equal(layout.open, pane, `the open side pane ${where}`);
    if (pane) {
      assert.ok(layout.pane, `the ${pane} pane shows ${where}`);
      assert.ok(layout.pane.left >= -0.5 && layout.pane.right <= WIDTH + 0.5, `the ${pane} pane (${Math.round(layout.pane.left)}-${Math.round(layout.pane.right)} px) fits the window ${where}`);
      assert.ok(layout.pane.width >= 240, `the ${pane} pane is ${Math.round(layout.pane.width)} px wide, enough to use, ${where}`);
      assert.ok(layout.close?.clickable, `the ${pane} pane's close button is on screen ${where}`);
      // One side pane at a time: Rem's pane hides while the project pane is open.
      if (pane === "project") assert.equal(layout.threadsShown, false, `Rem's pane is closed ${where}`);
    } else {
      assert.equal(layout.close, null, `no close button without an open pane ${where}`);
    }
    steps.push(step);
    return layout;
  }

  // Rem's pane from View > Rem, then closed with its close button.
  await check("nothing");
  await click("[aria-label='Application toolbar'] [data-menu-trigger='View']");
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='menu'] [role='menuitem']")].some(item => item.querySelector(".flex-1")?.textContent === "Rem")), 25, "the View menu");
  await evaluate(() => [...document.querySelectorAll("[role='menu'] [role='menuitem']")].find(item => item.querySelector(".flex-1")?.textContent === "Rem").click());
  await waitFor(async () => (await openPane()) === "assistant", 25, "Rem's pane");
  const rem = await check("Rem's pane", "assistant");
  assert.equal(rem.close.label, "Close Rem pane");
  await click(".studio-panes > [data-compact-pane-close]");
  await waitFor(async () => (await openPane()) === "", 25, "Rem's pane closes");

  // The project pane from the activity rail.
  await click(".studio-sidebar #sidebar-tab-workflows");
  await waitFor(async () => (await openPane()) === "project", 25, "the project pane");
  const project = await check("the project pane", "project");
  assert.equal(project.close.label, "Close project pane");

  // A workflow graph, chosen in the project pane, which then gives the main view back.
  await waitFor(() => evaluate(() => [...document.querySelectorAll("#sidebar-panel-workflows [role='button']")].some(row => row.textContent.includes("Demo workflow"))), 25, "Demo workflow row");
  await evaluate(() => [...document.querySelectorAll("#sidebar-panel-workflows [role='button']")].find(row => row.textContent.includes("Demo workflow")).click());
  await waitFor(async () => (await openPane()) === "" && await evaluate(() => Boolean(document.querySelector("[aria-label='Demo workflow graph']")?.getClientRects().length)), 25, "the workflow graph");
  await check("a workflow graph");

  // The board from the activity rail.
  await click(".studio-sidebar #sidebar-tab-kanban");
  await waitFor(() => evaluate(() => Boolean(document.querySelector(".oh-board-wrap")?.getClientRects().length)), 25, "the board");
  await check("the board");

  // Settings, closed with its own button.
  await click("button[aria-label='Open settings']");
  await waitFor(() => evaluate(() => Boolean(document.querySelector("button[aria-label='Close settings']")?.getClientRects().length)), 25, "Settings");
  await check("Settings");
  const settingsClose = await evaluate(() => {
    const button = document.querySelector("button[aria-label='Close settings']");
    const b = button.getBoundingClientRect();
    const hit = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
    return b.left >= 0 && b.top >= 0 && b.right <= window.innerWidth && b.bottom <= window.innerHeight && Boolean(hit && button.contains(hit));
  });
  assert.ok(settingsClose, `Settings' close button is on screen at ${WIDTH}×${HEIGHT}`);
  await click("button[aria-label='Close settings']");
  await waitFor(() => evaluate(() => !document.querySelector("button[aria-label='Close settings']")), 25, "Settings closes");

  // Settings > Layout can swap the panes' sides: each still lies inside the window,
  // on its own side, with the close button beside it.
  await evaluate(() => {
    const settings = JSON.parse(localStorage.getItem("raticode.settings.v1") || "{}");
    localStorage.setItem("raticode.settings.v1", JSON.stringify({ ...settings, layout: { ...settings.layout, projectPaneSide: "right", assistantPaneSide: "left" } }));
  });
  await windowRef.reload();
  await waitFor(() => evaluate(() => document.querySelector(".studio-panes")?.getAttribute("data-project-side") === "right"), 25, "panes on swapped sides");
  await click(".studio-sidebar #sidebar-tab-workflows");
  await waitFor(async () => (await openPane()) === "project", 25, "the project pane on the right");
  const right = await check("the project pane on the right", "project", { swapped: true });
  assert.ok(right.pane.right >= WIDTH - 1, "the project pane sits on the right edge");
  await click(".studio-panes > [data-compact-pane-close]");
  await waitFor(async () => (await openPane()) === "", 25, "the project pane closes");
  await click("[aria-label='Application toolbar'] [data-menu-trigger='View']");
  await waitFor(() => evaluate(() => [...document.querySelectorAll("[role='menu'] [role='menuitem']")].some(item => item.querySelector(".flex-1")?.textContent === "Rem")), 25, "the View menu");
  await evaluate(() => [...document.querySelectorAll("[role='menu'] [role='menuitem']")].find(item => item.querySelector(".flex-1")?.textContent === "Rem").click());
  await waitFor(async () => (await openPane()) === "assistant", 25, "Rem's pane on the left");
  const left = await check("Rem's pane on the left", "assistant", { swapped: true });
  assert.ok(left.pane.left <= 1, "Rem's pane sits on the left edge");
  return steps;
};
