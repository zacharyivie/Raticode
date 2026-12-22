import { useEffect, useMemo } from "react";
import { ArrowLeft } from "lucide-react";
import { connectRemHome, setRemFilter, useRemHome } from "../lib/remHomeStore.js";
import { workingCounts } from "../lib/remHome.js";
import { hasAddedRems, remById, replyingRems } from "../lib/rems.js";
import { useProviderSettingsCapabilities } from "../lib/useProviderSettingsCapabilities.js";
import RemPicture from "./RemPicture.jsx";
import RatFaceIcon from "./RatFaceIcon.jsx";
import RemStrip from "./RemStrip.jsx";
import SettingsSkeleton from "./SettingsSkeleton.jsx";
import { RemProfile, useRemsListing } from "./RemsSettings.jsx";
import SelfWorkSettings from "./SelfWorkSettings.jsx";
import FallbackProviders from "./FallbackProviders.jsx";
import "./RemHome.css";
// Its folding groups, controls and selects look as they do in Settings.
import "./SettingsPopover.css";

// One Rem's settings, in the right pane beside Rem's chat in place of the threads: everything
// that belongs to that Rem rather than to every Rem. Its projects, self-work, max threads,
// limits, allowance use and when to stop; for an added Rem also its name, picture, what it's
// for, models and accounts, and Remove. The pictures at the top are the same choice as the
// chat's and the side pane's (setRemFilter), so picking Cody here shows Cody in all three.
// Settings that apply to every Rem stay in Settings › Rem. The back arrow shows the threads.
export default function RemSettingsPane({ onBack, onAddRem = null, chatEnabled = true }) {
  const store = useRemHome();
  const working = useMemo(() => workingCounts(store.tasks), [store.tasks]);
  useEffect(() => connectRemHome(), []);
  const added = hasAddedRems(store.rems);
  const filter = store.rems.some(rem => rem.id === store.remFilter) ? store.remFilter : null;
  // With only Rem, its settings show; with several, the one picked.
  const rem = filter ? remById(store.rems, filter) : added ? null : remById(store.rems, "rem");
  return <section className="rem-settings-pane settings-popover" aria-label={rem ? `${rem.name}'s settings` : "Rem settings"} data-testid="rem-settings-pane">
    <header className="rem-settings-pane-header">
      <button type="button" className="rem-home-search" aria-label="Back to threads" title="Back to threads" onClick={onBack}><ArrowLeft size={17} aria-hidden="true" /></button>
      <span className="rem-settings-pane-face">{rem ? <RemPicture rem={rem} size={22} /> : <RatFaceIcon size={20} />}</span>
      <h2>{rem ? `${rem.name}'s settings` : "Rem settings"}</h2>
    </header>
    <RemStrip rems={store.rems} selected={filter} shows="settings" className="rem-settings-pane-strip" replying={replyingRems(store.conversation, store.rems)} working={working}
      onSelect={setRemFilter} onAdd={onAddRem} />
    <div className="rem-settings-pane-body">
      {rem ? <OneRem key={rem.id} rem={rem} chatEnabled={chatEnabled} /> : <p className="rem-settings-pane-hint" role="status">Pick a Rem above to see its settings. The chat and the side pane show the same Rem.</p>}
    </div>
  </section>;
}

function OneRem({ rem, chatEnabled }) {
  if (rem.default) {
    return <div className="space-y-3" data-rem="rem">
      <p className="text-[11px] text-muted">The default Rem is always named Rem. It handles everything no other Rem has, routes requests to the Rem that fits, and answers quick questions about every project. Its models and accounts are Rem&rsquo;s defaults for every Rem, in Settings › Rem.</p>
      <DefaultRemFallbacks />
      <SelfWorkSettings chatEnabled={chatEnabled} remId="rem" name="Rem" />
    </div>;
  }
  return <AddedRem rem={rem} chatEnabled={chatEnabled} />;
}

// The default Rem's fallback providers, from its row of the Rems listing.
function DefaultRemFallbacks() {
  const { view, error, save } = useRemsListing();
  const listed = view?.rems?.find(item => item.id === "rem") || null;
  return <>
    {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
    {listed ? <FallbackProviders rem={listed} view={view} save={change => save("rem", change)} /> : null}
  </>;
}

// An added Rem: its profile from the Rems listing, then its projects and self-work.
function AddedRem({ rem, chatEnabled }) {
  const providerState = useProviderSettingsCapabilities(true);
  const { view, error, save, remove } = useRemsListing();
  const listed = view?.rems?.find(item => item.id === rem.id) || null;
  return <div className="space-y-3" data-rem={rem.id}>
    {error ? <p role="alert" className="text-xs text-red-600">{error}</p> : null}
    {listed ? <RemProfile rem={listed} view={view} providerState={providerState} save={change => save(rem.id, change)}
      onRemove={async () => { if (await remove(rem.id)) setRemFilter(null); }} />
      : view ? null : <SettingsSkeleton label="Loading…" rows={2} />}
    {listed ? <FallbackProviders rem={listed} view={view} save={change => save(rem.id, change)} /> : null}
    <SelfWorkSettings chatEnabled={chatEnabled} remId={rem.id} name={rem.name} />
  </div>;
}
