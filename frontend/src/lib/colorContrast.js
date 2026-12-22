// WCAG 2 relative luminance and contrast ratio, for the app and the contrast tests alike.

/** Relative luminance of an [r, g, b] color with 0-255 channels (fractional channels allowed). */
export function relativeLuminance(rgb) {
  const [r, g, b] = rgb.map(channel => {
    const c = channel / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** Contrast ratio between two [r, g, b] colors, from 1 to 21, in either order. */
export function contrastRatio(a, b) {
  const [light, dark] = [relativeLuminance(a), relativeLuminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}
