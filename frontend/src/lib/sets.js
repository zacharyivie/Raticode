// Copies of a Set with one value added or removed, for React state that must not change in place.

export function withSetValue(current, value) {
  const next = new Set(current);
  next.add(value);
  return next;
}

export function withoutSetValue(current, value) {
  const next = new Set(current);
  next.delete(value);
  return next;
}
