import { Plus } from "lucide-react";
import RemPicture from "./RemPicture.jsx";
import { pictureSkin, workingWords } from "../lib/rems.js";

// What a picture in the strip shows, by where the strip is: the chat's messages, the side
// pane's objectives and tasks, or the settings pane's Rem.
const LABELS = {
  messages: { only: name => `Show only ${name}'s messages`, every: "Show every Rem's messages" },
  work: { only: name => `Show only ${name}'s objectives and tasks`, every: "Show every Rem's objectives and tasks" },
  settings: { only: name => `Show ${name}'s settings`, every: "Show every Rem" },
};

// Every Rem's picture with its name under it. The chat, the side pane and the settings pane
// each show one, and all three follow the same choice (setRemFilter): clicking a Rem shows
// only that Rem there and in the other two; clicking it again shows everyone. Without
// onSelect (only the default Rem, in the chat) the pictures are there to look at.
// [working] is how many things each Rem is working on, by id (workingCounts). A Rem with work
// going, or replying in the chat, pulses in its own skin colour; the number sits over its
// picture and is in its accessible name, since nothing else says it.
export default function RemStrip({ rems = [], selected = null, replying = [], working = {}, onSelect = null, onAdd, shows = "messages", className = "" }) {
  if (!rems.length || (rems.length < 2 && !onAdd && onSelect)) return null;
  const busy = new Set(replying.map(rem => rem.id));
  const words = LABELS[shows] || LABELS.messages;
  return (
    <div className={`rem-strip ${className}`.trim()} role="toolbar" aria-label="Rems">
      {rems.map(rem => {
        const active = selected === rem.id;
        const count = working[rem.id] || 0;
        const doing = workingWords(count);
        const who = doing ? `${rem.name}, ${doing}` : rem.name;
        const label = onSelect ? `${who}. ${active ? words.every : words.only(rem.name)}` : who;
        const picture = <>
          <span className="rem-strip-picture" style={{ "--rem-skin": pictureSkin(rem.picture) }}>
            <RemPicture rem={rem} size={30} />
            {count ? <span className="rem-strip-count" aria-hidden="true">{count > 99 ? "99+" : count}</span> : null}
          </span>
          <span className="rem-strip-name">{rem.name}</span>
        </>;
        const shared = {
          className: "rem-strip-item",
          title: label,
          "data-rem": rem.id,
          "data-working": count || undefined,
          "data-busy": count > 0 || busy.has(rem.id) || undefined,
        };
        if (!onSelect) return <span key={rem.id} role="img" aria-label={label} {...shared}>{picture}</span>;
        return (
          <button key={rem.id} type="button" aria-pressed={active} aria-label={label} onClick={() => onSelect(active ? null : rem.id)} {...shared}>
            {picture}
          </button>
        );
      })}
      {onAdd ? (
        <button type="button" className="rem-strip-add" onClick={onAdd} aria-label="Add a Rem" title="Add a Rem in Settings › Rem › Rems">
          <Plus size={14} aria-hidden="true" />
        </button>
      ) : null}
    </div>
  );
}

// The small name tag on an objective or task in the side pane: who is responsible for it.
export function RemBadge({ rem }) {
  if (!rem) return null;
  return <span className="rem-badge" data-rem={rem.id} title={`${rem.name}'s`}>
    <RemPicture rem={rem} size={11} /><span>{rem.name}</span>
  </span>;
}
