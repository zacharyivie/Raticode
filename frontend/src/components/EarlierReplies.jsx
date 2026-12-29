import { useLayoutEffect, useRef, useState } from "react";
import { beforeReply } from "../lib/remConversations.js";
import { loadConversationThread } from "../lib/remHomeStore.js";
import { readingPlace, restoreReadingPlace } from "../lib/remScroll.js";

// Both conversation views insert pages below the root. Keep the first visible
// reply in place while the new rows and their pictures lay out above it.
export default function EarlierReplies({ root, replies, thread, scrollRef, pinned, as: Row = "div" }) {
  const before = beforeReply(thread, replies);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const place = useRef(null);
  useLayoutEffect(() => {
    const stream = scrollRef.current;
    if (!stream || !place.current) return;
    const release = () => { place.current = null; };
    const restore = () => {
      if (!place.current || pinned.current || Date.now() > place.current.until) release();
      else restoreReadingPlace(stream, place.current);
    };
    restore();
    if (!place.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(restore);
    if (stream.firstElementChild) observer.observe(stream.firstElementChild);
    const events = ["wheel", "touchstart", "pointerdown", "keydown"];
    events.forEach(event => stream.addEventListener(event, release));
    return () => {
      observer.disconnect();
      events.forEach(event => stream.removeEventListener(event, release));
    };
  }, [before, loading, scrollRef, pinned]);

  if (before === null && !loading) return null;
  const load = async () => {
    const stream = scrollRef.current;
    setLoading(true);
    try {
      const loaded = await loadConversationThread(root.id, before, () => {
        // The reader may have scrolled during the request.
        if (scrollRef.current !== stream) return;
        pinned.current = false;
        place.current = readingPlace(stream, Date.now(), root.id);
      });
      setFailed(!loaded);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };
  return <Row className="rem-earlier">
    <button type="button" onClick={load} disabled={loading} aria-busy={loading || undefined}>
      {loading ? "Loading earlier replies…" : failed ? "Retry loading earlier replies" : "Load earlier replies"}
    </button>
  </Row>;
}
