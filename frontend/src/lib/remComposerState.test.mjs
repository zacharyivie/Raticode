import assert from "node:assert/strict";
import test from "node:test";
import { getChatDraft, REM_CHAT_DRAFT_KEY } from "./chatDrafts.js";
import { remComposerFor, resetRemComposer } from "./remComposerState.js";

const saved = new Map();
globalThis.window ??= globalThis;
globalThis.localStorage = {
  getItem: key => saved.get(key) ?? null,
  setItem: (key, value) => { saved.set(key, String(value)); },
  removeItem: key => { saved.delete(key); },
};

// Take back puts the text in the message box at once and asks Rem's backend. If Rem had
// already read it, the text goes away again, so it isn't sent twice.
function takenBack(...bodies) {
  resetRemComposer();
  const composer = remComposerFor(null);
  composer.update({ draft: "My notes" });
  const settle = bodies.map((body, index) => composer.putBack({ id: `m${index}`, body }));
  return { composer, settle };
}

for (const order of [[0, 1], [1, 0]]) {
  for (const newestAccepted of [true, false]) {
    test(`deleting one taken-back line leaves the other's text tracked (answers ${order}, newest ${newestAccepted ? "taken back" : "refused"})`, () => {
      const { composer, settle } = takenBack("Send the email.", "Send the report.");
      assert.equal(composer.read().draft, "Send the report.\nSend the email.\nMy notes");
      composer.update({ draft: "Send the email.\nMy notes" });
      const accepted = [false, newestAccepted];
      for (const index of order) settle[index](accepted[index]);
      // Rem had already read "Send the email.", so it can't stay to be sent again.
      assert.equal(composer.read().draft, "My notes");
      assert.equal(getChatDraft(REM_CHAT_DRAFT_KEY), "My notes");
    });
  }
}

test("a line typed between taken-back messages that start the same touches neither", () => {
  const { composer, settle } = takenBack("Send the email.", "Send the report.");
  composer.update({ draft: "Send the report.\nSend the invoice.\nSend the email.\nMy notes" });
  settle[0](false);
  settle[1](false);
  assert.equal(composer.read().draft, "Send the invoice.\nMy notes");
});

test("changing a taken-back message's own words still keeps them", () => {
  const { composer, settle } = takenBack("Send the email.", "Send the report.");
  composer.update({ draft: "Send the report.\nSend the email today.\nMy notes" });
  settle[0](false);
  settle[1](false);
  assert.equal(composer.read().draft, "Send the email today.\nMy notes");
});
