import { useLayoutEffect, useRef, useState } from "react";
import { Check, ChevronDown, ChevronUp, Lock, LockOpen, Shuffle, Undo2 } from "lucide-react";
import { pictureChoices, picturePixels, pictureSwatch, startingPictures } from "../lib/remPicture.js";
import { isAddedRem, remPictureFields } from "../lib/rems.js";
import { useRovingChoice } from "../lib/useRovingChoice.js";
import RemPicture from "./RemPicture.jsx";
import "./RemPictureEditor.css";

const labels = { face: "Face", ears: "Ears", fur: "Fur", background: "Background" };
const parts = Object.keys(labels);
const title = value => value[0].toUpperCase() + value.slice(1);

function describe({ picture, picture_parts: parts }) {
  return picturePixels(parts)
    ? `${parts.face} face, ${parts.ears} ears, ${parts.fur} fur, ${parts.background} background`
    : `${picture} fur`;
}

function initialParts(rem) {
  if (picturePixels(rem.picture_parts)) return rem.picture_parts;
  const fur = pictureChoices.fur.includes(rem.picture) ? rem.picture : pictureChoices.fur[0];
  return { version: 1, face: "cheerful", ears: "round", fur, background: fur };
}

function Preview({ label, rem, size }) {
  return <div className="flex flex-col items-center gap-2 text-xs text-muted" role="img" aria-label={`${label}, ${describe(rem)}`}>
    <RemPicture rem={rem} size={size} />
    {label}
  </div>;
}

function samePicture(a, b) {
  return parts.every(part => a[part] === b[part]);
}

function sameSavedPicture(a, b) {
  return a.picture === b.picture &&
    ["version", ...parts].every(key => a.picture_parts?.[key] === b.picture_parts?.[key]);
}

function StartingPictures({ draft, setDraft, saving, sources, children }) {
  const toggle = useRef(null);
  const [expanded, setExpanded] = useState(false);
  const Chevron = expanded ? ChevronUp : ChevronDown;
  const selected = startingPictures.find(picture => samePicture(picture.picture_parts, draft));
  const onSelect = picture => setDraft(picture.picture_parts);
  const choice = useRovingChoice({ keys: startingPictures, selected, onSelect, busy: saving });
  return <div className="space-y-2">
    <div className="flex flex-wrap items-center justify-between gap-2 font-medium">
      Starting pictures
      {sources.length > 0 && <button type="button" ref={toggle} aria-expanded={expanded}
        className="inline-flex items-center gap-1 rounded text-brand hover:underline" onClick={() => setExpanded(!expanded)}>
        Copy from a Rem<Chevron size={16} aria-hidden="true" />
      </button>}
      {children}
    </div>
    {expanded && sources.length > 0 && <div role="group" aria-label="Copy from a Rem" className="flex flex-wrap gap-2">
      {sources.map(source => (
        <button type="button" key={source.id} aria-description={describe(source)}
          className="rem-picture-preset rem-picture-start rem-picture-source" onClick={() => {
            setDraft({ ...source.picture_parts });
            setExpanded(false);
            toggle.current.focus();
          }}>
          <RemPicture rem={source} size={32} />
          <span className="min-w-0 break-words">{source.name}</span>
        </button>
      ))}
    </div>}
    <div role="radiogroup" aria-label="Starting pictures" className="grid grid-cols-3 gap-2">
      {startingPictures.map(picture => (
        <button key={picture.name} type="button" role="radio" aria-checked={picture === selected}
          aria-description={describe(picture)} className="rem-picture-preset rem-picture-start" disabled={saving}
          onClick={() => onSelect(picture)} {...choice(picture)}>
          <RemPicture rem={picture} size={44} />
          {picture.name}
        </button>
      ))}
    </div>
  </div>;
}

function Options({ part, draft, setDraft, saving, locked, toggleLock, shuffle }) {
  const keys = pictureChoices[part];
  const selected = draft[part];
  const swatches = part === "fur" || part === "background";
  const onSelect = value => setDraft({ ...draft, [part]: value });
  const choice = useRovingChoice({ keys, selected, onSelect, busy: saving });
  const LockIcon = locked ? Lock : LockOpen;
  return <div className="space-y-1">
    <div className="flex items-center gap-1 font-medium">
      <span className="mr-auto">{labels[part]}{swatches && <span className="ml-2 text-muted">{title(selected)}</span>}</span>
      <button type="button" className="rem-picture-tool" title={`Shuffle ${part}`} aria-label={`Shuffle ${part}`}
        disabled={saving || locked} onClick={() => shuffle([part])}>
        <Shuffle size={16} aria-hidden="true" />
      </button>
      <button type="button" className="rem-picture-tool" title={`${locked ? "Unlock" : "Lock"} ${part}`}
        aria-label={`Lock ${part}`} aria-pressed={locked} disabled={saving} onClick={toggleLock}>
        <LockIcon size={16} aria-hidden="true" />
      </button>
    </div>
    <div role="radiogroup" aria-label={labels[part]} className={swatches ? "rem-picture-swatches" : "grid grid-cols-3 gap-2"}>
      {keys.map(value => (
        <button key={value} type="button" role="radio" aria-label={title(value)} title={title(value)} aria-checked={selected === value}
          className={swatches ? "rems-picture-choice relative" : "rem-picture-preset"} disabled={saving}
          onClick={() => onSelect(value)} {...choice(value)}>
          {swatches ? <>
            <span className="block size-7 rounded-full" style={{ backgroundColor: pictureSwatch(part, value) }} />
            {value === selected && <Check aria-hidden="true" size={15} strokeWidth={3}
              className="absolute -bottom-0.5 -right-0.5 rounded-full bg-brand-solid p-0.5 text-on-brand" />}
          </> : <>
            <RemPicture rem={{ picture_parts: { ...draft, [part]: value } }} size={40} />
            {title(value)}
          </>}
        </button>
      ))}
    </div>
  </div>;
}

