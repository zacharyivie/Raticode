import { AFTER_PAUSE, BEFORE_PAUSE } from "./computerVoiceInstructions.js";

// Spoken controls mixed into what the user dictates to RT Computer Use's live voice: mute,
// unmute, pause and, while Rem is paused, resume. One phrase can hold several and what to do
// between them, said in one breath: "Unmute and go to YouTube Music to play some tunes, then
// mute" is unmute, then "go to YouTube Music to play some tunes", then mute, in that order.
// ("Stop" acts sooner, on the words still being spoken: computerVoiceInstructions.js.)
//
// A control counts only when it stands alone in its clause: "Mute the video" and "unmute
// YouTube" are instructions for the screen and stay in the words. Where a clause starts
// isn't always written: the offline model often leaves out punctuation ("how many rats are
// in Raticode? Mute." came out as "how many rats are in rata code Mute"). So a clause also
// starts where the recognizer timed a pause in the speech ([pauses]). Without timings, a
// capital in the middle of a phrase is all there is to go by: the model writes a new sentence
// that way, but also a name ("how Discord handles Mute"). None of this counts after a word
// that leads into the next one, as in "the mute button", "put it on Mute" or "I want to… mute".

const UNMUTE = "unmute";
// The words that unmute, as the recognizer may write them. While muted with the wake word on,
// they wake live voice the way the wake word does (wakeWord.js's also).
export const UNMUTE_WORDS = [UNMUTE, "un mute"];

