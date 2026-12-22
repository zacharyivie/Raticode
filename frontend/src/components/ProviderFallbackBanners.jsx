import { useState } from "react";
import { remById } from "../lib/rems.js";
import { SET_FALLBACKS_BUTTON, STOP_BUTTON, TRY_AGAIN_BUTTON, fallbackLine, openFallbackSettings, stoppedLine } from "../lib/providerFallbacks.js";
import { startSelfWorkNow } from "../lib/remKanban.js";
import { refreshRemHome, stopUsingFallback } from "../lib/remHomeStore.js";

// A Rem whose provider broke: the fallback standing in, with time left and the button that
// ends it, or why its self-work stopped and when it starts again. With a Rem picked, only
// that Rem's show.
export default function ProviderFallbackBanners({ items = [], rems, filter, added, now }) {
  const shown = items.filter(item => !filter || item.rem_id === filter);
  return shown.map(item => {
    const name = added ? remById(rems, item.rem_id).name : "";
    return item.kind === "fallback"
      ? <div key={`${item.rem_id}-fallback`} role="status" className="rem-home-notice rem-fallback-banner" data-tone="attention" data-fallback-rem={item.rem_id}>
          <span>{fallbackLine(item, now, name)}</span>
          <button type="button" className="rem-fallback-stop" onClick={() => void stopUsingFallback(item.rem_id)}>{STOP_BUTTON}</button>
        </div>
      : <StoppedBanner key={`${item.rem_id}-stopped`} item={item} name={name} now={now} />;
  });
}

// Try again now starts that Rem's self-work now, as Start now does, and the banner goes on
// the next poll once the backend lifts the stop. A Rem with no fallback providers also gets
// the way to set some. A refused start says why here.
function StoppedBanner({ item, name, now }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const tryAgain = async () => {
    setBusy(true);
    setError("");
    try { await startSelfWorkNow(item.rem_id); }
    catch (failure) { setError(`Couldn't start self-work: ${failure.message || "the computer refused it."}`); }
    finally { setBusy(false); void refreshRemHome(); }
  };
  return <div role="status" className="rem-home-notice rem-stopped-banner" data-tone="attention" data-stopped-rem={item.rem_id}>
    <span>{stoppedLine(item, name, now)}{error ? <strong role="alert" className="rem-stopped-error">{error}</strong> : null}</span>
    <div className="rem-stopped-actions">
      <button type="button" className="rem-stopped-retry" disabled={busy} onClick={() => void tryAgain()}
        title={`Start ${name || "Rem"}'s self-work now and try its provider again`}>{TRY_AGAIN_BUTTON}</button>
      {item.has_fallbacks ? null
        : <button type="button" className="rem-fallback-stop" onClick={() => openFallbackSettings(item.rem_id)}
            title={`Open ${name || "Rem"}'s settings at Fallback providers`}>{SET_FALLBACKS_BUTTON}</button>}
    </div>
  </div>;
}
