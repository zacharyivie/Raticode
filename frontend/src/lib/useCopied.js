import { useCallback, useEffect, useRef, useState } from "react";

// Copies with a hidden textarea, for when navigator.clipboard is missing or refuses.
function copyWithTextarea(text) {
  if (typeof document === "undefined" || !document.body) return false;
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  try {
    textarea.select();
    return document.execCommand("copy") === true;
  } catch {
    return false;
  } finally {
    textarea.remove();
  }
}

// Puts text on the clipboard. Resolves true when it got there, false when it didn't.
export async function writeClipboardText(text) {
  const value = String(text ?? "");
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      return true;
    } catch {
      // Fall through to the textarea copy.
    }
  }
  return copyWithTextarea(value);
}

// A copy button's "Copied" state and its reset. copy(text, key) resolves true and sets
// copied to key (true by default; a path or id for lists) until resetMs passes, or
// resolves false and leaves copied as it was, so the caller can show its own error.
export function useCopied({ resetMs = 1800 } = {}) {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef(null);
  const mountedRef = useRef(false);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearTimeout(timerRef.current);
      timerRef.current = null;
    };
  }, []);

  const copy = useCallback(async (text, key = true) => {
    if (!(await writeClipboardText(text))) return false;
    if (!mountedRef.current) return true;
    clearTimeout(timerRef.current);
    setCopied(key);
    timerRef.current = setTimeout(() => {
      timerRef.current = null;
      setCopied(false);
    }, resetMs);
    return true;
  }, [resetMs]);

  return { copied, copy };
}
