import assert from "node:assert/strict";
import test from "node:test";

import { UNMUTE_WORDS, muteCommands } from "./voiceMute.js";

test("one fast phrase splits into unmute, the request and mute, in the order said", () => {
  assert.deepEqual(muteCommands("unmute and go to YouTube Music to play some tunes, then mute"), [
    { muted: false }, { words: "go to YouTube Music to play some tunes" }, { muted: true },
  ]);
  assert.deepEqual(muteCommands("Unmute, go to YouTube Music and play some tunes. Then mute."), [
    { muted: false }, { words: "go to YouTube Music and play some tunes" }, { muted: true },
  ]);
  assert.deepEqual(muteCommands("Open Mail, then mute and read my messages aloud. Unmute and open Notes"), [
    { words: "Open Mail" }, { muted: true }, { words: "read my messages aloud" }, { muted: false }, { words: "open Notes" },
  ]);
  assert.deepEqual(muteCommands("mute. unmute and open Spotify"), [{ muted: true }, { muted: false }, { words: "open Spotify" }]);
});

test("mute and unmute alone, with polite words, Rem's names or the recognizer's spellings", () => {
  for (const said of ["mute", "Mute.", "Mute, please.", "OK computer, please mute", "Mute, thanks Rem.", "Just mute the mic",
    "mute yourself for now", "Play the song and then mute", "Jarvis, mute"]) {
    assert.deepEqual(muteCommands(said, { names: ["Jarvis"] }).filter(part => "muted" in part), [{ muted: true }], said);
  }
  for (const said of ["unmute", "Un-mute.", "un mute please", "Hey, unmute", "computer unmute", "Unmute the microphone"]) {
    assert.deepEqual(muteCommands(said), [{ muted: false }], said);
  }
  assert.deepEqual(muteCommands("Unmute. Yes."), [{ muted: false }, { words: "Yes" }]);
  assert.deepEqual(muteCommands("mute, please open Firefox"), [{ muted: true }, { words: "please open Firefox" }]);
  assert.deepEqual(muteCommands("Mute the mic please and then open Firefox"), [{ muted: true }, { words: "open Firefox" }]);
});

test("mute and unmute meant for the screen, or as part of a sentence, stay in the words", () => {
  for (const said of ["mute the video", "Mute it", "unmute YouTube", "go to YouTube and unmute the video", "don't mute",
    "I want to mute", "type \"mute\" in the box", "Open the mute settings", "Press the mute button", "Turn on the computer mute",
    "Play some music", ""]) {
    assert.equal(muteCommands(said), null, said);
  }
});

test("the clause before a command keeps all its words", () => {
  assert.deepEqual(muteCommands("Turn on the computer and mute"), [{ words: "Turn on the computer" }, { muted: true }]);
  assert.deepEqual(muteCommands("Open Notes and mute"), [{ words: "Open Notes" }, { muted: true }]);
});

test("the unmute words the wake word's listener listens for", () => {
  assert.deepEqual(UNMUTE_WORDS, ["unmute", "un mute"]);
});
