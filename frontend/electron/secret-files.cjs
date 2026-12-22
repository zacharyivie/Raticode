"use strict";

const path = require("node:path");

// A copy of KEY_MATERIAL_NAME in src/gofer/core/agent_credentials.py and SECRET_IN_FOLDER
// in src/gofer/ui/rem_home.py: key or credential material by exact name or container type. tests/fixtures/secret-file-names.json
// is checked against both, so the two lists can't drift apart. The backend also lets a
// .pem, .csr or .key file through when its contents show no key (public_by_contents);
// uploads go by the name alone.
const KEY_MATERIAL_NAME = new RegExp(
  String.raw`\.(key|p12|pfx|pem|p8|csr|jks|keystore|kdbx|ppk|mobileprovision|provisionprofile`
  + String.raw`|keychain(-db)?)$`
  + String.raw`|^devid([._-]|$)|^id_(rsa|dsa|ecdsa|ed25519)(_sk)?$`
  + String.raw`|^\.env(?!(?:\.[^.]+)*\.(?:example|sample|template|tpl|tmpl|dist|defaults?)$)(?:\.[^.]+)*$`
  + String.raw`|^auth\.json$|^\.credentials\.json$|^[._]netrc$|^\.pgpass$|^\.git-credentials$`
  + String.raw`|^\.envrc$|^\.dev\.vars$|^secrets\.toml$|^\.npmrc$|^\.pypirc$`
  + String.raw`|\.tfvars$|\.tfstate(\.backup)?$|^client_secret[^/]*\.json$|^service[-_]?account[^/]*\.json$`
  + String.raw`|^rootkey\.csv$|\.ovpn$`,
  "i",
);

// Generic names that hold sign-ins only inside these folders, as "folder/name": a Git
// remote URL can carry a token, and Docker and Kubernetes keep credentials in config.
const SECRET_IN_FOLDER = new Set([".git/config", ".docker/config.json", ".kube/config"]);

function secretFile(filePath) {
  const name = path.basename(filePath);
  if (KEY_MATERIAL_NAME.test(name)) return true;
  return SECRET_IN_FOLDER.has(`${path.basename(path.dirname(filePath))}/${name}`);
}

module.exports = { KEY_MATERIAL_NAME, SECRET_IN_FOLDER, secretFile };
