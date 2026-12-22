// Spoken mute and unmute for RT Computer Use's live voice. One phrase can hold both and
// what to do between them, said in one breath: "Unmute and go to YouTube Music to play some
// tunes, then mute" is unmute, then "go to YouTube Music to play some tunes", then mute, in
// that order.
//
// "Mute" or "unmute" is a command only when it stands alone in its clause: at the start of
// the phrase or after a comma, "and" or "then", and followed by nothing, a comma, "and" or
// "then", or words such as "please" or "the mic". "Mute the video" and "unmute YouTube" are
// instructions for the screen and stay in the words.

const UNMUTE = "unmute";
// The words that unmute, as the recognizer may write them. While muted with the wake word on,
// they wake live voice the way the wake word does (wakeWord.js's also).
export const UNMUTE_WORDS = [UNMUTE, "un mute"];

const WORD = /[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)*/gu;
const PAUSE = /[,.;:!?—–]/;
// Words that join the clauses of one phrase: a command may follow them without a comma.
const SEQUENCE = ["and", "then", "and then", "after that", "also", "so"];
// Words that may come before the command and don't change it: "OK computer, please mute".
const BEFORE = [...SEQUENCE, "now", "ok", "okay", "alright", "all right", "hey", "oh", "um", "uh", "please", "just",
  "rem", "computer", "rt computer use", "live voice"];
// Words that may follow it: "Mute the mic, please", "Unmute yourself now".
const AFTER = ["please", "now", "yourself", "you", "listening", "again", "for now", "for a bit", "for a while",
  "for a moment", "thanks", "thank you", "rem", "computer", "rt computer use", "live voice",
  "mic", "microphone", "the mic", "the microphone", "your mic", "your microphone", "my mic", "my microphone"];

function fold(word) {
  return word.toLowerCase().replace(/’/g, "'");
}

function tokens(text) {
  return [...text.matchAll(WORD)].map(match => ({ word: fold(match[0]), start: match.index, end: match.index + match[0].length }));
}

function phrases(list, names) {
  return [...list, ...names].map(item => tokens(String(item)).map(token => token.word)).filter(words => words.length);
}

// The longest phrase from [list] whose words start at token [at], or 0.
function matchAt(found, at, list) {
  let longest = 0;
  for (const words of list) {
    if (words.length > longest && words.every((word, i) => found[at + i]?.word === word)) longest = words.length;
  }
  return longest;
}

// The longest phrase from [list] whose words end just before token [at] and start at or
// after [floor], or 0.
function matchBefore(found, at, floor, list) {
  let longest = 0;
  for (const words of list) {
    const from = at - words.length;
    if (words.length > longest && from >= floor && words.every((word, i) => found[from + i].word === word)) longest = words.length;
  }
  return longest;
}

// A pause in the punctuated text between token [at] and the one before it.
function pauseBefore(text, found, at) {
  return at > 0 && PAUSE.test(text.slice(found[at - 1].end, found[at].start));
}

// "mute", "unmute", "un-mute" or "un mute" at token [at]: { muted, next } or null.
function commandAt(text, found, at) {
  const word = found[at].word;
  if (word === "mute") return { muted: true, next: at + 1 };
  if (word === UNMUTE) return { muted: false, next: at + 1 };
  if (word === "un" && found[at + 1]?.word === "mute" && /^[\s-]?$/.test(text.slice(found[at].end, found[at + 1].start))) {
    return { muted: false, next: at + 2 };
  }
  return null;
}

// What's left of a clause between commands, without the joining words and punctuation.
// Only words like "OK computer" or "please" is nothing to do.
function clause(text, fillers) {
  const joiners = phrases(SEQUENCE, []);
  const found = tokens(text);
  let from = 0;
  let to = found.length;
  for (let skip; from < to && (skip = matchAt(found, from, joiners));) from += skip;
  for (let skip; to > from && (skip = matchBefore(found, to, from, joiners));) to -= skip;
  if (from >= to) return "";
  let filler = from;
  for (let skip; filler < to && (skip = matchAt(found, filler, fillers));) filler += skip;
  if (filler >= to) return "";
  return text.slice(found[from].start, found[to - 1].end).trim();
}

/**
 * The phrase's mute and unmute commands and the words around them, in the order said:
 * [{ muted: false }, { words: "go to YouTube Music to play some tunes" }, { muted: true }].
 * null when it has no command, so the phrase goes on as it is.
 * [names]: other words the user calls Rem by, such as the wake word.
 */
export function muteCommands(text, { names = [] } = {}) {
  const said = String(text ?? "");
  // Ignore quoted words: “type "mute"” is dictation.
  const plain = said.replace(/["“][^"”]*(?:["”]|$)/g, match => "_".repeat(match.length));
  const found = tokens(plain);
  const extra = names.filter(name => typeof name === "string" && name.trim());
  const before = phrases(BEFORE, extra);
  const after = phrases(AFTER, extra);
  const sequence = phrases(SEQUENCE, []);
  const fillers = [...before, ...after];
  const parts = [];
  // Where the words not yet in a part start: a token index and a character offset.
  let floor = 0;
  let cut = 0;
  for (let at = 0; at < found.length; at++) {
    const command = commandAt(plain, found, at);
    if (!command) continue;
    // Before it: the start of the phrase, a pause, or "and"/"then", maybe with words like
    // "please" between. Never further back, so the clause before keeps its words.
    let start = at;
    let joined = false;
    while (!joined && !pauseBefore(plain, found, start)) {
      const skip = matchBefore(found, start, floor, before);
      if (!skip) break;
      joined = matchBefore(found, start, floor, sequence) === skip;
      start -= skip;
    }
    if (start > floor && !joined && !pauseBefore(plain, found, start)) continue;
    // After it: the end, a pause, "and"/"then" or another command, maybe after "please".
    const length = found.length;
    let next = command.next;
    for (let skip; next < length && !pauseBefore(plain, found, next) && (skip = matchAt(found, next, after));) next += skip;
    const ends = next >= length || pauseBefore(plain, found, next) || matchAt(found, next, sequence) > 0
      || commandAt(plain, found, next) !== null;
    if (!ends) continue;
    // A clause of only such words after a pause goes with it: "Mute, please."
    if (next < length && pauseBefore(plain, found, next)) {
      let end = next;
      for (let skip; end < length && (end === next || !pauseBefore(plain, found, end)) && (skip = matchAt(found, end, after));) end += skip;
      if (end > next && (end >= length || pauseBefore(plain, found, end))) next = end;
    }
    const words = clause(said.slice(cut, found[start].start), fillers);
    if (words) parts.push({ words });
    parts.push({ muted: command.muted });
    cut = next < found.length ? found[next].start : said.length;
    floor = next;
    at = next - 1;
  }
  if (!parts.length) return null;
  const rest = clause(said.slice(cut), fillers);
  if (rest) parts.push({ words: rest });
  return parts;
}
