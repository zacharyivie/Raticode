// Words that stop live voice, or may change the plan while Rem works. The
// queue update decides what the words mean; this only decides, while they are
// still being spoken, whether to end live voice or hold desktop input.
const CONTROL = /\b(stop|stopp|halt|cancel|wait|hold on|hold off|pause|never mind|nevermind|scratch that|forget that|actually|instead|i meant|i mean|change of plans|changed my mind|don['’]?t|do not|never|no|not)\b/gi;
const SEQUENCE = /\b(?:then|after that|next step|and)[, ]+(?:please )?$/i;
const WAIT_FOR_USER = /^\s+(?:for (?:(?:my |your )?(?:permission|approval|confirmation)\b|me to )|until i )/i;
const LITERAL = /\b(?:type|write|enter|say|search for|look for|find|word|called|named|labelled|labeled|press|click)(?: the)?(?: word| phrase| text| button)?\s*$/i;

// A decoder update can end inside the target of "open Notes". A bare
// "No" or one after a complete instruction is still a control word.
const EXPECTING_NAME = /\b(?:open|show|focus|launch|switch to|bring up|select|check|look up)(?: me)?(?: my| the)?\s+$/i;

// Words that end live voice. The offline model can spell a short "stop" the German way.
const STOP = /^(?:stop|stopp|halt|cancel)$/;
// What may follow a stop word in the same sentence and still mean "stop
// everything": who it's said to, "it", "now", "please". "Stop the music" or
// "Stop playing" is an instruction for the screen, and "Cancel that" may only
// remove an instruction, so those hold instead and go to the queue update.
const NAMES = ["rem", "computer", "rt computer use", "computer use", "live voice", "listening"];
const AFTER_STOP = [...NAMES, "it", "that", "this", "now", "right now", "please", "everything", "all", "all of it",
  "immediately", "right there", "there", "for now", "working", "working on it", "working on that",
  "what you're doing", "what you are doing", "doing that", "doing this", "doing it", "stop", "stopp", "halt"];
const AFTER_CANCEL = [...NAMES, "now", "right now", "please", "everything", "all", "all of it", "immediately", "cancel"];
// What may come before and after "pause" in its sentence and still mean "pause Rem", like
// Pause on the bar. "Pause the video" is an instruction for the screen, and "Don't pause"
// isn't a pause, so those hold instead and go to the queue update.
export const BEFORE_PAUSE = [...NAMES, "ok", "okay", "hey", "please", "now", "and", "just", "wait", "hold on"];
export const AFTER_PAUSE = [...NAMES, "it", "now", "right now", "please", "for now", "for a moment", "for a second",
  "for a sec", "a moment", "a second", "a sec", "there", "right there", "everything", "all", "working",
  "what you're doing", "what you are doing", "pause"];
// A gap this long before a word is a pause between sentences. Recognizers write words said in
// one go up to about 0.4 s apart.
const PAUSE_SECONDS = 0.5;
// Fewer words than this before a stop, such as "OK Rem", aren't a request.
const UNSENT_WORDS = 3;
// The end of a sentence in the recognizer's punctuated text.
const SENTENCE_END = /[.!?](?=\s|$)/;

function words(text) {
  return text.toLowerCase().replace(/[’]/g, "'").replace(/[^\p{L}\p{N}'\s]+/gu, " ").split(/\s+/).filter(Boolean);
}

// Words that make a stop word at the end of a sentence part of what is asked, not a stop:
// "Don't stop", "Why did it randomly stop", "Tell me when the downloads stop", "Make the
// music stop", "How do I get to the next stop". What is said straight to Rem still stops:
// "Can you stop", "I want you to stop", "What are you doing stop", "Make it stop".
const THIRD_PARTY = "(?:the|a|an|it|he|she|they|we|i|my|your|our|their|his|her|its|this|that|these|those|all|every|everything|someone|people)";
const ASKED_ABOUT = new RegExp([
  "(?:don't|do not|didn't|doesn't|won't|wouldn't|can't|cannot|couldn't|shouldn't|isn't|not|never|without)(?: just| ever| even)?",
  "\\b(?:why|how|when|where|what|which|who)\\b.*\\b(?:did|does|do|to|made|makes|will|would|can|could|should)(?: \\S+){0,4}",
  `\\b(?:when|until|till|if|whether|once) ${THIRD_PARTY}(?: \\S+){0,3}`,
  "\\b(?:make|makes|made) (?:the|my|your|our|their|his|her|these|those|all) (?:\\S+ ){0,3}\\S+",
  "\\b(?:the|a|an|next|last|first|bus|train|tram|full|pit|non|tab|emergency)",
].map(pattern => `(?:${pattern})`).join("|").replace(/^/, "(?:^| )(?:").concat(")$"));

function askedAbout(clause) {
  return ASKED_ABOUT.test(words(clause).join(" "));
}

// Whether the rest of a stop word's sentence is only words from allowed, such as
// "it now, please". [names] adds the wake word, so "Stop, Jarvis" stops too.
function onlyAllowed(rest, allowed, names) {
  const phrases = [...allowed, ...names].map(words).filter(phrase => phrase.length);
  const tokens = words(rest);
  for (let at = 0; at < tokens.length;) {
    const next = phrases.filter(phrase => phrase.every((word, i) => tokens[at + i] === word))
      .reduce((longest, phrase) => phrase.length > longest ? phrase.length : longest, 0);
    if (!next) return false;
    at += next;
  }
  return true;
}

// Short answers to Rem's question or approval on the bar, or to a takeover pause.
// (The offline model often writes "resume" as "resum".)
const YES = ["yes", "yeah", "yep", "yup", "sure", "ok", "okay", "alright", "all right", "continue", "resume", "resum",
  "go ahead", "go on", "go", "keep going", "carry on", "proceed", "do it", "do that", "allow", "allow it",
  "unpause", "you can", "sounds good", "that's fine", "fine", "correct", "right", "start again"];
const NO = ["no", "nope", "nah", "don't", "do not", "don't do it", "do not do it", "don't do that", "deny",
  "deny it", "not now", "not yet", "no thanks", "no thank you"];
// Words around an answer that don't change it: "Yes please, Rem", "OK, go ahead now".
const FILLER = [...NAMES, "please", "thanks", "thank you", "now", "then", "and", "just", "yes please", "and then"];

// "yes", "no" or null for a phrase that is only a short answer, such as "Continue",
// "Yeah, go ahead", "Resume please" or "No, don't". Anything longer is not an answer.
// [names]: other words the user may call Rem by, such as the wake word.
export function spokenReply(text, { names = [] } = {}) {
  const extra = names.filter(name => typeof name === "string" && name.trim());
  const said = words(text);
  if (!said.length || said.length > 8) return null;
  const has = list => list.some(phrase => {
    const parts = words(phrase);
    return said.some((_, at) => parts.every((word, i) => said[at + i] === word));
  });
  const yes = onlyAllowed(text, [...YES, ...FILLER], extra) && has(YES);
  const no = onlyAllowed(text, [...NO, ...FILLER], extra) && has(NO);
  return yes === no ? null : yes ? "yes" : "no";
}

// Weak control words: common in commentary ("no, that's not it", "I mean, nice"). They
// hold only new batches (a soft hold); held controls under way keep moving. Every other
// control word, or any control word in a phrase that names Rem or the wake word, holds
// everything as before (a hard hold).
const WEAK = /^(?:no|not|never|don['’]?t|do not|i mean|i meant)$/;

function namesRem(text, names) {
  const said = words(text);
  return [...NAMES, ...names].map(words).some(name => name.length
    && said.some((_, at) => name.every((word, i) => said[at + i] === word)));
}

// { stop: true } for "Stop", "Stop it", "Stop now, Rem" or a sentence of them,
// { hold: true, stopWord, soft } for a word that may change the plan (stopWord when
// it was a stop word, such as "Stop the music"; soft when every such word was a weak
// one and the phrase doesn't name Rem), or null.
// [names]: other words the user may call Rem by, such as the wake word.
// [pauses]: where the user paused in a finished phrase, as [offset, seconds] for each word said
// after a pause, or null without timings. A sentence ends there too: the recognizer often leaves out punctuation.
// A stop said after a request in the same phrase also gives the request's words as [unsent].
export function voiceControl(text, final = false, { names = [], pauses = null } = {}) {
  // Ignore quoted words and obvious dictation.
  const plain = text.replace(/["“][^"”]*(?:["”]|$)/g, match => "_".repeat(match.length));
  const extra = names.filter(name => typeof name === "string" && name.trim());
  let hold = false;
  let stopWord = false;
  let strong = false;
  for (const match of plain.matchAll(CONTROL)) {
    const before = plain.slice(0, match.index);
    const after = plain.slice(match.index + match[0].length);
    if (LITERAL.test(before) || /^\s+button\b/i.test(after)) continue;
    const word = match[0].toLowerCase();
    if (!final && !after && /^(?:no|not)$/.test(word)
      && (EXPECTING_NAME.test(before) || /\bdo $/i.test(before))) continue;
    if (STOP.test(word)) {
      // Only this sentence counts: "Stop. Open Mail" stops, "Stop the music" holds.
      const end = after.search(SENTENCE_END);
      const rest = end === -1 ? after : after.slice(0, end);
      const from = Math.max(0, ...(pauses || []).filter(([offset, seconds]) => seconds >= PAUSE_SECONDS && offset <= match.index).map(([offset]) => offset));
      const start = plain.slice(from, match.index).split(SENTENCE_END).pop();
      if (onlyAllowed(rest, word === "cancel" ? AFTER_CANCEL : AFTER_STOP, extra) && !askedAbout(start)) {
        const unsent = text.slice(0, match.index).replace(/[\s,]+(?:and|then|and then)?[\s,]*$/i, "").trim();
        return { stop: true, ...(words(unsent).length >= UNSENT_WORDS ? { unsent } : {}) };
      }
      stopWord = true;
    }
    // A sequenced wait is a step, such as "then wait for the page to load".
    if (word === "wait" && SEQUENCE.test(before) && !WAIT_FOR_USER.test(after)) continue;
    hold = true;
    if (!WEAK.test(word.replace(/\s+/g, " "))) strong = true;
  }
  if (!hold) return null;
  const soft = !strong && !namesRem(plain, extra);
  return { hold: true, ...(stopWord ? { stopWord: true } : {}), ...(soft ? { soft: true } : {}) };
}
