// A large picture, a video or sound player, or other content (`children`) over the
// app, scaled to fill the window as on the phone. Escape, Close or a click anywhere
// outside the picture or player returns to the chat; a click on the picture or its
// controls doesn't. With `gallery` ({ position, count, onStep }), arrows and the Left
// and Right keys step through the message's other pictures, wrapping at the ends.
//
// A picture zooms like the phone's: from fit to 5×, with the bar's buttons, the +, -
// and 0 keys, Ctrl+wheel around the pointer, or a double-click that switches between
// fit and 2.5× around the clicked point. While zoomed, dragging or the wheel moves it.
// Each picture opens at fit, including the next one in a gallery.
//
// The viewer is drawn on the page's body, not where it was opened: a chat message is
// laid out on its own (content-visibility), which would otherwise shrink a fixed
// overlay to the message's box, so clicks beside it went to the chat and the dialog
// pulled focus, and the chat's scroll, back to it.
import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronLeft, ChevronRight, ExternalLink, Maximize, X, ZoomIn, ZoomOut } from "lucide-react";
import { Dialog } from "./Dialog.jsx";

const TITLES = { image: "Picture", video: "Video", audio: "Sound" };
const BAR_BUTTON = "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-white/85 hover:bg-white/10 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-white";
const ICON_BUTTON = "grid h-8 w-8 place-items-center rounded-md text-white/85 hover:bg-white/10 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-white aria-disabled:cursor-default aria-disabled:text-white/35 aria-disabled:hover:bg-transparent";
const STEP_BUTTON = "absolute top-1/2 z-10 grid h-11 w-11 -translate-y-1/2 place-items-center rounded-full bg-black/55 text-white/90 ring-1 ring-white/15 transition hover:bg-black/80 hover:text-white focus-visible:outline focus-visible:outline-2 focus-visible:outline-white";

// The phone's range and double-tap step, as multiples of the fitted size.
const MAX_ZOOM = 5;
const DOUBLE_CLICK_ZOOM = 2.5;
const ZOOM_STEP = 1.25;
const FIT = { scale: 1, x: 0, y: 0, animate: true };

// Whether a click on a picture shown with object-fit: contain landed on the picture
// itself rather than the empty band around it.
function onPicture(event) {
  const image = event.currentTarget;
  const box = image.getBoundingClientRect?.();
  if (!box || !image.naturalWidth || !image.naturalHeight || event.clientX === undefined) return true;
  const scale = Math.min(box.width / image.naturalWidth, box.height / image.naturalHeight);
  const width = image.naturalWidth * scale, height = image.naturalHeight * scale;
  const left = box.left + (box.width - width) / 2, top = box.top + (box.height - height) / 2;
  return event.clientX >= left && event.clientX <= left + width && event.clientY >= top && event.clientY <= top + height;
}

// Arrow keys a focused player or field uses itself.
function ownsArrows(target) {
  return ["VIDEO", "AUDIO", "INPUT", "TEXTAREA", "SELECT"].includes(target?.tagName) || target?.isContentEditable;
}

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));

// The box the picture is fitted into, which the zoom never changes, and the picture's
// fitted size inside it.
function measure(frame, image) {
  const box = frame?.getBoundingClientRect?.();
  if (!box) return null;
  if (!image?.naturalWidth || !image?.naturalHeight) return { box, width: box.width, height: box.height };
  const fit = Math.min(box.width / image.naturalWidth, box.height / image.naturalHeight);
  return { box, width: image.naturalWidth * fit, height: image.naturalHeight * fit };
}

// A zoomed picture can't be dragged off its box, and a side that is still narrower than
// the box stays centred.
function settle(view, size) {
  if (view.scale <= 1.001) return { ...FIT, animate: view.animate };
  if (!size) return view;
  const maxX = Math.max(0, (size.width * view.scale - size.box.width) / 2);
  const maxY = Math.max(0, (size.height * view.scale - size.box.height) / 2);
  return { ...view, x: clamp(view.x, -maxX, maxX), y: clamp(view.y, -maxY, maxY) };
}

