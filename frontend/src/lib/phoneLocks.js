// Phones, and paired desktops whose threads run here, that the suspicious-request
// guard locked (src/gofer/devices/phone_guard.py). Only the user unlocks them, in
// Settings > Devices > Paired devices.

export function phoneLocks(status) {
  const peers = new Map((status?.peers || []).map(peer => [peer.device_id, peer]));
  return (status?.phone_guard?.locked || []).map(lock => {
    const peer = peers.get(lock.device_id);
    const desktop = peer?.role === "desktop";
    return {
      deviceId: lock.device_id,
      name: peer?.name || (desktop ? "A paired desktop" : "Your phone"),
      desktop,
      lockedAt: lock.locked_at,
      reasons: lock.reasons || [],
    };
  });
}

export function phoneLockNotice(locks) {
  if (!locks?.length) return "";
  if (locks.length > 1) {
    const kind = locks.every(lock => lock.desktop) ? "desktops" : locks.some(lock => lock.desktop) ? "paired devices" : "phones";
    return `${locks.length} ${kind} are locked after suspicious requests. Review them and unlock them in Settings > Devices.`;
  }
  const [lock] = locks;
  return lock.desktop
    ? `${lock.name} is locked: Raticode stopped a suspicious request from it to run work here. Review it and unlock it in Settings > Devices.`
    : `${lock.name} is locked: Raticode stopped a suspicious request from it. Review it and unlock the phone in Settings > Devices.`;
}