const WORD = /[\p{L}\p{N}]+(?:['’][\p{L}\p{N}]+)*/gu;
const COMMA = /[,.;:!?—–]/;
const SENTENCE = /[.;:!?—–]/;
// Words that join the clauses of one phrase: a control may follow them without a comma.
const SEQUENCE = ["and", "then", "and then", "after that", "also", "so"];
const REM = ["rem", "computer", "rt computer use", "live voice"];
// Words that may come before a control and don't change it: "OK computer, please mute".
const BEFORE = [...SEQUENCE, "now", "ok", "okay", "alright", "all right", "hey", "oh", "um", "uh", "please", "just", ...REM];
const POLITE = ["please", "now", "again", "for now", "for a bit", "for a while", "for a moment", "thanks", "thank you", ...REM];

// The controls: how each may be written, the words that may stand around it, and whether
// "and", "then" or a comma is enough to set it off. "Play the song, then pause" may be about
// the song, so pause needs a sentence or a pause in the speech of its own.
const CONTROLS = [
  // The model sometimes writes "mute" as "nute", which isn't a word.
  { part: { muted: true }, spellings: ["mute", "nute"], joins: true, before: BEFORE,
    // "Mute the mic, please", "Mute yourself now".
    after: [...POLITE, "yourself", "you", "listening", "mic", "microphone", "the mic", "the microphone", "your mic",
      "your microphone", "my mic", "my microphone"] },
  { part: { pause: true }, spellings: ["pause"], joins: false, before: [...BEFORE, ...BEFORE_PAUSE], after: AFTER_PAUSE },
  // Only while Rem is paused ([resume]); otherwise "continue" is a word for Rem.
  { part: { resume: true }, spellings: ["resume", "resum", "continue", "unpause", "go ahead", "keep going", "carry on"], joins: true,
    before: BEFORE, after: [...POLITE, "it", "working", "what you were doing"] },
];
CONTROLS.unshift({ ...CONTROLS[0], part: { muted: false }, spellings: [UNMUTE, "un mute", "unnute"] });

// A gap this long before a control sets it off. The model times words in steps of 0.08 s: on
// synthetic voices, "mute" as part of a request came up to 0.4 s after the word before it
// (longer only after words that ask for it), and "How many rats are in Raticode? Mute." 0.48 s.
const CONTROL_PAUSE_SECONDS = 0.45;

// What the offline model also heard for "mute" said last. They are words of their own, and
// people hesitate before a last word, so they count only as a whole clause at the end of a
// phrase whose words before it don't ask for one: "finish the picture. Meet", but not "where
// can we… meet". "Meat" isn't here: too many words may come before it.
const SOUNDS_LIKE_MUTE = new Set(["meet", "moot", "noot", "newt"]);
// Words that make such a word the end of the request, anywhere before it in its sentence...
const ASKS_FOR_VERB = new Set(["to", "do", "does", "did", "can", "could", "will", "would", "shall", "should", "must", "may",
  "might", "let", "lets", "let's", "when", "where", "who", "how", "why", "if", "until", "before", "after", "that", "which"]);
// ...or right before it: "eggs and… newt", "open Google… Meet", "swim… meet".
const PARTNERS = new Set(["and", "also", "so", "some", "any", "no", "more", "another", "each", "every", "all", "google", "swim", "track"]);

// Words a control can't follow in a clause of its own, even after a pause: "press… mute".
const LEADS_IN = new Set(["the", "a", "an", "to", "say", "says", "said", "saying", "word", "called", "named", "labelled",
  "labeled", "type", "press", "pressed", "pressing", "click", "clicked", "clicking", "hit", "hitting", "tap", "push",
  "choose", "select", "not", "don't", "never", "didn't", "doesn't", "won't", "can't", "cannot", "of", "i", "we", "they", "he",
  "she", "my", "your", "its", "or", "if", "than", "via", "auto"]);
// Nor these, when only a capital says a new sentence starts: "put it on Mute".
const MAY_LEAD_IN = new Set([...LEADS_IN, "on", "in", "from", "with", "for", "is", "are", "was", "were", "be", "do",
  "does", "did", "you", "will", "would", "can", "could", "should", "must", "by", "like", "how", "why", "when", "what"]);
// "Put it on… mute" asks for it; "turn it on… mute" is done before it.
const PUTS_ON = new Set(["put", "puts", "set", "sets", "keep", "keeps", "leave", "leaves", "is", "was", "stay", "stays", "it's"]);
// Verbs that take what is written as a control as their object: "how Discord handles Mute".
// They count even after a pause: the model timed gaps up to 0.64 s before "mute" in such
// requests, said in one go. After "the" or "my" they are nouns: "run the test Mute".
const TAKES_OBJECT = new Set(["add", "activate", "assign", "bind", "call", "change", "check", "cover", "define", "describe",
  "disable", "discuss", "do", "document", "enable", "explain", "find", "fix", "google", "handle", "have", "implement", "improve",
  "include", "investigate", "keep", "mean", "mention", "move", "need", "offer", "put", "remap", "remove", "rename", "replace",
  "research", "review", "set", "show", "support", "test", "toggle", "trigger", "try", "use", "want", "write"]);
const DETERMINERS = new Set(["the", "a", "an", "my", "your", "our", "his", "her", "their", "its", "every", "each"]);
// Words that make a control's clause go on, even after a pause: "mute… the video".
const GOES_ON = new Set(["the", "my", "your", "this", "that", "these", "those", "it", "all", "a", "an", "every"]);

function fold(word) {
  return word.toLowerCase().replace(/’/g, "'");
}

// Whether [word] is a verb from TAKES_OBJECT in any form: "handles", "toggling", "used".
function takesObject(word) {
  const [, stem] = /^(.+?)(?:e?s|e?d|ing)?$/.exec(word);
  return [word, stem, `${stem}e`, stem.replace(/(.)\1$/, "$1")].some(form => TAKES_OBJECT.has(form));
}

function tokens(text) {
  return [...text.matchAll(WORD)].map(match => ({
    word: fold(match[0]), capital: /^\p{Lu}/u.test(match[0]), start: match.index, end: match.index + match[0].length,
  }));
}

function phrases(list, names) {
  return [...list, ...names].map(value => tokens(String(value)).map(token => token.word)).filter(words => words.length);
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

// What's left of a clause between controls, without the joining words and punctuation.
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
 * The phrase's controls and the words around them, in the order said:
 * [{ muted: false }, { words: "go to YouTube Music to play some tunes" }, { muted: true }],
 * with { pause: true } and { resume: true } for the other two. null when it has no control,
 * so the phrase goes on as it is.
 * [names]: other words the user calls Rem by, such as the wake word.
 * [pauses]: where the user paused, as [offset, seconds] for each word in [text] said after a
 * pause, or null when the recognizer gave no timings. Then a capital is all there is to go by.
 * [pause]: false when "pause" is no control now, as while Rem waits on an answer. Then a word
 * that only sounds like "mute" is none either: it may be the answer.
 * [resume]: Rem is paused, so "resume" and "continue" are controls too, as they are after a
 * "pause" in the same phrase.
 */
export function spokenControls(text, { names = [], pauses = null, pause = true, resume = false } = {}) {
  const said = String(text ?? "");
  // Ignore quoted words: “type "mute"” is dictation.
  const plain = said.replace(/["“][^"”]*(?:["”]|$)/g, match => "_".repeat(match.length));
  const found = tokens(plain);
  const extra = names.filter(name => typeof name === "string" && name.trim());
  const sequence = phrases(SEQUENCE, []);
  const controls = CONTROLS.map(control => ({
    ...control, spellings: phrases(control.spellings, []), before: phrases(control.before, extra), after: phrases(control.after, extra),
  }));
  const fillers = phrases([...BEFORE, ...POLITE], extra);
  const between = at => plain.slice(found[at - 1].end, found[at].start);
  const pausedBefore = at => at > 0 && Boolean(pauses?.some(([offset, seconds]) =>
    seconds >= CONTROL_PAUSE_SECONDS && offset >= found[at - 1].end && offset <= found[at].start));

  // Where the sentence of the word before token [at] starts, by punctuation.
  function sentenceStart(at) {
    let from = at - 1;
    while (from > 0 && !SENTENCE.test(between(from))) from--;
    return from;
  }

  // Whether the word at token [at] that sounds like "mute" stands alone, so it can't end the
  // request before it.
  function standsAlone(at) {
    if (at === 0 || SENTENCE.test(between(at))) return true;
    if (!pausedBefore(at) || COMMA.test(between(at))) return false;
    const last = found[at - 1].word;
    return !wanted(at) && !MAY_LEAD_IN.has(last) && !PARTNERS.has(last)
      && !found.slice(sentenceStart(at), at).some(token => ASKS_FOR_VERB.has(token.word));
  }

  // Whether the words before token [at] need it, however long the pause: "explain… mute".
  function wanted(at) {
    const last = found[at - 1].word;
    return LEADS_IN.has(last) || (takesObject(last) && !DETERMINERS.has(found[at - 2]?.word))
      || (last === "on" && found.slice(sentenceStart(at), at).some(token => PUTS_ON.has(token.word)));
  }

  // Without timings: whether token [at], written with a capital, starts a new sentence rather than names
  // something: "how many rats are in Raticode Mute", but not "Explain Mute".
  function capitalStarts(at) {
    if (pauses || !cased || !found[at].capital) return false;
    return !MAY_LEAD_IN.has(found[at - 1].word) && sentenceStart(at) !== at - 1;
  }

  // The control at token [at], as { control, next }, or null.
  function controlAt(at) {
    if (pause && at === found.length - 1 && SOUNDS_LIKE_MUTE.has(found[at].word) && standsAlone(at)) {
      return { control: controls.find(control => control.part.muted), next: at + 1 };
    }
    for (const control of controls) {
      const length = at < found.length ? matchAt(found, at, control.spellings) : 0;
      if (length && (!control.part.pause || pause) && (!control.part.resume || resume)) return { control, next: at + length };
    }
    return null;
  }

  // Text in Title Case says nothing about where sentences start.
  const others = found.filter((token, at) => at && !controlAt(at));
  const cased = others.filter(token => token.capital).length * 2 <= found.length;

  // Whether a clause starts at token [at], as said before a control.
  function startsAt(at, { joins }) {
    if (at === 0 || (joins ? COMMA : SENTENCE).test(between(at))) return true;
    return !wanted(at) && (pausedBefore(at) || capitalStarts(at));
  }

  // Whether the control's clause is over before token [at].
  function endsAt(at, { joins }) {
    if (at >= found.length || (joins ? COMMA : SENTENCE).test(between(at)) || controlAt(at)) return true;
    if (pausedBefore(at) && !GOES_ON.has(found[at].word)) return true;
    const joiner = matchAt(found, at, sequence);
    if (!joiner || joins) return joiner > 0;
    // "Pause and mute", but not "pause and mute the video".
    const following = controlAt(at + joiner);
    return Boolean(following && endsAt(following.next, following.control));
  }

  const parts = [];
  // Where the words not yet in a part start: a token index and a character offset.
  let floor = 0;
  let cut = 0;
  for (let at = 0; at < found.length; at++) {
    const here = controlAt(at);
    if (!here) continue;
    const { control } = here;
    // Before it: the start of the phrase, the start of a clause, or "and"/"then", maybe with
    // words like "please" between. Never further back, so the clause before keeps its words.
    let start = at;
    let joined = false;
    while (!joined && start > floor && !startsAt(start, control)) {
      const skip = matchBefore(found, start, floor, control.before);
      if (!skip) break;
      joined = control.joins && matchBefore(found, start, floor, sequence) === skip;
      start -= skip;
    }
    // "Mute mute mute": said again and again, it is no part of the words before it.
    const again = controlAt(here.next)?.control === control && !LEADS_IN.has(found[start - 1]?.word);
    if (start > floor && !joined && !again && !startsAt(start, control)) continue;
    // After it: the end, a new clause, "and"/"then" or another control, maybe after "please".
    let next = here.next;
    for (let skip; next < found.length && !endsAt(next, control) && (skip = matchAt(found, next, control.after));) next += skip;
    if (!endsAt(next, control)) continue;
    // A clause of only such words after a pause goes with it: "Mute, please."
    if (next < found.length && COMMA.test(between(next))) {
      let end = next;
      for (let skip; end < found.length && (end === next || !COMMA.test(between(end))) && (skip = matchAt(found, end, control.after));) end += skip;
      if (end > next && (end >= found.length || COMMA.test(between(end)))) next = end;
    }
    const words = clause(said.slice(cut, found[start].start), fillers);
    if (words) parts.push({ words });
    parts.push({ ...control.part });
    if (control.part.pause) resume = true;
    cut = next < found.length ? found[next].start : said.length;
    floor = next;
    at = next - 1;
  }
  if (!parts.length) return null;
  const rest = clause(said.slice(cut), fillers);
  if (rest) parts.push({ words: rest });
  return parts;
}