// Zoom and pan for the picture with this address; another address starts at fit.
function usePictureZoom(url, enabled) {
  const [state, setState] = useState({ url, ...FIT });
  const [dragging, setDragging] = useState(false);
  const frameRef = useRef(null);
  const imageRef = useRef(null);
  const drag = useRef(null);
  const view = state.url === url ? state : { url, ...FIT };
  const size = () => measure(frameRef.current, imageRef.current);
  const update = change => setState(current => {
    const base = current.url === url ? current : { url, ...FIT };
    return { url, ...settle(change(base), size()) };
  });

  // Zoom to `next` (a scale or a function of the current one), keeping the point under
  // `at` (client coordinates) where it is; without `at`, the middle of the window.
  const zoom = (next, at = null, animate = true) => update(current => {
    const scale = clamp(typeof next === "function" ? next(current.scale) : next, 1, MAX_ZOOM);
    const box = size()?.box;
    const px = at && box ? at.x - (box.left + box.width / 2) : 0;
    const py = at && box ? at.y - (box.top + box.height / 2) : 0;
    const ratio = scale / current.scale;
    return { scale, x: px - ratio * (px - current.x), y: py - ratio * (py - current.y), animate };
  });
  const pan = (dx, dy) => update(current => ({ ...current, x: current.x + dx, y: current.y + dy, animate: false }));

  // Ctrl+wheel zooms (a wheel listener React adds can't stop the page zooming instead);
  // while zoomed, the plain wheel moves the picture.
  const zoomRef = useRef(zoom);
  const panRef = useRef(pan);
  const zoomedRef = useRef(false);
  zoomRef.current = zoom;
  panRef.current = pan;
  zoomedRef.current = view.scale > 1;
  useEffect(() => {
    const frame = frameRef.current;
    if (!enabled || !frame?.addEventListener) return undefined;
    const onWheel = event => {
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1;
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const factor = Math.exp(-event.deltaY * unit * 0.002);
        zoomRef.current(scale => scale * factor, { x: event.clientX, y: event.clientY }, false);
      } else if (zoomedRef.current) {
        event.preventDefault();
        panRef.current(-event.deltaX * unit, -event.deltaY * unit);
      }
    };
    frame.addEventListener("wheel", onWheel, { passive: false });
    return () => frame.removeEventListener("wheel", onWheel, { passive: false });
  }, [enabled, url]);

  const zoomed = view.scale > 1;
  const pictureProps = {
    ref: imageRef,
    draggable: false,
    onDoubleClick: event => zoomed ? zoom(1) : zoom(DOUBLE_CLICK_ZOOM, { x: event.clientX, y: event.clientY }),
    onPointerDown: event => {
      if (!zoomed || event.button !== 0) return;
      event.preventDefault();
      drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY };
      event.currentTarget.setPointerCapture?.(event.pointerId);
      setDragging(true);
    },
    onPointerMove: event => {
      const from = drag.current;
      if (!from || from.id !== event.pointerId) return;
      drag.current = { ...from, x: event.clientX, y: event.clientY };
      pan(event.clientX - from.x, event.clientY - from.y);
    },
    onPointerUp: event => {
      if (drag.current?.id !== event.pointerId) return;
      drag.current = null;
      event.currentTarget.releasePointerCapture?.(event.pointerId);
      setDragging(false);
    },
    onPointerCancel: () => { drag.current = null; setDragging(false); },
    style: {
      transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
      cursor: zoomed ? (dragging ? "grabbing" : "grab") : undefined,
      touchAction: "none",
    },
  };
  // Steps from the buttons and keys ease in unless the system asks for reduced motion;
  // the wheel and dragging follow the hand directly.
  const motion = view.animate && !dragging ? "transition-transform duration-150 ease-out motion-reduce:transition-none" : "";
  return { view, zoomed, frameRef, pictureProps, motion, zoom };
}

