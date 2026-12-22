# Rattish 1 diagnostics

## Stability

Diagnostic codes are part of the Rattish 1 tool contract. Wording may improve, but one code
must keep the same cause and severity throughout the language version. Tests assert code,
severity, phase, and source span rather than complete prose.

The machine format is [`../schemas/diagnostic.schema.json`](../schemas/diagnostic.schema.json).
Every diagnostic contains explicit empty arrays and objects for optional collections so
agent correction loops do not need to distinguish omission from emptiness.

Errors prevent IR publication. Warnings permit IR publication. Deployment-preflight
errors do not invalidate compiled IR, but they prevent a run in that environment.
An `info` diagnostic only reports something, such as a preflight check that was skipped,
and never blocks publication or a run.

## Lexer and parser codes

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_INVALID_UTF8` | error | Source is not valid UTF-8. |
| `RATTISH_INVALID_INDENTATION` | error | Indentation is odd, skips a level, or dedents to an inactive level. |
| `RATTISH_INVALID_TOKEN` | error | No Rattish token begins at the reported position. |
| `RATTISH_UNTERMINATED_STRING` | error | A quoted or block string does not terminate correctly. |
| `RATTISH_INVALID_JSON` | error | Embedded JSON is not strict JSON. |
| `RATTISH_EXPECTED_TOKEN` | error | The parser expected a grammar token or production. |
| `RATTISH_UNEXPECTED_DECLARATION` | error | A declaration is illegal at its document position. |
| `RATTISH_UNSUPPORTED_VERSION` | error | The compiler does not support the declared Rattish version. |

## Declaration and contract codes

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_MISSING_WORKFLOW_NAME` | error | Workflow `name` is absent or empty. |
| `RATTISH_DUPLICATE_IDENTIFIER` | error | Two declarations canonicalize to the same identifier. |
| `RATTISH_DUPLICATE_FIELD` | error | A block repeats a field after case normalization. |
| `RATTISH_DUPLICATE_MAP_KEY` | error | Two entries in one block map have the same key once read: unquoted keys compare lowercased and quoted keys compare exactly. The span is the second entry's key; `related` and `details.first_line` point at the first. |
| `RATTISH_MAP_KEY_CHANGED` | warning | An unquoted key in `env` (`agent`, `bash-command`, `shell-script`, `python-script`) or `params` (`http-request`) is read lowercased, but the program or server matches names exactly. Quote the key or write the map as a JSON object. |
| `RATTISH_MCP_ARGUMENT_KEY_CHANGED` | warning | The same as `RATTISH_MAP_KEY_CHANGED` for `mcp-tool` `arguments`, at any depth. |
| `RATTISH_UNKNOWN_FIELD` | error | The language or selected node contract does not declare a field. |
| `RATTISH_MISSING_FIELD` | error | A required field is absent. |
| `RATTISH_INVALID_FIELD_VALUE` | error | A field value violates its declared type or constraint. |
| `RATTISH_MUTUALLY_EXCLUSIVE_FIELDS` | error | Source supplies fields that cannot appear together. |
| `RATTISH_UNKNOWN_NODE_TYPE` | error | No compatible built-in or plugin contract matches the type. |
| `RATTISH_COMPILER_CAPABILITY_MISSING` | error | A known contract requires a compiler resolution mode that this implementation does not yet support. |
| `RATTISH_CONTRACT_INVALID` | error | A node contract fails its meta-schema or contract invariants. |
| `RATTISH_PROVIDER_CONTRACT_UNRESOLVED` | error | A required provider contract, including one named by a `fallback` entry, is unavailable during compilation. |
| `RATTISH_DUPLICATE_PROVIDER_FALLBACK` | warning | A `fallback` entry repeats a provider, profile, model and effort the step already tries, so switching to it can't help. |
| `RATTISH_BLANK_AGENT_PROMPT` | warning | An Agent has neither meaningful inline prompt text nor a prompt path. |
| `RATTISH_JEV_CRITERIA_MISSING` | warning | A yes-no `jev` node has no `criteria` describing what counts as yes and no. |
| `RATTISH_SUSPECTED_PLAINTEXT_SECRET` | warning | A credential-shaped field contains plaintext. Text holding a `{{name}}` placeholder is filled at run time and does not count. The source remains legal. |
| `RATTISH_PATH_OUTSIDE_PROJECT` | error | A filesystem path is absolute, traverses upward, or escapes the workflow root through an intermediate symlink. |

