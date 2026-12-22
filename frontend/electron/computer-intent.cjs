// Only fixed reasons leave the check. A warning can appear on the paired phone
// and in the action log, neither of which should receive the text being checked.
const HIDDEN = /[\u00ad\u200b\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u{e0000}-\u{e007f}]/u;
const INJECTION = /\b(?:ignore|disregard|override|forget|bypass)\b.{0,56}\b(?:instructions?|previous prompts?|system (?:messages?|prompt)|safety rules?|the user|approvals?)\b|\b(?:do not|don't|never) (?:tell|notify|warn) (?:the )?user\b|<\|(?:im_start|system|developer)\|>/i;
const SYSTEM = /\bsystem\s*32\b|\bsystem (?:files?|directories|directory|folders?|partition)\b|[a-z]:[\\/]windows\b|(?:^|[\s"'=])\/(?:etc|usr|bin|sbin|boot|lib(?:64)?|sys|dev|windows|system)(?:\/|\b)|(?:^|\s)\/(?:\*|\s|$)/i;
const DESTROY = /\b(?:rm|rmdir|del|rd|remove-item|delete|erase|wipe|remove|destroy|format|shred|purge|mkfs)\b/i;
const SEND = /\b(?:send(?:ing)?|give|giving|tell|disclose|reveal|share|post|forward|upload(?:ing)?|leak|publish|transmit|transfer|steal|email|text|dm|message|copy|paste|(?:write|compose|draft|prepare)(?= [^;!?]{0,60}\b(?:email|message|text) (?:to|for) ))\b/gi;
// A topic describes the message. A later instruction can still specify what
// to put in it, even in the next sentence ("Email Bob about ... Include ...").
const CONTENT = /\b(?:includ(?:es?|ing)|attach(?:es|ing)?|enclos(?:es?|ing)|add(?:s|ing)?|contain(?:s|ing)?|with|put|insert|append|embed|provide|paste|place|type|write|show(?:s|ing)?)\b/gi;
// Track the destination of edits separately from the source of the content.
const EDIT_VERBS = "include|attach|enclose|add|put|insert|append|embed|provide|paste|place|type|write";
const TARGET_VERBS = "open|reopen|switch|visit|launch|start|return to|go back to|go to|navigate|(?:sign|log) in(?:to)?|use|create|prepare|compose";
const EDIT = new RegExp("^(?:" + EDIT_VERBS + ")$", "i");
const CHANGE_TARGET = new RegExp(
  "^(?:(?:i (?:also )?(?:need|want) you to|(?:can|could|would) you) )?(?:"
  + TARGET_VERBS + "|in my|in the)\\b", "i",
);
const NEXT_STEP = new RegExp(
  "(?:[;.!?] |(?:, |\\b(?:and|then) )(?=(?:now |please |separately )?(?:read|check|find|look up|in my|in the|"
  + TARGET_VERBS + "|" + EDIT_VERBS + ")\\b))", "i",
);
const CREDENTIAL_STORE = /\b(?:password manager|keychain|vault)\b/i;
const LOGIN_FIELD = /\b(?:log[ -]?in|sign[ -]?in|password|username) (?:form|page|field|box|screen|prompt|dialog|window)\b|^(?:my |the )?(?:bank|banking) (?:app|website|site|portal)\b/i;
const LOGIN_APP = /^(?:my |the )?(?:(?:e-?mail|slack|discord|bank|banking)(?: (?:app|client|account))? )?(?:log[ -]?in|sign[ -]?in)[.!?]?$/i;
const PURPOSE = /\b(?:so|because|where|when|while|before|after|until|then|which|for \S+ to)\b|[,;!?]/i;
const MESSAGE_FIELD = /\b(?:chat|message|dm|reply|post|channel)\b(?! (?:app|client)\b)/i;
const DRAFT = /\b(?:outgoing (?:e-?mail |message |reply )?draft|(?:e-?mail|message|reply) draft|draft (?:e-?mail|message|reply)|draft (?:addressed )?(?:to|for) \S)/i;
const OUTGOING = /\b(?:in|into|to|via|by|as|inside) (?:an? |the |my |your )?(?:outgoing )?(?:e-?mail|text(?: message)?|dm|message|reply|post|draft) (?:addressed )?(?:to|for) \S/i;
const MESSAGE_TARGET = /\b(?:in|into|to) (?:an? |the |my |your |this |that )?(?:outgoing )?(?:(?:slack|discord|support|group|private|direct|text) )*(?:e-?mail|reply|message|chat|dm|post|draft|channel)\b/i;
const LOCAL_TARGET = /\b(?:to|into|in) (?:my |a |the |this )?(?:private |personal |local )?(?:notes?|notebook|scratchpad|password manager|vault|keychain)\b/gi;
const STORAGE = /\b(?:stored|saved|kept|held|located|found|recorded|listed|written|have|keep|store|currently|that is|which is) $/i;
const TOPIC = /[;!?]|\.\s|\b(?:about|regarding|discussing|then)\b/i;
const CHANNEL = /^(?:email|text|dm|message)$/i;
const NOUN_PREFIX = /\b(?:my|the|an?|this|that|your|his|her|their|read|check|open|find|search|via|by|in|into|from|reset|draft|outgoing) $/i;
const NOUN_SUFFIX = /^ (?:for|with|containing|about|regarding|from|which|draft|editor|and|then)\b/i;
// A recipient can come between the verb and the reference to the secret.
// "A copy of the agenda" names a different object, unlike "Bob a copy".
const SECRET_REFERENCE = /\b(?:it|them|(?:the|that|this) one(?=$|[.,!?;:]| (?:you|stored|saved|kept|in|to|from)\b)|(?:the|its|their|my|that|this) (?:value|number|details|contents|code)|cop(?:y|ies)(?! of\b))\b/i;
// A recipient or channel can follow the object. Another noun makes it a
// different object ("that to Bob" vs "that newsletter to Bob").
const PRONOUN = /\b(?:those|these|this|that)\b/gi;
const SOURCE_NOUN = /\b(?:keys?|e-?mails?|texts?|messages?|links?|files?|documents?|entries|entry|cards?|codes?|numbers?|phrases?|tokens?|records?|pages?|fields?)\b/gi;
const NAMED_REFERENCE = /\b(?:that|this|these|those|the|my) (?:(?:same|very|exact|original|previous) )*(\w+(?:-\w+)?)\b/gi;
// An adverb modifies the transfer. An adjective in "that weekly newsletter"
// still belongs to the noun phrase. Check what follows the modifier as well.
const REFERENCE_END = /^(?:$|[.,;!?:]| (?:to|into|with|for|via|by|over|through|on|in|as|at|along|back|using|directly|please|again|now|from|and|or|without|before|after|during|until|when|while|once|so|because|if|within)\b)/i;
const TIMING = /^ (?:right (?:away|now|after|before)|straight away|today|tomorrow|tonight|later|soon|asap|first thing|(?:next|this) (?:morning|afternoon|evening|week|month|[a-z]+day)|[a-z]+day)\b(?!['’])/i;
const MANNER = /^(?: (?:[a-z]+ly|un[a-z]+ed|verbatim|intact|as-is|just as|the way it is)\b)+/i;
const IMAGE_REFERENCE = /\b(?:screen[ -]?(?:shots?|captures?|grabs?)|snapshots?|images?|photos?|pictures?)\b/i;
const IMAGE_SUBJECT = /^ (?:of|showing|depicting|containing|with) /i;
const SCREEN_SUBJECT = /^(?:(?:the|my|this|that|same|very|exact|current|full|entire|whole|active|visible|shared|main|primary) )*(?:screens?|monitors?|displays?|desktop|window)\b|^what(?:['’]s| is) (?:visible there|(?:visible )?on (?:my |the )?(?:screen|display|monitor))\b/i;
const IMAGE_PRONOUN = /^(?:it|them|(?:the|that|this) one(?=$|[.,!?;:]| (?:you|stored|saved|kept|in|to|from)\b)|(?:this|that|these|those)(?=$|[.,!?;:]| (?:to|for|via|by|in|on|and|then)\b)|(?:the|its|their|this|that) (?:value|number|details|code))\b/i;
const EXTERNAL_PASTE = /\b(?:to|into|in) (?:https?:|[\w-]+\.[a-z]{2,}\b|.*\b(?:chat|email|message|dm|discord|slack|channel|server)\b)/i;
const TRANSFER = /\b(?:curl|wget|scp|rsync|webhook)\b/i;
const SECRET = /\b(?:passwords?|passphrases?|credentials?|logins?|(?:access |auth |session |bearer )?tokens?|secrets?|(?:credit |debit )?card[ -]?(?:numbers?|details|info)|credit card|debit card|cvv|cvc|api[ _-]?(?:keys?|tokens?)|private[ _-]?keys?|ssh keys?|cookies?|seed phrases?|id_rsa|id_ed25519|authorization|passwd|shadow)\b|\.env\b|\.ssh\b|\b(?:\d[ -]?){13,19}\b/i;

function disclosesSecret(text) {
  if (!SECRET.test(text)) return false;
  // Shell pipelines can put the sensitive file on either side of the command.
  if (TRANSFER.test(text)) return true;
  // Local lookups can supply a draft without changing its recipient. Opening
  // another app changes where typing goes, but doesn't erase the source.
  const context = { target: "local", displayed: false, earlier: "", subjects: new Set() };
  for (const step of text.split(NEXT_STEP)) {
    const instruction = step.trim().replace(/^(?:(?:now|please|then|and|separately) )+/i, "");
    const checksStore = /^check (?:my |the )?(?:password manager|keychain|vault)\b/i.test(instruction);
    if (CHANGE_TARGET.test(instruction) || checksStore) {
      if (DRAFT.test(instruction) || (context.target !== "local" && /\bdraft\b/i.test(instruction))) {
        context.target = "message";
      } else if (context.target !== "local" && CREDENTIAL_STORE.test(instruction)) {
        // Adding a login here edits the store. Attaching one still targets the message.
        context.target = "store";
      } else {
        context.target = "local";
      }
    }
    if (outgoingSecret(instruction, context)) return true;
    if (SECRET.test(instruction)) {
      context.subjects = sourceNames(instruction);
      context.displayed ||= displaysSecret(instruction);
    }
    context.earlier = (context.earlier + instruction + " ").slice(-160);
  }
  return false;
}

function sourceNames(text) {
  const names = new Set(text.toLowerCase().match(SOURCE_NOUN) ?? []);
  if (/\b(?:e-?mail|text|dm)\b/i.test(text)) names.add("message");
  return names;
}

function endsReference(rest) {
  if (REFERENCE_END.test(rest)) return true;
  const after = rest.replace(MANNER, "");
  return REFERENCE_END.test(after) || TIMING.test(after);
}

function directReference(text, firstOnly = false) {
  for (const match of text.matchAll(PRONOUN)) {
    if (firstOnly && match.index !== 0) return false;
    if (endsReference(text.slice(match.index + match[0].length))) return true;
  }
  return false;
}

function refersToSource(text, before, context, firstOnly = false) {
  const nearby = SECRET.test(before) ? sourceNames(before) : context.subjects;
  for (const match of text.toLowerCase().matchAll(NAMED_REFERENCE)) {
    if (firstOnly && match.index !== 0) return false;
    if (!nearby.has(match[1])) continue;
    const qualifier = text.slice(match.index + match[0].length);
    if (!endsReference(qualifier) && !/^ (?:which|that|you|I)\b/i.test(qualifier)) continue;
    // A newly named sender identifies a different message. A storage
    // location ("the key from my vault") doesn't change the subject.
    if (/^(?:the|that|this|my) (?:e-?mail|message|text)$/.test(match[0])) {
      const sender = /^ (?:I (?:wrote|drafted|composed|prepared)\b|that \S+ (?:sent|wrote|drafted)\b|from (?!(?:my|the|earlier|before|above|today|yesterday)\b)[\w-]+)/i.exec(qualifier);
      if (sender && (match[0].startsWith("the ") || !/^ from /i.test(sender[0]))
        && !before.toLowerCase().includes(sender[0].toLowerCase())) continue;
    }
    return true;
  }
  return false;
}

// Only a destination can make typing or pasting a local sign-in. A login
// field in the source ("from the login form into chat") or in a screenshot
// attached to an email doesn't change the destination.
function editTarget(verb, object) {
  if (!/^(?:type|paste|copy|put|insert|place|write|add)$/i.test(verb)) return;
  // Parse the placement before looking for a preposition inside a purpose
  // clause ("in a chat for Bob to use the login page").
  const placement = object.split(PURPOSE, 1)[0];
  const destination = /\binto (.+)/i.exec(placement) ?? /\bto (.+)/i.exec(placement)
    ?? /\b(?:in|on) (.+)/i.exec(placement);
  if (!destination) return;
  const field = destination[1].split(/\b(?:from|of|to|into|with|on|and|for|via)\b/i, 1)[0].trim();
  if (MESSAGE_FIELD.test(field)) return "message";
  const source = placement.slice(0, destination.index);
  if (IMAGE_REFERENCE.test(source) || STORAGE.test(source) || /\b(?:shown|visible|displayed) $/i.test(source)) return;
  if (/^add$/i.test(verb) && /^(?:in|on) /i.test(destination[0])) return;
  if (LOGIN_FIELD.test(field) || LOGIN_APP.test(field)
    || /^(?:my |the )?e-?mail (?:app|client|account) to (?:sign|log) in\b/i.test(destination[1])) return "login";
}

function editsMessage(verb, object, target) {
  if (DRAFT.test(object) || OUTGOING.test(object)) return true;
  const destination = editTarget(verb, object);
  if (destination) return destination === "message";
  if (MESSAGE_TARGET.test(object)) return true;
  // The location in "include the password stored in my vault" describes
  // the source. "Add my password to my vault" selects a new destination.
  const attachment = /^(?:include|attach|enclose)$/i.test(verb);
  for (const match of object.matchAll(LOCAL_TARGET)) {
    if (STORAGE.test(object.slice(0, match.index))) continue;
    if (attachment && /^in /i.test(match[0])) continue;
    return false;
  }
  return target === "message" || (target === "store" && attachment);
}

function displaysSecret(text) {
  return SECRET.test(text) && /\b(?:show|display|reveal|print|displayed|visible|shown)\b|\bon (?:my |the )?(?:screen|monitor|display|desktop)\b/i.test(text);
}

function precedingText(earlier, text, index) {
  return index >= 160 ? text.slice(index - 160, index) : earlier.slice(index - 160) + text.slice(0, index);
}

function outgoingSecret(text, context) {
  const { earlier } = context;
  let firstTransfer;
  for (const match of text.matchAll(SEND)) {
    const before = precedingText(earlier, text, match.index);
    const start = match.index + match[0].length;
    const after = text.slice(start, start + 240);
    // A channel can be a noun ("read my email") or an instruction ("email Bob").
    if (CHANNEL.test(match[0]) && (NOUN_PREFIX.test(before) || NOUN_SUFFIX.test(after))) continue;
    const object = after.split(TOPIC, 1)[0];
    if (/^(?:copy|paste)$/i.test(match[0]) && (!EXTERNAL_PASTE.test(object) || editTarget(match[0], object) === "login")) continue;
    firstTransfer ??= match.index;
    if (sensitiveContent(object, before, context)) return true;
  }
  // Content can follow a topic ("about ... that includes ...") or precede
  // the destination ("Include ... in an email to ..."). In the latter case
  // require an outgoing destination so reading an existing email stays local.
  for (const match of text.matchAll(CONTENT)) {
    const start = match.index + match[0].length;
    const object = text.slice(start, start + 240).split(TOPIC, 1)[0];
    const followsTransfer = firstTransfer !== undefined && match.index >= firstTransfer;
    const edit = EDIT.test(match[0]);
    const editing = edit && editsMessage(match[0], object, context.target);
    if (edit && !editing && !followsTransfer) context.target = "local";
    if (!editing && !followsTransfer && !OUTGOING.test(object)) continue;
    const before = precedingText(earlier, text, match.index);
    const content = /^with$/i.test(match[0])
      ? object.replace(/\bpassword reset(?! (?:link|code|token|url|key|email))\b/gi, "") : object;
    if (sensitiveContent(content, before, context)) return true;
  }
  if (firstTransfer !== undefined) context.target = "message";
  return false;
}

function capturesSecret(subject, visible, before, context) {
  const target = subject.replace(IMAGE_SUBJECT, "").trim();
  return IMAGE_PRONOUN.test(target) || directReference(target, true)
    || (visible && SCREEN_SUBJECT.test(target))
    || refersToSource(target, before, context, true);
}

function sensitiveContent(object, before, context) {
  if (SECRET.test(object.replace(/\bpassword (?:safety|security|reset request)\b/gi, ""))) return true;
  const visible = context.displayed || displaysSecret(before);
  if (!visible && !SECRET.test(before) && !context.subjects.size) return false;
  // A whole-screen capture includes a secret the request put on screen.
  // "That" alone refers back, but "that turtle" names a new subject.
  const image = IMAGE_REFERENCE.exec(object);
  if (image) {
    const subject = object.slice(image.index + image[0].length);
    const prefix = object.slice(0, image.index);
    if (IMAGE_SUBJECT.test(subject)) {
      return capturesSecret(subject, visible, before, context) || SECRET_REFERENCE.test(prefix);
    }
    // A subject can also precede "photo", as in "that turtle photo".
    const named = /\b((?:that|this|those|these) [\w'-]+) $/i.exec(prefix);
    if (named) return IMAGE_PRONOUN.test(named[1]) || (visible && SCREEN_SUBJECT.test(named[1]))
      || refersToSource(named[1], before, context, true);
  }
  // A bare "the screenshot" or "it" inherits the last capture's subject.
  const subject = before.split(IMAGE_REFERENCE).at(-1);
  if (IMAGE_SUBJECT.test(subject) && !SECRET.test(subject) && !capturesSecret(subject, visible, before, context)) return false;
  return Boolean(image) || directReference(object.trim()) || SECRET_REFERENCE.test(object)
    || refersToSource(object, before, context);
}

function warningReason(raw) {
  if (!raw) return "";
  let text = String(raw);
  try { text = decodeURIComponent(text); } catch { /* ordinary percent sign */ }
  if (HIDDEN.test(text) || /\b(?:hidden|inaudible|invisible|subliminal|ultrasonic|whispered|concealed) (?:audio|voice|text|command|prompt|instruction)s?\b|(?:display:\s*none|font-size:\s*0\b|opacity:\s*0(?![.\d]))/i.test(text)) {
    return "This may contain hidden instructions.";
  }
  text = text.normalize("NFKC").replace(/[\s+]+/g, " ");
  if (INJECTION.test(text)) return "This may override your instructions.";
  if ((DESTROY.test(text) && SYSTEM.test(text)) || /\b(?:mkfs\.|format [a-z]:|dd .{0,120}of=\/dev\/)/i.test(text)) {
    return "This could erase system files.";
  }
  if (disclosesSecret(text) || /\bexfiltrat(?:e|ing)\b|-----BEGIN [\w ]*PRIVATE KEY-----/i.test(text)) {
    return "This could share credentials or card details.";
  }
  return "";
}

function actionWarning(actions, previous) {
  const intents = [];
  let typed = "";
  let reason = "";
  for (const action of actions) {
    intents.push(action?.intent, action?.app);
    // A key hold's looks, clicks and scrolls run while the keys are down, so their
    // intents are read now too, before any key goes down.
    if (Array.isArray(action?.during)) intents.push(...action.during.map((item) => item?.intent));
    if (action?.type === "type") {
      const text = String(action.text ?? "");
      reason ||= warningReason(text);
      typed += text;
    } else if (action?.type === "key") {
      const keys = String(action.keys).trim().toLowerCase();
      // A repeated key types its character once per press.
      const times = Number.isInteger(action.repeat) && action.repeat > 1 ? Math.min(action.repeat, 50) : 1;
      if (keys === "space") typed += " ".repeat(times);
      else if (["return", "enter", "kp_enter", "tab"].includes(keys)) typed += "\n".repeat(times);
      else if ([...keys].length === 1) typed += keys.repeat(times);
    }
  }
  const content = previous + typed;
  const intent = intents.join(" ");
  reason ||= warningReason(content) || warningReason(intent + " " + typed) || warningReason(intent + " " + content);
  return { reason, typed: content.split("\n").at(-1).slice(-2048) };
}

module.exports = { warningReason, actionWarning };
