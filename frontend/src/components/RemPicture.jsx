import { useCallback, useId } from "react";
import face from "../assets/rem-options/display/indigo-android-open-face-128.png";
import { pictureFilter } from "../lib/rems.js";
import { picturePixels } from "../lib/remPicture.js";
import "./RemHome.css";

function LayeredPicture({ art, size }) {
  const draw = useCallback(canvas => {
    if (!canvas) return;
    // Sample the whole image for tiny badges. Direct CSS scaling of a canvas
    // can skip the eyes and whiskers entirely at 11px.
    const source = new OffscreenCanvas(art.size, art.size);
    source.getContext("2d").putImageData(new ImageData(art.pixels, art.size), 0, 0);
    const side = Math.round(size * window.devicePixelRatio);
    canvas.width = canvas.height = side;
    const context = canvas.getContext("2d");
    context.imageSmoothingEnabled = side < art.size * 2;
    context.imageSmoothingQuality = "high";
    context.drawImage(source, 0, 0, side, side);
  }, [art, size]);
  return <canvas ref={draw} style={{ width: size, height: size }} />;
}

// Keep the original sprite, colour filter and theme background for colour-only pictures.
function LegacyPicture({ picture, size }) {
  const keyId = `rem-picture-key-${useId()}`;
  const colour = pictureFilter(picture);
  return (
    <>
      <svg width="0" height="0" className="rem-avatar-filter" focusable="false">
        <defs>
          <filter id={keyId} colorInterpolationFilters="sRGB" x="0" y="0" width="100%" height="100%">
            <feColorMatrix in="SourceGraphic" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  10.625 10.625 10.625 0 -3.75" result="foreground" />
            <feComposite in="SourceGraphic" in2="foreground" operator="in" />
          </filter>
        </defs>
      </svg>
      <img alt="" draggable={false} src={face} width={size} height={size} style={{ filter: `url(#${keyId})${colour ? ` ${colour}` : ""}` }} />
    </>
  );
}

export default function RemPicture({ rem, size = 28, className = "" }) {
  const art = picturePixels(rem?.picture_parts);
  const picture = art ? rem.picture_parts.fur : rem?.picture || "rem";
  return (
    <span aria-hidden="true" className={`rem-picture ${className}`} data-picture={picture} style={{ width: size, height: size }}>
      {art ? <LayeredPicture art={art} size={size} /> : <LegacyPicture picture={picture} size={size} />}
    </span>
  );
}
