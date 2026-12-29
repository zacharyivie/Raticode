import { useState } from "react";
import { Hand, Play } from "lucide-react";
import { continueRemComputer } from "../lib/remHomeStore.js";

// Under Rem's line about RT Computer Use's goal: what only the user can do, or what went wrong,
// and Continue, which goes on with the same goal where it stopped (rem_computer_goals.py). The
// words come from the screen, so they show as plain text, never as Markdown or links. Once the
// goal went on, a muted line says so in Continue's place.
export function RemComputerStep({ messageId, card }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const open = card.open === true;
  if (!open && !card.step && !card.note) return null;
  const press = async () => {
    setBusy(true);
    setError("");
    const result = await continueRemComputer(messageId);
    setBusy(false);
    if (!result.ok) setError(result.message);
  };
  return <div className="rem-computer-step" role="group" aria-label={card.label || "RT Computer Use"} data-open={open || undefined}>
    {card.step ? <>
      <p className="rem-computer-step-label"><Hand size={13} aria-hidden="true" />{card.label}</p>
      <p className="rem-computer-step-text">{card.step}</p>
    </> : null}
    {open ? <button type="button" className="rem-button" data-variant="primary" disabled={busy} onClick={() => void press()} title="RT Computer Use goes on with the same request, where it stopped">
      <Play size={13} aria-hidden="true" />{busy ? "Continuing…" : "Continue"}
    </button> : card.note ? <p className="rem-computer-step-note">{card.note}</p> : null}
    {error ? <p className="rem-computer-step-error" role="alert">{error}</p> : null}
  </div>;
}
