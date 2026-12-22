// Short lengths of time as people read them: 45 s, 12 min, 6 h or 7 h 12 min.
// Whole seconds below a minute, minutes and seconds below an hour, and hours and minutes
// above that; a part that is zero is left out.
// The backend's format_run_time (src/gofer/utils/duration_text.py) follows the same rule.
export function formatRunTime(seconds) {
  const whole = Math.max(0, Math.floor(Number(seconds) || 0));
  if (whole < 60) return `${whole} s`;
  if (whole < 3600) {
    const rest = whole % 60;
    return `${Math.floor(whole / 60)} min${rest ? ` ${rest} s` : ""}`;
  }
  const minutes = Math.floor((whole % 3600) / 60);
  return `${Math.floor(whole / 3600)} h${minutes ? ` ${minutes} min` : ""}`;
}
