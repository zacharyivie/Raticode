// The studio window's right-click menu: spelling fixes and editing in text
// fields, Copy on selected text such as a Rem reply, and a link's actions.
// Views with menus of their own (file tree, editor tabs, terminal, graph,
// source control, thread list, Monaco) cancel the right-click, so Electron
// never asks for this menu there. main.js pops up what this returns.

const MAX_SPELLING_SUGGESTIONS = 5;

// The misspelled word's suggestions and Add to dictionary; the integrated
// browser's menu (browser-context-menu.cjs) uses the same items.
function spellingItems(params, { replaceMisspelling, addToDictionary }) {
  if (!params?.misspelledWord) return [];
  const suggestions = (params.dictionarySuggestions || []).slice(0, MAX_SPELLING_SUGGESTIONS);
  return [
    ...suggestions.map((suggestion) => ({ label: suggestion, click: () => replaceMisspelling(suggestion) })),
    ...(suggestions.length ? [] : [{ label: "No spelling suggestions", enabled: false }]),
    { label: "Add to dictionary", click: () => addToDictionary(params.misspelledWord) },
  ];
}

// actions: replaceMisspelling(word), addToDictionary(word), openLink(url) and
// copyText(text). Building the menu calls none of them; its items do when clicked.
function studioContextMenuTemplate(params, actions = {}) {
  if (!params) return [];
  const noop = () => {};
  const { replaceMisspelling = noop, addToDictionary = noop, openLink = noop, copyText = noop } = actions;
  const flags = params.editFlags || {};
  const groups = [spellingItems(params, { replaceMisspelling, addToDictionary })];
  const link = typeof params.linkURL === "string" && /^https?:/i.test(params.linkURL) ? params.linkURL : "";
  if (link) {
    groups.push([
      { label: "Open link in new tab", click: () => openLink(link) },
      { label: "Copy link address", click: () => copyText(link) },
    ]);
  }
  if (params.isEditable) {
    groups.push(
      [
        { role: "undo", label: "Undo", enabled: Boolean(flags.canUndo) },
        { role: "redo", label: "Redo", enabled: Boolean(flags.canRedo) },
      ],
      [
        { role: "cut", label: "Cut", enabled: Boolean(flags.canCut) },
        { role: "copy", label: "Copy", enabled: Boolean(flags.canCopy) },
        { role: "paste", label: "Paste", enabled: Boolean(flags.canPaste) },
        { role: "selectAll", label: "Select all", enabled: Boolean(flags.canSelectAll) },
      ],
    );
  } else if (String(params.selectionText || "").trim()) {
    groups.push([{ role: "copy", label: "Copy" }]);
  }
  const template = [];
  for (const group of groups.filter((items) => items.length)) {
    if (template.length) template.push({ type: "separator" });
    template.push(...group);
  }
  return template;
}

module.exports = { studioContextMenuTemplate, spellingItems, MAX_SPELLING_SUGGESTIONS };
