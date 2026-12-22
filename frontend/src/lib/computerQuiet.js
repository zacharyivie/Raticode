// How long live voice (RT Computer Use) keeps the microphone on through silence while
// Rem is idle, set under Settings > Developer > Feature Preview > RT Computer Use.
// Stored as settings.assistant.computerQuiet: a number of minutes as text, or "never".
export const COMPUTER_QUIET_OPTIONS = [
  ["1", "1 minute"],
  ["3", "3 minutes"],
  ["5", "5 minutes"],
  ["15", "15 minutes"],
  ["never", "Never"],
];
export const DEFAULT_COMPUTER_QUIET = "15";

export const COMPUTER_QUIET_TEXT = {
  title: "Stop listening after silence",
  label: "RT Computer Use quiet timeout",
  description: "Live voice turns off the microphone after this much silence while Rem is idle. Choose Continue below the toolbar to turn it back on.",
  never: "The microphone stays on until you stop live voice.",
};

function choice(value) {
  return COMPUTER_QUIET_OPTIONS.some(([id]) => id === value) ? value : DEFAULT_COMPUTER_QUIET;
}

// Milliseconds of silence before live voice ends; Infinity for "never".
export function computerQuietMs(value) {
  const id = choice(value);
  return id === "never" ? Infinity : Number(id) * 60_000;
}

// The notice shown when live voice ends for silence.
export function computerSilenceMessage(value) {
  const id = choice(value);
  const minutes = Number(id);
  return `Live voice ended after ${minutes} minute${minutes === 1 ? "" : "s"} of silence.`;
}

// Settings normalization: an unknown or missing value becomes the default.
export function computerQuietValue(value) {
  return choice(typeof value === "number" ? String(value) : value);
}
