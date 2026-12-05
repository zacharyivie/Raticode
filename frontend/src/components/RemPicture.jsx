import { useId } from "react";
import face from "../assets/rem-options/display/indigo-android-open-face-128.png";
import { pictureFilter } from "../lib/rems.js";
import "./RemHome.css";

// One Rem's picture: Rem's rat, still, in that Rem's colour, cut to a circle. The picture is
// already cropped to the head (scripts/build-avatar-assets.sh), so it fills the circle with the
// face in the middle at any size.
export default function RemPicture({ rem, size = 28, className = "" }) {
  const keyId = `rem-picture-key-${useId()}`;
  const colour = pictureFilter(rem?.picture);
  return (
    <span aria-hidden="true" className={`rem-picture ${className}`} data-picture={rem?.picture || "rem"} style={{ width: size, height: size }}>
      <svg width="0" height="0" className="rem-avatar-filter" focusable="false">
        <defs>
          <filter id={keyId} colorInterpolationFilters="sRGB" x="0" y="0" width="100%" height="100%">
            <feColorMatrix in="SourceGraphic" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  10.625 10.625 10.625 0 -3.75" result="foreground" />
            <feComposite in="SourceGraphic" in2="foreground" operator="in" />
          </filter>
        </defs>
      </svg>
      <img alt="" draggable={false} src={face} width={size} height={size} style={{ filter: `url(#${keyId})${colour ? ` ${colour}` : ""}` }} />
    </span>
  );
}