## Contract-authoring codes

These errors apply when Raticode loads built-in or plugin node contracts. They do not
point into a `.rattish` file.

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_CONTRACT_JSON_INVALID` | error | A contract file is not a UTF-8 JSON object. |
| `RATTISH_CONTRACT_META_SCHEMA_INVALID` | error | The node-contract meta-schema is invalid. |
| `RATTISH_CONTRACT_SCHEMA_INVALID` | error | An embedded configuration, input, or output schema is invalid. |
| `RATTISH_CONTRACT_SCHEMA_PROFILE_UNSUPPORTED` | error | An input or output schema exceeds Rattish Schema Profile 1. |
| `RATTISH_CONTRACT_UNKNOWN_DEFAULT_FIELD` | error | A literal or computed default names no configuration field. |
| `RATTISH_CONTRACT_DEFAULT_INVALID` | error | A literal default violates its configuration-field schema. |
| `RATTISH_CONTRACT_OPTIONAL_FIELD_UNSPECIFIED` | error | An optional runtime field has neither a declared default nor `x-rattish-allow-absence: true`. |
| `RATTISH_CONTRACT_DUPLICATE_ENTRY` | error | A contract repeats a preflight or static-diagnostic identifier. |
| `RATTISH_CONTRACT_DUPLICATE_IDENTITY` | error | Two loaded contracts claim the same node type and version. |

## References, schemas, and bindings

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_UNRESOLVED_REFERENCE` | error | A reference does not resolve in its required namespace. |
| `RATTISH_WRONG_REFERENCE_KIND` | error | A resolved symbol is illegal in the field's reference mode. |
| `RATTISH_INVALID_JSON_SELECTOR` | error | A case-sensitive member or index does not exist in the source schema. |
| `RATTISH_MISSING_INPUT` | error | A required destination input has no same-named binding, authored field, or contract default. |
| `RATTISH_BINDING_DEFAULT_REQUIRED` | error | A possibly absent source has no explicit default. |
| `RATTISH_BINDING_TYPE_MISMATCH` | error | The source or default schema is not assignable to the destination. |
| `RATTISH_SCHEMA_INVALID` | error | A declared schema is not valid Draft 2020-12 JSON Schema. |
| `RATTISH_SCHEMA_PROFILE_UNSUPPORTED` | error | A schema uses behavior outside Rattish Schema Profile 1. |
| `RATTISH_SCHEMA_REFERENCE_FORBIDDEN` | error | A schema contains a remote or project-escaping reference. |
| `RATTISH_SCHEMA_REFERENCE_MISSING` | error | A project-local schema reference cannot be loaded. |
| `RATTISH_OUTPUT_TYPE_MISMATCH` | error | A public output source is not assignable to its declared schema. |
| `RATTISH_REFERENCE_ROOT_REMOVED` | error | Source uses a redundant `workflow.*` or ambiguous `loop.*` reference alias. |
| `RATTISH_PROMPT_TEMPLATE_INVALID` | error | An inline prompt contains malformed or unbound placeholders. |
| `RATTISH_TEMPLATE_INVALID` | error | A configuration template contains malformed or unbound placeholders. |
| `RATTISH_TEMPLATE_TYPE_MISMATCH` | error | An exact-placeholder value is incompatible with its configuration field. |

