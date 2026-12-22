import { ShieldAlert } from "lucide-react";
import { phoneLockNotice } from "../lib/phoneLocks.js";

// The notice at the top of the window while the suspicious-request guard holds a
// paired phone or desktop locked (lib/phoneLocks.js). Review opens Settings > Devices.
export default function LockedDeviceNotice({ locks, onReview }) {
  if (!locks?.length) return null;
  return <div role="alert" aria-label={locks.every(lock => lock.desktop) ? "Locked desktop" : "Locked phone"} className="flex shrink-0 items-center gap-2 border-b border-red-300 bg-red-50 px-3 py-1.5 text-xs text-ink dark:bg-red-950">
    <ShieldAlert aria-hidden="true" className="shrink-0 text-red-700 dark:text-red-300" size={14} />
    <span className="min-w-0 flex-1">{phoneLockNotice(locks)}</span>
    <button className="rounded-md bg-brand-solid px-2.5 py-1 font-semibold text-on-brand hover:opacity-90" type="button" onClick={onReview}>Review</button>
  </div>;
}
