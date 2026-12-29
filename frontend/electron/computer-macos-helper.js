// RT Computer Use's macOS helper. computer-macos.cjs runs it with
// `/usr/bin/osascript -l JavaScript -e <this file>` and talks to it in JSON lines: one
// [op, args] request per line in, one { result } or { failed } line out, in order.
// It reads the window list from the window server, posts mouse and keyboard events, and
// raises one window of an app through the accessibility API. Everything it does needs
// Raticode's Accessibility permission, which macOS checks for the app that started it.
// No model text reaches it as code: requests are JSON with numbers and plain strings.
//
// This is JavaScript for Automation (JavaScriptCore with the Objective-C bridge), not
// Node: keep to ES2019 (macOS 10.15's JavaScriptCore) and no require.
/* global ObjC, $, Ref */
ObjC.import("Cocoa");
ObjC.import("CoreGraphics");
ObjC.import("ApplicationServices");

// kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements
const LIST_OPTIONS = 1 | 16;
const HID_TAP = 0; // kCGHIDEventTap
const CLICK_STATE = 1; // kCGMouseEventClickState
const KEY_DOWN = 10; // NSEventTypeKeyDown
const KEY_UP = 11; // NSEventTypeKeyUp
const SCROLL_LINE = 1; // kCGScrollEventUnitLine
const SCROLL_TYPE = 22; // kCGEventScrollWheel
const SCROLL_AXIS_1 = 11; // kCGScrollWheelEventDeltaAxis1
const SCROLL_AXIS_2 = 12; // kCGScrollWheelEventDeltaAxis2
const HID_STATE = 1; // kCGEventSourceStateHIDSystemState

function write(value) {
  const text = JSON.stringify(value) + "\n";
  $.NSFileHandle.fileHandleWithStandardOutput.writeData($(text).dataUsingEncoding($.NSUTF8StringEncoding));
}

function text(value) {
  try {
    if (value === undefined || value === null || (value.isNil && value.isNil())) return "";
    const plain = ObjC.unwrap(value);
    return typeof plain === "string" ? plain : "";
  } catch {
    return "";
  }
}

function number(value, fallback) {
  return typeof value === "number" && isFinite(value) ? value : fallback;
}

// The window server's list, front to back, with the app behind each pid.
function windows() {
  const list = ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(LIST_OPTIONS, 0))) || [];
  const front = $.NSWorkspace.sharedWorkspace.frontmostApplication;
  const frontPid = front.isNil() ? 0 : front.processIdentifier;
  const apps = {};
  const out = [];
  for (let index = 0; index < list.length; index += 1) {
    const item = list[index] || {};
    const pid = number(item.kCGWindowOwnerPID, 0);
    if (!(String(pid) in apps)) {
      const app = pid > 0 ? $.NSRunningApplication.runningApplicationWithProcessIdentifier(pid) : null;
      apps[String(pid)] = !app || app.isNil() ? null : {
        bundle: text(app.bundleIdentifier),
        executable: app.executableURL.isNil() ? "" : text(app.executableURL.path),
        name: text(app.localizedName),
      };
    }
    const bounds = item.kCGWindowBounds || {};
    out.push({
      id: number(item.kCGWindowNumber, 0),
      pid,
      owner: typeof item.kCGWindowOwnerName === "string" ? item.kCGWindowOwnerName : "",
      title: typeof item.kCGWindowName === "string" ? item.kCGWindowName : "",
      layer: number(item.kCGWindowLayer, 0),
      alpha: number(item.kCGWindowAlpha, 1),
      sharing: number(item.kCGWindowSharingState, 1),
      x: number(bounds.X, 0), y: number(bounds.Y, 0), width: number(bounds.Width, 0), height: number(bounds.Height, 0),
    });
  }
  return { windows: out, front: frontPid, apps };
}

function post(event, flags) {
  $.CGEventSetFlags(event, flags || 0);
  $.CGEventPost(HID_TAP, event);
}

function mouse(args) {
  const event = $.CGEventCreateMouseEvent(null, args.type, { x: args.x, y: args.y }, args.button || 0);
  if (args.clicks) $.CGEventSetIntegerValueField(event, CLICK_STATE, args.clicks);
  post(event, args.flags);
  return true;
}

// One notch of the wheel per call, in lines, at the pointer.
function scroll(args) {
  let event;
  try {
    event = $.CGEventCreateScrollWheelEvent2(null, SCROLL_LINE, 2, args.dy || 0, args.dx || 0, 0);
  } catch {
    event = null;
  }
  if (!event) {
    event = $.CGEventCreate(null);
    $.CGEventSetType(event, SCROLL_TYPE);
    $.CGEventSetIntegerValueField(event, SCROLL_AXIS_1, args.dy || 0);
    $.CGEventSetIntegerValueField(event, SCROLL_AXIS_2, args.dx || 0);
  }
  post(event, args.flags);
  return true;
}

