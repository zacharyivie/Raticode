import assert from "node:assert/strict";
import test from "node:test";

import { UNMUTE_WORDS, spokenControls } from "./spokenControls.js";

test("one fast phrase splits into unmute, the request and mute, in the order said", () => {
  assert.deepEqual(spokenControls("unmute and go to YouTube Music to play some tunes, then mute"), [
    { muted: false }, { words: "go to YouTube Music to play some tunes" }, { muted: true },
  ]);
  assert.deepEqual(spokenControls("Unmute, go to YouTube Music and play some tunes. Then mute."), [
    { muted: false }, { words: "go to YouTube Music and play some tunes" }, { muted: true },
  ]);
  assert.deepEqual(spokenControls("Open Mail, then mute and read my messages aloud. Unmute and open Notes"), [
    { words: "Open Mail" }, { muted: true }, { words: "read my messages aloud" }, { muted: false }, { words: "open Notes" },
  ]);
  assert.deepEqual(spokenControls("mute. unmute and open Spotify"), [{ muted: true }, { muted: false }, { words: "open Spotify" }]);
});

test("mute and unmute alone, with polite words, Rem's names or the recognizer's spellings", () => {
  for (const said of ["mute", "Mute.", "Mute, please.", "OK computer, please mute", "Mute, thanks Rem.", "Just mute the mic",
    "mute yourself for now", "Play the song and then mute", "Jarvis, mute"]) {
    assert.deepEqual(spokenControls(said, { names: ["Jarvis"] }).filter(part => "muted" in part), [{ muted: true }], said);
  }
  for (const said of ["unmute", "Un-mute.", "un mute please", "Hey, unmute", "computer unmute", "Unmute the microphone"]) {
    assert.deepEqual(spokenControls(said), [{ muted: false }], said);
  }
  assert.deepEqual(spokenControls("Unmute. Yes."), [{ muted: false }, { words: "Yes" }]);
  assert.deepEqual(spokenControls("mute, please open Firefox"), [{ muted: true }, { words: "please open Firefox" }]);
  assert.deepEqual(spokenControls("Mute the mic please and then open Firefox"), [{ muted: true }, { words: "open Firefox" }]);
});

test("mute and unmute meant for the screen, or as part of a sentence, stay in the words", () => {
  for (const said of ["mute the video", "Mute it", "unmute YouTube", "go to YouTube and unmute the video", "don't mute",
    "I want to mute", "type \"mute\" in the box", "Open the mute settings", "Press the mute button", "Turn on the computer mute",
    "Play some music", ""]) {
    assert.equal(spokenControls(said), null, said);
  }
});

// From Rem's chat of 25 December 2026, as the offline model wrote them: it left out the
// punctuation, and every one of these went to Rem with the "Mute" in it.
test("a control after a request the recognizer wrote without punctuation", () => {
  assert.deepEqual(spokenControls("The prompt was how many rats are in rata code Mute"),
    [{ words: "The prompt was how many rats are in rata code" }, { muted: true }]);
  assert.deepEqual(spokenControls("finish the picture Mute"), [{ words: "finish the picture" }, { muted: true }]);
  assert.deepEqual(spokenControls("It was terms and conditions so that if you're Mute").at(-1), { muted: true });
  assert.deepEqual(spokenControls("Unmute unnute unnute nute nute Mute Mute Mute").at(-1), { muted: true });
  assert.equal(spokenControls("Unmute unnute unnute nute nute Mute Mute Mute").some(part => part.words), false);
  assert.deepEqual(spokenControls("Open Mail Mute Unmute and open Notes"),
    [{ words: "Open Mail" }, { muted: true }, { muted: false }, { words: "open Notes" }]);
  // Said about muting, not to mute.
  assert.equal(spokenControls("So I heard you say Mute three times remute"), null);
});

test("a pause the recognizer timed sets a control off, unless the words around it need it", () => {
  assert.deepEqual(spokenControls("open the report mute", { pauses: [[16, 0.7]] }), [{ words: "open the report" }, { muted: true }]);
  assert.deepEqual(spokenControls("open the report pause", { pauses: [[16, 0.7]] }), [{ words: "open the report" }, { pause: true }]);
  assert.deepEqual(spokenControls("mute open the report", { pauses: [[5, 0.7]] }), [{ muted: true }, { words: "open the report" }]);
  // Said in one go, the same words are one request.
  assert.equal(spokenControls("open the report mute", { pauses: [] }), null);
  for (const [said, pauses] of [["I want to mute", [[10, 0.7]]], ["press mute", [[6, 0.7]]], ["mute the video", [[5, 0.7]]], ["pause the video", [[6, 0.7]]],
    ["find the mute", [[9, 0.7]]]]) {
    assert.equal(spokenControls(said, { pauses }), null, said);
  }
});