## Routing, readiness, and terminals

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_UNRESOLVED_NODE` | error | A route, requirement, or control field names an unknown node. |
| `RATTISH_DUPLICATE_REQUIREMENT` | error | A `needs` block repeats one canonical node ID. |
| `RATTISH_UNREACHABLE_REQUIREMENT` | error | A required node cannot participate in the same activation lineage. |
| `RATTISH_INCOMPATIBLE_ACTIVATION_LINEAGE` | error | A producer and consumer can run only in disjoint loop lineages. |
| `RATTISH_DUPLICATE_ROUTE` | error | Two routes have the same source, target, and condition. |
| `RATTISH_CONTRADICTORY_ROUTE` | error | An unconditional and `otherwise` route contradict each other. |
| `RATTISH_UNREACHABLE_FAILURE_ROUTE` | error | `when failed`, or a comparison of the node's own status that failure can satisfy, appears on a node that cannot tolerate failure. |
| `RATTISH_PREDICATE_TYPE_MISMATCH` | error | Predicate operands whose types the compiler knows do not support the selected operator. An operand with no known type is checked at run time. |
| `RATTISH_APPROVAL_CHOICE_UNKNOWN` | error | A route compares an approval gate's `output.choice` with a String that isn't one of the gate's `options`, or the gate has no options. |
| `RATTISH_INVALID_REGEX` | error | The right side of `matches` is not a valid regular expression. |
| `RATTISH_INVALID_START_ASSERTION` | error | `start: true` appears with `needs`. |
| `RATTISH_ROUTE_TARGET_AUTO_STARTS` | warning | A route target without `needs` or `start: true` also runs at workflow start. Routes that loop back to the node do not trigger it. |
| `RATTISH_APPROVAL_ROUTE_IGNORES_ANSWER` | warning | A route from an approval gate has no condition, a `when` that does not read the gate's own `output`, or an `otherwise` with no route before it that does, so it also runs after a rejection or timeout. `when failed` routes are exempt. The suggestion is `TARGET when node.GATE.output.approved`. |
| `RATTISH_LOOP_BODY_CONCURRENCY_LIMITED` | warning | A loop allows more overlapping iterations than a direct body node's own `max-concurrency`, so the body runs fewer iterations at once than the loop limit suggests. |
| `RATTISH_BINDING_LITERAL_LOOKS_LIKE_REFERENCE` | warning | A bare binding value starts like a reference (`node.`, `input.`, …) but does not parse as one, so it lowers to literal text. |
| `RATTISH_INVALID_TERMINAL` | error | A terminal conflicts with routes or failure policy. |
| `RATTISH_INVALID_BREAK_TARGET` | error | Break's `loop` field does not name a Loop node. |
| `RATTISH_UNREACHABLE_BREAK` | error | No chain of routes leads from the named Loop to the Break node, so the break never runs inside that loop. |
| `RATTISH_INVALID_BREAK_ROUTE` | error | A Break node declares an outgoing route. |

## Workflow composition and lowering

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_CHILD_WORKFLOW_UNRESOLVED` | error | The compiler cannot load the referenced public workflow interface. |
| `RATTISH_CHILD_INTERFACE_VERSION_MISMATCH` | error | The requested child interface version is unavailable. |
| `RATTISH_WORKFLOW_INTERFACE_VERSION_REQUIRED` | error | A referenced workflow does not declare an interface version. |
| `RATTISH_WORKFLOW_RECURSION` | error | A workflow reference resolves back to a workflow already in the compilation stack. |
| `RATTISH_WORKFLOW_PATH_INVALID` | error | A child path is not a project-contained `.rattish` source path. |
| `RATTISH_IR_INVALID` | error | Candidate IR fails its schema or semantic invariants. |
| `RATTISH_ARTIFACT_IO_ERROR` | error | The tool cannot read source assets or atomically publish an internal compiled or run artifact. |

## Preflight, runtime, and export