function key(args) {
  post($.CGEventCreateKeyboardEvent(null, args.code, Boolean(args.down)), args.flags);
  return true;
}

// One character, layout-independent: the event carries the character itself.
function character(args) {
  const value = String(args.text || "");
  [KEY_DOWN, KEY_UP].forEach((type) => {
    const event = $.NSEvent.keyEventWithTypeLocationModifierFlagsTimestampWindowNumberContextCharactersCharactersIgnoringModifiersIsARepeatKeyCode(
      type, { x: 0, y: 0 }, 0, 0, 0, null, value, value, false, 0);
    $.CGEventPost(HID_TAP, event.CGEvent);
  });
  return true;
}

// Whether none of these key codes is down, by the hardware's own state.
function keysUp(args) {
  const codes = Array.isArray(args.codes) ? args.codes : [];
  return codes.every((code) => !$.CGEventSourceKeyState(HID_STATE, code));
}

function pasteboard() {
  return number($.NSPasteboard.generalPasteboard.changeCount, 0);
}

// The input source ID, such as com.apple.keylayout.US: key codes for shortcuts follow it.
function layout() {
  try {
    ObjC.import("Carbon");
    const source = $.TISCopyCurrentKeyboardLayoutInputSource();
    const id = text(ObjC.castRefToObject($.TISGetInputSourceProperty(source, $.kTISPropertyInputSourceID)));
    if (id) return id;
  } catch { /* Fall back to the saved preference. */ }
  try {
    const defaults = $.NSUserDefaults.alloc.initWithSuiteName("com.apple.HIToolbox");
    return text(defaults.stringForKey("AppleCurrentKeyboardLayoutInputSourceID"));
  } catch {
    return "";
  }
}

function attribute(element, name) {
  const ref = Ref();
  if ($.AXUIElementCopyAttributeValue(element, $(name), ref) !== 0) return null;
  return ref[0];
}

// Brings one window forward: the app's windows with the same title, the [index]th of them
// front to back, then the app itself. The caller checks focus afterwards.
function raise(args) {
  const app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(args.pid);
  if (app.isNil()) return false;
  let raised = false;
  try {
    const element = $.AXUIElementCreateApplication(args.pid);
    const list = attribute(element, "AXWindows");
    const windowsOfApp = list ? ObjC.castRefToObject(list) : null;
    const count = windowsOfApp ? windowsOfApp.count : 0;
    const matches = [];
    for (let index = 0; index < count; index += 1) {
      const window = windowsOfApp.objectAtIndex(index);
      const title = attribute(ObjC.castObjectToRef(window), "AXTitle");
      if (text(title ? ObjC.castRefToObject(title) : null) === String(args.title || "")) matches.push(window);
    }
    const target = matches[args.index || 0];
    if (target) raised = $.AXUIElementPerformAction(ObjC.castObjectToRef(target), $("AXRaise")) === 0;
  } catch { /* Activating the app may still bring the right window forward. */ }
  // NSApplicationActivateIgnoringOtherApps
  app.activateWithOptions(2);
  return raised;
}

const OPS = { windows, mouse, scroll, key, character, keysUp, pasteboard, layout, raise };

function handle(line) {
  let request;
  try {
    request = JSON.parse(line);
  } catch {
    write({ failed: "bad request" });
    return;
  }
  const op = Array.isArray(request) ? OPS[request[0]] : null;
  if (!op) {
    write({ failed: "unknown request" });
    return;
  }
  try {
    write({ result: op((request[1] && request[1][0]) || {}) });
  } catch (error) {
    write({ failed: String((error && error.message) || error).slice(0, 200) });
  }
}

function main() {
  const input = $.NSFileHandle.fileHandleWithStandardInput;
  // Requests are ASCII (computer-macos.cjs escapes the rest), so a read never splits a character.
  let buffer = "";
  for (;;) {
    const data = input.availableData;
    if (!data || data.length === 0) return;
    buffer += text($.NSString.alloc.initWithDataEncoding(data, $.NSUTF8StringEncoding));
    let end = buffer.indexOf("\n");
    while (end >= 0) {
      const line = buffer.slice(0, end);
      buffer = buffer.slice(end + 1);
      if (line.trim()) handle(line);
      end = buffer.indexOf("\n");
    }
  }
}

main();
