// "Stage this change" in an Unstaged diff and "Unstage this change" in a Staged one:
// a button in the changed editor's glyph margin at the first line of each changed
// block, and an item in its context menu while the cursor is in one. Blocks are the
// baseline's hunks, read from Git's own diff, so their lines are the changed side's.

export function gitChangeLabel(action) {
  return action === "unstage" ? "Unstage this change" : "Stage this change";
}

// The changed block covering a line. A block that only deletes lines has no lines of its
// own and is marked on the line before the deletion, as Git numbers it.
export function gitChangeAtLine(hunks, line) {
  if (!Number.isInteger(line)) return null;
  return (hunks ?? []).find(hunk => line >= hunk.startLine && line <= hunk.endLine) ?? null;
}

// Returns { update(hunks), dispose() }; update([]) removes the buttons and menu item.
// run(line) gets the first line of the chosen block; onCursorChange(block) gets the
// block under the cursor, or null.
export function installGitChangeActions(monaco, editor, { action, run, onCursorChange }) {
  const label = gitChangeLabel(action);
  let hunks = [];
  let decorations = [];
  const atCursor = () => gitChangeAtLine(hunks, editor.getPosition?.()?.lineNumber);
  // Per editor, so another diff's blocks never show this item.
  const inChange = editor.createContextKey?.("raticodeGitChangeAtCursor", false);
  const cursorChanged = () => {
    const hunk = atCursor();
    inChange?.set(Boolean(hunk));
    onCursorChange?.(hunk);
  };
  const menuItem = editor.addAction?.({
    id: `raticode.git.${action}-change`,
    label,
    contextMenuGroupId: "1_modification",
    contextMenuOrder: 0,
    precondition: "raticodeGitChangeAtCursor",
    run: () => { const hunk = atCursor(); if (hunk) run(hunk.startLine); },
  });
  const cursor = editor.onDidChangeCursorPosition?.(cursorChanged);
  const mouse = editor.onMouseDown?.((event) => {
    if (event.target?.type !== monaco.editor.MouseTargetType.GUTTER_GLYPH_MARGIN) return;
    const hunk = hunks.find(item => item.startLine === event.target.position?.lineNumber);
    if (!hunk) return;
    event.event?.preventDefault?.();
    run(hunk.startLine);
  });
  return {
    update(next) {
      hunks = Array.isArray(next) ? next : [];
      decorations = editor.deltaDecorations(decorations, hunks.map(hunk => ({
        range: new monaco.Range(hunk.startLine, 1, hunk.startLine, 1),
        options: {
          description: label,
          glyphMarginClassName: `git-change-glyph git-change-glyph-${action}`,
          glyphMarginHoverMessage: { value: `${label} (${hunk.startLine === hunk.endLine ? `line ${hunk.startLine}` : `lines ${hunk.startLine}–${hunk.endLine}`})` },
        },
      })));
      cursorChanged();
    },
    dispose() {
      editor.deltaDecorations(decorations, []);
      decorations = [];
      menuItem?.dispose();
      cursor?.dispose();
      mouse?.dispose();
      inChange?.reset?.();
    },
  };
}