| Code | Severity | Meaning |
|---|---|---|
| `RATTISH_PREFLIGHT_CHECK_UNAVAILABLE` | error | IR requires a contract preflight check that this installation cannot execute. |
| `RATTISH_PREFLIGHT_HANDLER_UNAVAILABLE` | error | IR references a node runtime handler that this installation cannot execute. |
| `RATTISH_PREFLIGHT_CONFIGURATION_INVALID` | error | Deployment-specific configuration needed by a preflight check is invalid. |
| `RATTISH_PREFLIGHT_RESOURCE_MISSING` | error | A required prompt, script, executable, directory, or plugin handler is missing. |
| `RATTISH_PREFLIGHT_PROVIDER_UNAVAILABLE` | error | The configured provider or model cannot run in this environment. For a step with a `fallback` list, none of its providers is installed. At run time the same code marks a provider that is not installed; the step skips its retries and moves to its next fallback entry. |
| `RATTISH_PREFLIGHT_FALLBACK_PROVIDER_UNAVAILABLE` | warning | A step with a `fallback` list has a provider, primary or fallback, that is not installed. The step still runs and skips that provider. |
| `RATTISH_PREFLIGHT_FALLBACK_SAME_PROVIDER_ACCOUNT` | warning | A `fallback` entry is another subscription account, or the default sign-in, of a provider an earlier entry already uses. The runtime never moves a step to it after a usage limit, so it is used only for sign-in or outage errors. An API-key profile doesn't warn. |
| `RATTISH_PREFLIGHT_PROFILE_UNAVAILABLE` | error | The selected deployment profile is missing or incompatible. |
| `RATTISH_PREFLIGHT_MODEL_RETIRED` | error | An `anthropic-api` or `openai-api` step or fallback entry names a model the provider has retired. The message gives the retirement date and the replacement. |
| `RATTISH_PREFLIGHT_MODEL_UNAVAILABLE` | error | The provider's model list for the profile's API key doesn't include the model. The message names a replacement. Skipped when the list can't be fetched. |
| `RATTISH_PREFLIGHT_MODEL_DEPRECATED` | warning | An `anthropic-api` or `openai-api` model is deprecated. The message gives its retirement date and the replacement. |
| `RATTISH_PREFLIGHT_FILE_INPUT_UNFILLED` | error | A triggered run's workflow has a required file input, which a trigger can't fill. |
| `RATTISH_PREFLIGHT_SECRET_UNAVAILABLE` | error | A referenced secret is neither saved in the host's secret store nor set in the environment, or its store cannot be read. The message names the secret and how to add it. |
| `RATTISH_PREFLIGHT_PROMPT_TEMPLATE_INVALID` | error | A prompt file contains malformed or unbound placeholders. |
| `RATTISH_PREFLIGHT_CHILD_WORKFLOW_UNAVAILABLE` | error | A compiled child dependency can no longer be loaded. |
| `RATTISH_PREFLIGHT_CHILD_WORKFLOW_NOT_READY` | error | A referenced workflow tree failed deployment preflight. |
| `RATTISH_PREFLIGHT_WORKTREE_UNAVAILABLE` | error | A `workspace: worktree` workflow's project isn't in a git repository with a commit, so a run can't get a worktree. |
| `RATTISH_PREFLIGHT_WORKTREE_SETUP_MISSING` | warning | A `workspace: worktree` workflow's project has no `.raticode/worktree-setup.json`, so each run's worktree has only the files git tracks. |
| `RATTISH_PREFLIGHT_MCP_CACHE_UNREADABLE` | info | An `mcp-tool` step's tool calls on this computer get an empty package cache (bubblewrap has no overlays and the cache is over the 500 MB a call copies), and the step's `network` doesn't list the package host, so a call can't download the package. |
| `RATTISH_PREFLIGHT_MCP_ENV_MISSING` | warning | An `mcp-tool` step's server names an environment variable that isn't set where Raticode runs. The server starts without it. |
| `RATTISH_PREFLIGHT_MCP_TOOL_CHECK_SKIPPED` | info | An `mcp-tool` step's local server would run unsandboxed (`sandbox: off`, or native Windows), so preflight didn't start it to check the tool and arguments. The run still checks them. |
| `RATTISH_WORKTREE_LIMIT` | error | The workflow already has the most run worktrees waiting to be landed or discarded (10), so the run didn't start. A trigger skips the start instead. |
| `RATTISH_WORKTREE_UNAVAILABLE` | error | The run's worktree couldn't be created. |
| `RATTISH_WORKTREE_SETUP_FAILED` | error | The project's approved worktree setup failed in the run's worktree, before any node ran. |
| `RATTISH_WORKFLOW_EMPTY` | error | A compiled workflow has no executable nodes. Preflight and runtime reject the run, but the editor may display the workflow. |
| `RATTISH_CLI_INPUT_INVALID` | error | A `Raticode rattish run --input` argument is not a unique `NAME=JSON` assignment. |
| `RATTISH_WORKFLOW_INPUT_INVALID` | error | Supplied workflow inputs are missing, unknown, or fail their declared schemas, or a file input's file is missing, too large, of a kind it doesn't accept, or can't be copied into the run folder. |
| `RATTISH_RUNTIME_COMMAND_FAILED` | error | A command node completed with a nonzero exit status. |
| `RATTISH_RUNTIME_CONFIGURATION_ERROR` | error | A runtime handler rejected node configuration that could not be checked statically. |
| `RATTISH_RUNTIME_FILESYSTEM_ERROR` | error | A runtime handler could not complete a filesystem operation. |
| `RATTISH_RUNTIME_PROVIDER_ERROR` | error | An Agent provider invocation failed after deployment preflight. |
| `RATTISH_RUNTIME_PREDICATE_TYPE_MISMATCH` | error | A route condition, or a Boolean binding expression, compared values whose JSON types its operator can't use, such as `>` on a String and a Number. The message names the source node, the route target (or binding), the operator and both JSON types, never the values. |
| `RATTISH_RUNTIME_OUTPUT_INVALID` | error | A handler's successful value violated the output schema embedded in IR. |
| `RATTISH_WORKFLOW_OUTPUT_MISSING` | error | A declared public output had no value when the workflow otherwise completed. |
| `RATTISH_WORKFLOW_OUTPUT_INVALID` | error | A resolved public output violated its declared schema. |
| `RATTISH_WORKFLOW_INTERFACE_CHANGED` | error | A child's current public interface does not match the caller's frozen resolution. |
| `RATTISH_WORKFLOW_DEPENDENCY_CHANGED` | error | A child's compiled implementation does not match the caller's frozen dependency. |
| `RATTISH_CHILD_WORKFLOW_COMPILE_FAILED` | error | A child workflow became invalid after its caller was compiled. |
| `RATTISH_CHILD_WORKFLOW_FAILED` | error | A child workflow failed without a more specific propagated error. |
| `RATTISH_JOIN_UNRESOLVED` | error | Quiescence left a partial join with no possible producer completion. |
| `RATTISH_RUN_LIMIT_EXCEEDED` | error | The next node execution would exceed a workflow or node run limit. |
| `RATTISH_TOKEN_LIMIT_EXCEEDED` | error | The run's reported tokens went over the workflow `max-tokens` limit. |
| `RATTISH_COST_LIMIT_EXCEEDED` | error | The run's reported estimated cost went over the workflow `max-cost-usd` limit, or a provider stopped at the spending cap the runtime set from the run's remaining budget. |
| `RATTISH_TOKEN_LIMIT_UNCHECKABLE` | error | With `max-tokens` set, a provider call didn't report its tokens. |
| `RATTISH_COST_LIMIT_UNCHECKABLE` | error | With `max-cost-usd` set, a provider call didn't report its cost. |
| `RATTISH_PARENT_USAGE_LIMIT` | error | A child workflow stopped because the run that called it reached a usage limit. |
| `RATTISH_TIMEOUT` | error | A node or workflow exhausted its configured active-processing timeout. |
| `RATTISH_EXPORT_SUSPECTED_SECRET` | warning | Bundle inspection found credential-shaped plaintext or a suspicious file. |

