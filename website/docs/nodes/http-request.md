---
title: http-request
description: Call an HTTP or HTTPS endpoint and expose a structured response.
pageClass: docs-layout
---

# http-request

Call an HTTP or HTTPS endpoint and expose a structured response.

## When to use it

Use it for a reviewed call to a service. To open a URL in a browser instead of reading the response, use [open-resource](./open-resource.md).

## Example

```rattish
Rattish: 1

Workflow:
  name: Make an HTTP request

Node step:
  type: http-request
  url: https://api.github.com/repos/zacharyivie/Raticode/releases/latest
  method: GET
  headers:
    Accept: application/vnd.github+json
  response-mode: json
  expected-statuses:
    - 200
  request-timeout: 30s
  finish: pass
```

- **Defaults.** GET, a 30-second timeout, one attempt, expected status 200. List other statuses yourself for endpoints that return 201 or 204.
- **Retries.** Set attempts, backoff and retry-on-statuses on purpose, especially for requests that write data.
- **Retry-After.** When a 429 or 503 response has a `Retry-After` header, in seconds or as an HTTP date, the step waits that long or the backoff, whichever is longer, before its next attempt from `retry-on-statuses`. The step's `retry-count` waits it out too. If the server asks for more than 300 seconds, the step stops retrying and fails with an error that names the wait. Each retry shown in the run says how long it waits.
- **Payload.** Use `json` or `body`, not both. A bound payload port overrides the matching field you wrote. A `json` payload is sent with `Content-Type: application/json` unless your `headers` set a Content-Type of their own.
- **Header names.** Header names match whatever their case, so each one goes out once. Response header names are lowercase: read `node.step.output.headers.content-type`. `headers.Content-Type` finds the same header, in a reference and in `output-mapping`. A header the server sends more than once keeps every value, joined with `, `, or with a line break for `set-cookie`, because cookie dates contain commas.
- **Response modes** are `auto`, `json`, `text` and `none`. Output includes the raw body, parsed JSON when there is some, selected values and request details.
- `output-mapping` picks values out of the response by path. `network-allowlist` limits where requests may go.
- **Addresses.** The step looks the host up once and connects to the address it checked, so DNS can't switch it to another. It refuses cloud metadata hosts by name and, like [read-web-page](./read-web-page.md), any answer that is private, loopback, link-local, multicast or otherwise not public, unless `network-allowlist` lists the host, a `*.domain` pattern, the address or a network such as `192.168.1.0/24`.
- Bind secrets for protected values, and list any other credential in `secret-fields`. An allowed host can still send back content you shouldn't trust.

## Secret request fields

A value read from `secret[...]` or a password input is already redacted. `secret-fields` does the same for a credential that came from somewhere else, such as a token an earlier step returned:

```rattish
Rattish: 1

Workflow:
  name: Call the API with a session token

Node sign-in:
  type: http-request
  method: POST
  url: https://api.example.com/session
  response-mode: json
  to: list-jobs

Node list-jobs:
  type: http-request
  url: https://api.example.com/jobs
  needs: sign-in
  headers: {"X-Api-Key": "{{token}}"}
  secret-fields: ["headers.X-Api-Key"]
  with:
    token: node.sign-in.output.json.token
  finish: pass
```

- **What it covers.** Before the request goes out, the step adds the values of the fields you list to its secrets. Wherever one appears in the step's output or error, including a response that echoes it back, the run shows `[REDACTED]`. The request itself still sends the real value.
- **Entries.** `headers.NAME` and `params.NAME` name one header or URL parameter, whatever the case of `NAME`. `url`, `body` and `json` name the whole field; for `json`, every string in the payload is redacted. `Raticode rattish check` refuses any other entry and names it.
- **Limits.** The value is matched as written, URL-encoded (with `%2B` or `%2b` escapes), JSON-escaped or HTML-escaped, and a number in the output whose digits are the value is redacted too. Text the server changes, such as a token it returns base64-encoded, isn't matched. The earlier step's own output still holds the token, so keep that step's output out of places you share.

## Configuration

Fields for this node only. The [shared node fields](./index.md#shared-node-fields) also apply.

| Field | Type | Required / default | Meaning |
| --- | --- | --- | --- |
| `method` | string | `"GET"` | HTTP method. |
| `url` | string | Required | HTTP or HTTPS endpoint. |
| `headers` | object | `{}` | String HTTP headers. |
| `params` | object | `{}` | String query parameters. Unquoted names are read lowercased, so quote a name whose case matters: `"userId": "7"`, not `userId: "7"`. |
| `json` | any JSON value | Not set | JSON request body; excludes authored body. |
| `body` | string or null | Not set | Text request body. |
| `request-timeout` | string | `"30s"` | Per-request timeout. |
| `retry` | object | `{"attempts": 1, "backoff": "0s", "retry-on-statuses": []}` | Attempt count, backoff, and retry-on-statuses map. |
| `expected-statuses` | list of integer | `[200]` | Accepted HTTP status codes. |
| `response-mode` | `auto`, `json`, `text`, `none` | `"auto"` | Response interpretation. |
| `output-mapping` | object | `{}` | Named response selectors, such as json.id or headers.etag. |
| `secret-fields` | list of string | `[]` | Request fields to redact from the output and errors: `headers.NAME`, `params.NAME`, `url`, `json` or `body`. See [Secret request fields](#secret-request-fields). |
| `network-allowlist` | list of string | `[]` | Configured network destination constraints. |

## Inputs and output

Input ports, bound through `with`:

| Port | Value type |
| --- | --- |
| `url` | string |
| `headers` | object |
| `params` | object |
| `json` | any JSON value |
| `body` | string |

Output fields, with their exact selector names:

| Field | Value type |
| --- | --- |
| `status` | integer |
| `headers` | object of strings, by lowercase name |
| `body` | string |
| `json` | any JSON value |
| `value` | any JSON value |
| `selected` | object |
| `url` | string |
| `method` | string |
| `attempts` | integer (min 1) |

Downstream, select a field as `node.step.output.status`.

## Preflight and limits

Preflight checks the URL and network policy without sending anything. Whether the service is up, rate limits, sign-in, the response format and status all show up only at run time.

Check the example with `Raticode rattish check` and `Raticode rattish preflight` before you run it. `Raticode rattish docs --format json` prints the installed contract.

Continue with [Node reference](./index.md), [Routes and joins](../workflows/routes.md), or [Runs and approvals](../studio/runs.md).
