import art from "../../../mobile/android/app/src/main/res/raw/rem_picture_layers.json" with { type: "json" };

// The same 32-pixel layers as RemPictureArt.kt. A dot leaves the layer below
// visible. Only o (outline), s (shadow), f (fur) and + (highlight) follow the
// fur colour, so outlines are a darker fur tone rather than black.
const pictures = new Map(); // At most 3 × 3 × 8 × 8 four-KiB pictures.

export const startingPictures = art.starting_pictures;

export const pictureChoices = {
  face: Object.keys(art.face),
  ears: Object.keys(art.ears),
  fur: Object.keys(art.fur),
  background: Object.keys(art.background),
};

export function pictureSwatch(part, colour) {
  return part === "fur" ? art.fur[colour].f : art.background[colour];
}

function rgba(hex) {
  const rgb = parseInt(hex.slice(1), 16);
  return [rgb >> 16, (rgb >> 8) & 255, rgb & 255, 255];
}

export function picturePixels(parts) {
  if (parts?.version !== 1 || Object.keys(parts).length !== 5) return null;
  const { face, ears, fur, background } = parts;
  const choices = { face, ears, fur, background };
  if (!Object.entries(choices).every(([key, value]) => typeof value === "string" && Object.hasOwn(art[key], value))) return null;

  const key = [face, ears, fur, background].join("/");
  if (pictures.has(key)) return pictures.get(key);
  const palette = { ...art.ink, ...art.fur[fur] };
  const colours = Object.fromEntries(Object.entries(palette).map(([symbol, hex]) => [symbol, rgba(hex)]));
  const pixels = new Uint8ClampedArray(art.size * art.size * 4);
  const back = rgba(art.background[background]);
  for (let i = 0; i < pixels.length; i += 4) pixels.set(back, i);
  for (const layer of [art.ears[ears], art.head, art.face[face]]) {
    layer.forEach((row, y) => {
      for (let x = 0; x < row.length; x++) {
        if (row[x] !== ".") pixels.set(colours[row[x]], (y * art.size + x) * 4);
      }
    });
  }
  const picture = { size: art.size, pixels };
  pictures.set(key, picture);
  return picture;
}
