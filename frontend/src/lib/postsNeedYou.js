import { useEffect, useState } from "react";
import { listPosts, postsNeedYouCount } from "./socialApi.js";

// The count on the Posts rail button: posts waiting for the user's approval, plus posts in
// Due now or Problems (postsNeedYouCount). The Posts view refreshes only while it is open,
// so the rail reads the post list on its own while Posts is in the rail and the window is
// visible. The app icon badge stays Rem's.

const POSTS_NEED_YOU_POLL_MS = 30_000;

const listeners = new Set();

// Read the count again now, after the Posts view approved, declined or changed a post.
export function refreshPostsNeedYou() {
  for (const listener of listeners) listener();
}

const hidden = () => typeof document !== "undefined" && document.visibilityState === "hidden";

// `active` is false while Posts isn't in the rail; then nothing is requested and the count is 0.
export function usePostsNeedYou(active) {
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!active) {
      setCount(0);
      return undefined;
    }
    let stopped = false;
    let latest = 0;
    const read = async () => {
      if (hidden()) return;
      const asked = ++latest;
      let next = 0;
      try {
        next = postsNeedYouCount((await listPosts())?.posts);
      } catch {
        // Unreachable or turned off in the backend: show no count rather than an old one.
      }
      if (!stopped && asked === latest) setCount(next);
    };
    void read();
    const timer = setInterval(() => void read(), POSTS_NEED_YOU_POLL_MS);
    const onVisible = () => { if (!hidden()) void read(); };
    if (typeof document !== "undefined") document.addEventListener?.("visibilitychange", onVisible);
    listeners.add(read);
    return () => {
      stopped = true;
      clearInterval(timer);
      if (typeof document !== "undefined") document.removeEventListener?.("visibilitychange", onVisible);
      listeners.delete(read);
    };
  }, [active]);
  return count;
}

// "1 needs you", "3 need you".
export const postsNeedYouText = count => `${count} ${count === 1 ? "needs" : "need"} you`;
