// Where Raticode's single-instance socket lives, for the backend to hide from sandboxed
// commands. Electron's requestSingleInstanceLock listens on a Chromium process-singleton
// socket in a temporary folder (/tmp/scoped_dir*/SingletonSocket on Linux) and links it
// from the profile folder. Anything that connects to it can send the running app the
// arguments a second launch would: links and pages to open, dictation to toggle and
// workflow shortcuts to press. Windows uses a named pipe and has no such link.

const fs = require("node:fs");
const path = require("node:path");

// Read by credential_mask.session_socket_folders(); not one of the credentials the
// backend seals, so it stays in the backend's environment.
const SINGLE_INSTANCE_SOCKET_ENV = "GOFER_SINGLE_INSTANCE_SOCKET_DIR";

/** The folder holding the single-instance socket, or "" when there is no link to follow. */
function singleInstanceSocketFolder(userData, { realpath = fs.realpathSync } = {}) {
  if (!userData) return "";
  try {
    return path.dirname(realpath(path.join(userData, "SingletonSocket")));
  } catch {
    return "";
  }
}

/** The backend environment entry naming that folder; empty when there is none. */
function singleInstanceSocketEnv(userData, options) {
  const folder = singleInstanceSocketFolder(userData, options);
  return folder ? { [SINGLE_INSTANCE_SOCKET_ENV]: folder } : {};
}

module.exports = { SINGLE_INSTANCE_SOCKET_ENV, singleInstanceSocketEnv, singleInstanceSocketFolder };