test("what the model writes for a control said last counts as that control", () => {
  // Heard on synthetic voices of 28 December 2026: "mute" as "meet", "resume" as "resum".
  assert.deepEqual(spokenControls("Finish the picture meet", { pauses: [[19, 0.7]] }), [{ words: "Finish the picture" }, { muted: true }]);
  assert.deepEqual(spokenControls("Investigate the crash.  Resum", { resume: true }), [{ words: "Investigate the crash" }, { resume: true }]);
  // Those words said as themselves, or as the answer Rem waits for.
  for (const said of ["When do we meet", "Buy some meat", "Meet Anna at noon"]) assert.equal(spokenControls(said), null, said);
  assert.equal(spokenControls("Where should we all meet", { pauses: [] }), null);
  assert.equal(spokenControls("Meat", { pause: false }), null);
});

test("a capital in the middle of a phrase isn't a new sentence after words that lead into it", () => {
  for (const said of ["Put the TV on Mute", "Why does Mute break", "Find out how to Mute", "Is it Muted", "Press Mute on the remote",
    "Did you Mute", "Mute YouTube", "Pause Spotify", "Open The Big Red Mute"]) {
    assert.equal(spokenControls(said), null, said);
  }
});

test("a capital that names something isn't a new sentence", () => {
  // The model writes "Mute" with a capital inside requests too.
  for (const said of ["Research how Discord handles Mute", "Show me the shortcut that toggles Mute", "Explain Mute", "Show me an app using Mute",
    "Add Mute", "I want to know what happens when I press Mute"]) {
    assert.equal(spokenControls(said), null, said);
    // Said in one go, by the recognizer's timing.
    assert.equal(spokenControls(said, { pauses: [] }), null, said);
  }
  // The model timed 0.64 s before "Mute" in these, said in one go.
  for (const [said, at] of [["Research how Discord handles Mute", 29], ["Explain Mute", 8], ["Put the TV on Mute", 14], ["how do I mute", 9]]) {
    assert.equal(spokenControls(said, { pauses: [[at, 0.64]] }), null, said);
  }
  assert.deepEqual(spokenControls("Turn the TV on mute", { pauses: [[15, 0.64]] }), [{ words: "Turn the TV on" }, { muted: true }]);
});

test("with timings, the pause decides and a capital says nothing", () => {
  const said = "how many rats are in rata code Mute";
  const mute = [{ words: "how many rats are in rata code" }, { muted: true }];
  assert.deepEqual(spokenControls(said), mute, "without timings the capital is enough");
  assert.deepEqual(spokenControls(said, { pauses: [[31, 0.48]] }), mute);
  assert.deepEqual(spokenControls(said.replace("Mute", "mute"), { pauses: [[31, 0.48]] }), mute);
  assert.equal(spokenControls(said, { pauses: [] }), null);
  assert.deepEqual(spokenControls("Run the test Mute", { pauses: [[13, 0.48]] }), [{ words: "Run the test" }, { muted: true }]);
  assert.equal(spokenControls("Can you make the notifications Mute", { pauses: [[31, 0.4]] }), null);
});

test("a hesitation before an ordinary last word that sounds like mute doesn't cut the request", () => {
  const hesitated = said => ({ pauses: [[said.lastIndexOf(" ") + 1, 0.9]] });
  for (const said of ["where can we meet", "find a recipe with meat", "Remind me when the teams meet", "Ask Anna where the clubs meet",
    "Look up how to cook frozen meat", "Order some frozen meat", "Open Google Meet", "The point is moot", "Buy eggs and meat"]) {
    assert.equal(spokenControls(said, hesitated(said)), null, said);
  }
  assert.equal(spokenControls("Draw a frog, a toad, newt", hesitated("Draw a frog, a toad, newt")), null);
  assert.deepEqual(spokenControls("Open my email meet", hesitated("Open my email meet")), [{ words: "Open my email" }, { muted: true }]);
});

test("pause and resume between requests, in the order said", () => {
  assert.deepEqual(spokenControls("Open Mail. Pause. Open Notes."), [{ words: "Open Mail" }, { pause: true }, { words: "Open Notes" }]);
  assert.deepEqual(spokenControls("Pause and mute"), [{ pause: true }, { muted: true }]);
  assert.deepEqual(spokenControls("Pause. Resume."), [{ pause: true }, { resume: true }]);
  assert.equal(spokenControls("Pause and mute the video"), null);
  // "Then pause" may be a step of the request, such as pausing the song it plays.
  assert.equal(spokenControls("Play the song for a minute, then pause"), null);
  // "Resume" is a control only while Rem is paused.
  assert.equal(spokenControls("Resume. Open Mail."), null);
  assert.deepEqual(spokenControls("Resume. Open Mail.", { resume: true }), [{ resume: true }, { words: "Open Mail" }]);
  assert.deepEqual(spokenControls("open Mail and continue", { resume: true }), [{ words: "open Mail" }, { resume: true }]);
  for (const said of ["Resume my download", "continue the game"]) assert.equal(spokenControls(said, { resume: true }), null, said);
});

test("the clause before a command keeps all its words", () => {
  assert.deepEqual(spokenControls("Turn on the computer and mute"), [{ words: "Turn on the computer" }, { muted: true }]);
  assert.deepEqual(spokenControls("Open Notes and mute"), [{ words: "Open Notes" }, { muted: true }]);
});

test("the unmute words the wake word's listener listens for", () => {
  assert.deepEqual(UNMUTE_WORDS, ["unmute", "un mute"]);
});
