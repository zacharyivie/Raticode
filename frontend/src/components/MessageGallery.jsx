// The pictures of one chat message, viewed as a set: opening any of them shows it in
// the picture viewer with previous and next arrows (and the Left and Right keys) that
// step through the message's other pictures in the order they appear, wrapping at the
// ends. A picture joins once its preview has loaded; one that can't be shown is left out.
// Outside a MessageGallery, useGalleryPicture returns null and the picture opens alone.
import { createContext, useCallback, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import MediaViewer from "./MediaViewer.jsx";

const GalleryContext = createContext(null);

// Pictures in the order they appear on the page.
function inPageOrder(entries) {
  return entries.sort((a, b) => {
    const first = a.node(), second = b.node();
    if (!first || !second || first === second || typeof first.compareDocumentPosition !== "function") return 0;
    return first.compareDocumentPosition(second) & 4 ? -1 : 1; // Node.DOCUMENT_POSITION_FOLLOWING
  });
}

export function MessageGallery({ children }) {
  const pictures = useRef(new Map());
  const [shown, setShown] = useState(null);
  // A picture that loads or goes away while the viewer is open changes the count.
  const [, setVersion] = useState(0);
  const openRef = useRef(null);
  openRef.current = shown;
  const api = useMemo(() => ({
    add(key, picture) {
      pictures.current.set(key, { ...picture, key });
      if (openRef.current) setVersion(value => value + 1);
      return () => {
        if (pictures.current.get(key)?.url !== picture.url) return;
        pictures.current.delete(key);
        if (openRef.current) setVersion(value => value + 1);
      };
    },
    open: key => setShown(key),
  }), []);
  const close = useCallback(() => setShown(null), []);
  const list = shown ? inPageOrder([...pictures.current.values()]) : [];
  const index = list.findIndex(picture => picture.key === shown);
  const current = index >= 0 ? list[index] : null;
  return <GalleryContext.Provider value={api}>
    {children}
    {current ? <MediaViewer kind="image" url={current.url} name={current.name} actions={current.actions(close)} onClose={close}
      gallery={{ position: index + 1, count: list.length, onStep: step => setShown(list[(index + step + list.length) % list.length].key) }} /> : null}
  </GalleryContext.Provider>;
}

// Adds a picture to the message's gallery while `url` is set. `node` is a ref to its
// element (for the order), `actions(close)` the viewer's buttons for it. Returns a function
// that opens the gallery at this picture, or null outside a gallery or before it loads.
export function useGalleryPicture({ url, name, node, actions }) {
  const gallery = useContext(GalleryContext);
  const key = useId();
  const actionsRef = useRef(actions);
  actionsRef.current = actions;
  useEffect(() => {
    if (!gallery || !url) return undefined;
    return gallery.add(key, { url, name, node: () => node.current, actions: close => actionsRef.current?.(close) || [] });
  }, [gallery, key, url, name, node]);
  return gallery && url ? () => gallery.open(key) : null;
}