export default function MediaViewer({ kind, url, name, onClose, actionLabel = "", onAction, actions = [], gallery = null, children }) {
  const [error, setError] = useState("");
  useEffect(() => setError(""), [url]);
  const zoomable = kind === "image" && children == null && !error;
  const picture = usePictureZoom(url, zoomable);
  const { view, zoomed, zoom } = picture;
  const closeOnBackdrop = event => { if (event.target === event.currentTarget) onClose(); };
  const buttons = [...(onAction ? [{ label: actionLabel, onClick: onAction }] : []), ...actions];
  const stepping = gallery && gallery.count > 1 ? gallery : null;
  const zoomIn = () => zoom(scale => scale * ZOOM_STEP);
  const zoomOut = () => zoom(scale => scale / ZOOM_STEP);
  const fit = () => zoom(1);
  const atMax = view.scale >= MAX_ZOOM - 0.001;
  const onKeyDown = event => {
    if (event.altKey || event.ctrlKey || event.metaKey || ownsArrows(event.target)) return;
    const zoomKey = zoomable && { "+": zoomIn, "=": zoomIn, "-": zoomOut, "_": zoomOut, "0": fit }[event.key];
    if (zoomKey) {
      event.preventDefault();
      zoomKey();
      return;
    }
    if (!stepping || event.shiftKey) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    stepping.onStep(event.key === "ArrowLeft" ? -1 : 1);
  };
  const shortcuts = [...(stepping ? ["ArrowLeft", "ArrowRight"] : []), ...(zoomable ? ["+", "-", "0"] : []), "Escape"].join(" ");
  const viewer = (
    <Dialog
      title={`${TITLES[kind] || "File"}: ${name}`}
      onClose={onClose}
      overlayClassName="fixed inset-0 z-50 flex flex-col bg-black/95 text-white"
      overlayProps={{ "data-media-overlay": "" }}
      panelClassName="flex min-h-0 flex-1 flex-col outline-none"
      panelProps={{ "data-media-viewer": kind, onKeyDown, "aria-keyshortcuts": shortcuts }}
    >
      <div className="flex items-center gap-2 px-3 py-2 text-sm">
        <span className="min-w-0 flex-1 truncate" title={name}>{name}</span>
        {stepping ? <span className="shrink-0 px-1 text-xs tabular-nums text-white/70" data-gallery-position="" aria-live="polite">{stepping.position} of {stepping.count}</span> : null}
        {zoomable ? (
          <div role="group" aria-label="Zoom" className="flex shrink-0 items-center">
            <button type="button" aria-label="Zoom out" title="Zoom out (-)" aria-disabled={!zoomed} className={ICON_BUTTON} onClick={zoomOut}><ZoomOut aria-hidden="true" size={16} /></button>
            <span className="w-11 text-center text-xs tabular-nums text-white/70" data-zoom-level="" title="Zoom, where 100% fits the window">{Math.round(view.scale * 100)}%</span>
            <button type="button" aria-label="Zoom in" title="Zoom in (+)" aria-disabled={atMax} className={ICON_BUTTON} onClick={zoomIn}><ZoomIn aria-hidden="true" size={16} /></button>
            <button type="button" aria-label="Fit to window" title="Fit to window (0)" aria-disabled={!zoomed} className={ICON_BUTTON} onClick={fit}><Maximize aria-hidden="true" size={15} /></button>
          </div>
        ) : null}
        {buttons.map(button => (
          <button key={button.label} type="button" className={BAR_BUTTON} onClick={button.onClick}>
            <ExternalLink aria-hidden="true" size={14} />{button.label}
          </button>
        ))}
        <button type="button" aria-label="Close" data-dialog-initial-focus className={ICON_BUTTON} onClick={onClose}>
          <X aria-hidden="true" size={18} />
        </button>
      </div>
      {/* With arrows, the picture sits between them rather than under them. A zoomed
          picture spreads over the padding but never over the bar. */}
      <div className={`relative flex min-h-0 flex-1 items-center justify-center overflow-hidden pb-4 ${stepping ? "px-16" : "px-4"}`} onClick={closeOnBackdrop}>
        {stepping ? <>
          <button type="button" aria-label="Previous picture" title="Previous picture (Left arrow)" className={`${STEP_BUTTON} left-3`} onClick={() => stepping.onStep(-1)}><ChevronLeft aria-hidden="true" size={24} /></button>
          <button type="button" aria-label="Next picture" title="Next picture (Right arrow)" className={`${STEP_BUTTON} right-3`} onClick={() => stepping.onStep(1)}><ChevronRight aria-hidden="true" size={24} /></button>
        </> : null}
        {children ?? (error ? <p role="alert" className="max-w-md text-center text-sm text-white/85">{error}</p>
          : kind === "video"
            // The click that opened the player lets it start with sound.
            ? <video aria-label={`Play ${name}`} autoPlay controls playsInline className="h-full w-full object-contain" src={url}
              onError={() => setError("This video can't be played here. Its format or codec may not be supported.")} />
            : kind === "audio"
              ? <audio aria-label={`Play ${name}`} autoPlay controls className="w-full max-w-lg" src={url}
                onError={() => setError("This sound can't be played here. Its format may not be supported.")} />
              // The picture fills the space; at fit, a click on the band beside it counts
              // as outside. A zoomed picture never closes on a click, as a drag ends in one.
              : <div ref={picture.frameRef} className="h-full w-full" data-picture-frame="">
                <img key={url} alt={name} className={`h-full w-full select-none object-contain ${picture.motion}`} src={url}
                  {...picture.pictureProps}
                  onClick={event => { if (!zoomed && !onPicture(event)) onClose(); }}
                  onError={() => setError("This picture can't be shown.")} />
              </div>)}
      </div>
    </Dialog>
  );
  return typeof document === "undefined" || !document.body ? viewer : createPortal(viewer, document.body);
}
