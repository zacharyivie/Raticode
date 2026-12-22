// Images and video previews for links in RT Computer Use's bar message. The bar's page
// can't reach the network (its policy shows only data: images), so it asks the main
// process, which checks the address again and loads it through Raticode's backend, the
// same routes chat uses: /api/media-image for an image the user clicked and
// /api/link-preview for a YouTube card. The site never sees a request from the bar.
const MAX_URL = 2048;
const CACHE = 40;
const IMAGE_TYPES = new Set(["image/jpeg", "image/png", "image/gif", "image/webp", "image/avif"]);
const YOUTUBE_HOSTS = new Set(["youtu.be", "youtube.com", "music.youtube.com", "youtube-nocookie.com"]);

// An http or https address without credentials, or "".
function webAddress(value) {
  if (typeof value !== "string" || !value || value.length > MAX_URL) return "";
  try {
    const url = new URL(value);
    if ((url.protocol !== "https:" && url.protocol !== "http:") || url.username || url.password) return "";
    return url.href;
  } catch {
    return "";
  }
}

function dataImage(value) {
  const match = /^data:([\w/+.-]+);base64,[A-Za-z0-9+/=]+$/.exec(typeof value === "string" ? value : "");
  return match && IMAGE_TYPES.has(match[1]) ? value : "";
}

// request(method, path) is main.js's backendRequest.
function createOverlayMedia({ request }) {
  const cache = new Map();

  async function fetchMedia(kind, url) {
    if (kind === "image") {
      const { image } = await request("GET", `/api/media-image?url=${encodeURIComponent(url)}`);
      return { kind, url, image: image && IMAGE_TYPES.has(image.mime) ? dataImage(`data:${image.mime};base64,${image.data}`) : "" };
    }
    const { preview } = await request("GET", `/api/link-preview?url=${encodeURIComponent(url)}`);
    return { kind, url, title: String(preview?.title || "").slice(0, 200), image: dataImage(preview?.image) };
  }

  // What the bar gets back for one request, or null for one it may not make.
  function load(kind, value) {
    const url = webAddress(value);
    if (!url || (kind !== "image" && kind !== "preview")) return null;
    if (kind === "preview" && !YOUTUBE_HOSTS.has(new URL(url).hostname.replace(/^(?:www|m)\./, ""))) return null;
    const key = `${kind} ${url}`;
    if (!cache.has(key)) {
      if (cache.size >= CACHE) cache.delete(cache.keys().next().value);
      // A failed load isn't kept, so a later click tries again.
      cache.set(key, fetchMedia(kind, url).catch(() => {
        cache.delete(key);
        return { kind, url, image: "" };
      }));
    }
    return cache.get(key);
  }

  return { load };
}

module.exports = { createOverlayMedia };
