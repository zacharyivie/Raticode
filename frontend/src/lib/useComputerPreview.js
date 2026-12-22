import { useEffect, useState } from "react";

// RT Computer Use is a Feature Preview the desktop backend reads at startup; its switch
// shows only while the preview is on (and stays visible while a thread still has it on).
export function useComputerPreview(enabled = true) {
  const bridge = globalThis.window?.goferDesktop?.features;
  const [on, setOn] = useState(false);
  useEffect(() => {
    let live = true;
    if (enabled && bridge) void bridge.get().then((features) => { if (live) setOn(features?.["computer-use"] === true); }).catch(() => {});
    return () => { live = false; };
  }, [bridge, enabled]);
  return enabled && on;
}