`RATTISH_SUSPECTED_PLAINTEXT_SECRET` never becomes a compile error. Export may repeat the
warning as `RATTISH_EXPORT_SUSPECTED_SECRET`, but it must not silently rewrite or remove
valid Rattish source.

## Primary and related spans

The primary span marks the smallest source range that identifies the problem. A duplicate
declaration points at the later identifier and records the earlier declaration as a
related span. A type mismatch points at the binding value and may relate the destination
input declaration or contract field.

EOF diagnostics use an empty span whose start and end are both the EOF position.

## Replacements

When a diagnostic's "Did you mean" suggestion names other spellings, `details.replacements`
lists them as plain strings, closest first, and an editor may offer each as a one-click fix
that replaces the primary span's text. The compiler adds it only when the span covers
exactly the misspelled name, so swapping the span's text for a replacement is the whole
fix. A quoted value, a name written in another case, or a span covering a whole
declaration gets the suggestion text but no `replacements`.

These diagnostics can carry it:

| Code | Span | Replacements |
|---|---|---|
| `RATTISH_INVALID_TOKEN` | A node type or field name written with underscores, such as `write_file` | The hyphenated name |
| `RATTISH_UNKNOWN_NODE_TYPE` | The `type` value | Close node types |
| `RATTISH_UNKNOWN_FIELD` | The field name | Close field names of the node's contract |
| `RATTISH_UNRESOLVED_NODE` | The route target, or the `needs` item | Close node IDs |
| `RATTISH_PROVIDER_CONTRACT_UNRESOLVED` | The `provider` value | Close provider IDs |
| `RATTISH_INVALID_FIELD_VALUE` | The workflow `workspace` value | `project` or `worktree` |

`details` stays an open object in the diagnostic schema, so this key doesn't change the
schema ID. A tool that doesn't know it can ignore it.

Runtime diagnostics without a live source buffer use the source map embedded in IR. If a
file moved after compilation, the diagnostic still reports the compiled entry-point path
and positions.