export default function RemPictureEditor({ rem, rems, revision, onSave, onDismiss }) {
  const dialog = useRef(null);
  const adding = revision === undefined;
  const [initial] = useState(() => adding ? { picture: rem.picture, picture_parts: initialParts(rem) } : remPictureFields(rem));
  const [picture, setPicture] = useState(initial);
  // Editing any part starts a custom picture. Until then keep the exact saved artwork.
  const draft = initialParts(picture);
  const setDraft = choices => setPicture({ picture: choices.fur, picture_parts: choices });
  const [beforeShuffle, setBeforeShuffle] = useState(null);
  const [locked, setLocked] = useState({});
  const available = parts.filter(part => !locked[part]);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  const changed = !adding && !sameSavedPicture(initial, rem);
  const previousPicture = !adding && rem.previous_picture;
  const others = rems.filter(other => other.id !== rem.id && isAddedRem(other));
  const sources = adding ? others.filter(other => picturePixels(other.picture_parts)) : [];
  const pictures = others.map(other => ({ name: other.name, parts: initialParts(other) }));
  const pictureMatch = choices => pictures.find(other => samePicture(other.parts, choices));
  const match = pictureMatch(draft);

  useLayoutEffect(() => {
    const node = dialog.current;
    node.showModal();
    node.querySelector('[aria-expanded], [aria-checked="true"]').focus();
    return () => node.close();
  }, []);

  function shuffle(categories) {
    // At most 2 × 2 × 7 × 7 pictures change every requested part.
    let eligible = [draft];
    for (const part of categories) {
      const alternatives = pictureChoices[part].filter(value => value !== draft[part]);
      eligible = eligible.flatMap(candidate => alternatives.map(value => ({ ...candidate, [part]: value })));
    }
    const unused = eligible.filter(candidate => !pictureMatch(candidate));
    const pool = unused.length ? unused : eligible;
    setBeforeShuffle(picture);
    setDraft(pool[Math.floor(Math.random() * pool.length)]);
  }

  function restore(saved) {
    setPicture(saved);
    setBeforeShuffle(null);
  }

  async function submit() {
    if (adding) {
      onSave(picture);
      onDismiss();
      return;
    }
    setSaving(true);
    setFailed(false);
    const change = picture.picture_parts ? picture : { colour_only_picture: picture.picture };
    if (await onSave({ ...change, revision })) onDismiss();
    else {
      setSaving(false);
      setFailed(true);
    }
  }

  return <dialog ref={dialog} aria-label="Edit picture" aria-modal="true" className="rem-picture-editor"
    onCancel={event => { event.preventDefault(); if (!saving) onDismiss(); }}>
    <header className="flex items-baseline gap-3 border-b border-line px-5 py-4">
      <h2 className="text-base font-semibold">Edit picture</h2>
      <span className="truncate text-sm text-muted">{rem.name}</span>
    </header>
    <div className="rem-picture-body">
      <div className="rem-picture-previews">
        <div className="rem-picture-portraits">
          {changed && <Preview label="Saved" rem={rem} size={96} />}
          <Preview label={changed ? "Your draft" : "Preview"} rem={picture} size={changed ? 96 : 160} />
        </div>
        <Preview label="In chat" rem={picture} size={26} />
        <p role="status" className="min-h-4 w-full break-words px-3 text-center text-xs text-muted">
          {match && `${match.name} uses this picture too.`}
        </p>
        <div className="rem-picture-actions">
          <button type="button" disabled={saving || !available.length} onClick={() => shuffle(available)}>
            <Shuffle size={16} aria-hidden="true" />Shuffle
          </button>
          <button type="button" disabled={saving || !beforeShuffle} onClick={() => restore(beforeShuffle)}>
            <Undo2 size={15} aria-hidden="true" />Undo shuffle
          </button>
          <button type="button" disabled={saving || sameSavedPicture(picture, initial)}
            onClick={() => restore(initial)}>Reset</button>
        </div>
      </div>
      <div className="rem-picture-choices">
        <StartingPictures draft={draft} setDraft={setDraft} saving={saving} sources={sources}>
          {previousPicture && <button type="button" className="rem-picture-preset rem-picture-start rem-picture-previous"
            aria-description={describe(previousPicture)} aria-pressed={sameSavedPicture(picture, previousPicture)}
            disabled={saving} onClick={() => restore(remPictureFields(previousPicture))}>
            <RemPicture rem={previousPicture} size={28} />
            Previous picture
          </button>}
        </StartingPictures>
        {parts.map(part => <Options key={part} part={part} draft={draft} setDraft={setDraft} saving={saving}
          locked={!!locked[part]} toggleLock={() => setLocked({ ...locked, [part]: !locked[part] })} shuffle={shuffle} />)}
      </div>
    </div>
    <footer className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">
      <div className="min-w-0 flex-1 text-balance empty:hidden">
        {changed && <p role="alert">The saved picture changed. Which one do you want to keep?</p>}
        {failed && <p role="alert" className="text-danger">Couldn’t save the picture. Your draft is still here.</p>}
      </div>
      <button type="button" className="rounded-md border border-line px-3 py-2" disabled={saving} onClick={onDismiss}>
        {changed ? "Keep saved" : "Cancel"}
      </button>
      <button type="button" className="rounded-md bg-brand-solid px-4 py-2 font-medium text-on-brand disabled:opacity-50"
        disabled={saving} onClick={submit}>{saving ? "Saving…" : changed ? "Save mine" : adding ? "Use picture" : "Save"}</button>
    </footer>
  </dialog>;
}
