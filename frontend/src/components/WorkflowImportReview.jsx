import { Bot, FileText, Globe, MessagesSquare, Plug, ShieldCheck, Terminal, TriangleAlert, Workflow } from "lucide-react";
import { PROVIDER_NAMES } from "../lib/providerNames.js";

// What an imported workflow runs, from the import preview's `review`, shown in the
// Import workflow dialog before anything is added to the project.
export function WorkflowImportReview({ review }) {
  if (!review) return null;
  if (!review.compiled) {
    return (
      <div className="mt-3 space-y-2" data-testid="workflow-import-review">
        <div className="ui-notice flex items-start gap-2 px-3 py-2 text-xs leading-5" data-tone="warning" role="note">
          <TriangleAlert aria-hidden="true" className="ui-notice-icon mt-0.5 shrink-0" size={14} />
          <div className="min-w-0">
            <div className="ui-notice-title">This workflow doesn't compile here, so what it runs can't be listed.</div>
            {review.error ? <div className="break-words text-muted">{review.error}</div> : null}
          </div>
        </div>
        {review.childWorkflows?.length ? <ChildWorkflows items={review.childWorkflows} /> : null}
      </div>
    );
  }
  const groups = [
    review.commands?.length ? <Commands key="commands" items={review.commands} /> : null,
    review.webAddresses?.length ? <WebAddresses key="web" items={review.webAddresses} /> : null,
    review.files?.length ? <Files key="files" items={review.files} /> : null,
    review.agents?.length ? <Agents key="agents" items={review.agents} /> : null,
    review.remSteps?.length ? <RemSteps key="rem" items={review.remSteps} /> : null,
    review.mcpServers?.length ? <McpServers key="mcp" items={review.mcpServers} /> : null,
    review.childWorkflows?.length ? <ChildWorkflows key="children" items={review.childWorkflows} /> : null,
  ].filter(Boolean);
  const gates = review.approvalGates ?? 0;
  return (
    <div className="mt-3 border-t border-line pt-3" data-testid="workflow-import-review">
      <div className="text-xs font-semibold text-strong">What it runs</div>
      <div className="mt-2 max-h-[50vh] space-y-3 overflow-y-auto pr-1">
        {groups.length ? groups : (
          <div className="text-xs text-muted">No commands, web addresses, file changes, agent steps, Rem steps, MCP servers or child workflows.</div>
        )}
        <div className="flex items-center gap-1.5 text-xs text-muted">
          <ShieldCheck aria-hidden="true" className="shrink-0" size={13} />
          <span>{gates === 0 ? "No approval gates" : `${gates} approval gate${gates === 1 ? "" : "s"}`}</span>
        </div>
      </div>
    </div>
  );
}

function Group({ icon: Icon, title, count, children }) {
  return (
    <section aria-label={title}>
      <div className="mb-1 flex items-center gap-1.5 text-xs font-medium text-strong">
        <Icon aria-hidden="true" className="shrink-0 text-muted" size={13} />
        <span>{title}</span>
        <span className="text-muted">{count}</span>
      </div>
      <ul className="space-y-1">{children}</ul>
    </section>
  );
}

function Row({ step, children, badge }) {
  return (
    <li className="rounded-md border border-line px-2 py-1.5 text-xs">
      <div className="flex items-center gap-2">
        <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-muted" title={step}>{step}</span>
        {badge}
      </div>
      <div className="mt-0.5 min-w-0 break-words text-strong">{children}</div>
    </li>
  );
}

function Badge({ tone, children }) {
  return <span className="ui-badge shrink-0" data-tone={tone}>{children}</span>;
}

const SET_WHEN_RUN = <span className="italic text-muted">set when it runs</span>;

// Variables that change which program a command starts or what runs before it.
const STARTUP_VARIABLE = /^(BASH_ENV|ENV|PATH|NODE_OPTIONS|PERL5OPT|RUBYOPT|ZDOTDIR|PROMPT_COMMAND|LD_.*|DYLD_.*|PYTHON.*|GIT_.*)$/i;

function CommandEnv({ names }) {
  if (!names?.length) return null;
  const startup = names.filter((name) => STARTUP_VARIABLE.test(name));
  return (
    <span className="mt-1 flex flex-wrap items-center gap-1.5 text-muted">
      <span className="min-w-0 break-words">Sets {names.join(", ")}</span>
      {startup.length ? <Badge tone="warning">{startup.join(", ")} can change what runs</Badge> : null}
    </span>
  );
}

function Commands({ items }) {
  return (
    <Group count={items.length} icon={Terminal} title="Commands and scripts">
      {items.map((item) => (
        <Row key={item.step} step={item.step} badge={<Badge tone="neutral">{item.type}</Badge>}>
          {item.type === "bash-command" ? (
            <>
              <code className="block max-h-24 overflow-y-auto whitespace-pre-wrap font-mono text-[11px]">{item.command}</code>
              <CommandEnv names={item.env} />
            </>
          ) : item.type === "open-resource" ? (
            <code className="font-mono text-[11px]">
              {item.command}
              {item.args?.length ? ` ${item.args.join(" ")}` : ""}
            </code>
          ) : (
            <>
              <code className="font-mono text-[11px]">
                {item.script ?? SET_WHEN_RUN}
                {item.args?.length ? ` ${item.args.join(" ")}` : ""}
              </code>
              <CommandEnv names={item.env} />
            </>
          )}
        </Row>
      ))}
    </Group>
  );
}

const FILE_ACTIONS = {
  reads: "Reads",
  writes: "Writes",
  "appends to": "Appends to",
  "moves away": "Moves away",
  deletes: "Deletes",
  opens: "Opens",
  "runs in": "Runs in",
};

function Files({ items }) {
  return (
    <Group count={items.length} icon={FileText} title="Files">
      {items.map((item, index) => (
        <Row
          key={`${item.step}-${index}`}
          step={item.step}
          badge={item.outsideProject
            ? <Badge tone="warning">Outside the project</Badge>
            : <Badge tone="neutral">{item.type}</Badge>}
        >
          <span className="font-medium">{FILE_ACTIONS[item.action] ?? item.action}</span>{" "}
          {item.path ? <code className="break-all font-mono text-[11px]">{item.path}</code> : SET_WHEN_RUN}
        </Row>
      ))}
    </Group>
  );
}

const CHANNEL_NAMES = { webhook: "Webhook", slack: "Slack", teams: "Teams", email: "Email" };

function webBadge(item) {
  if (item.method) return item.method;
  if (item.type === "open-resource") return "Opens";
  if (item.type === "notification") return CHANNEL_NAMES[item.channel] ?? "Notification";
  return "GET";
}

function WebAddresses({ items }) {
  return (
    <Group count={items.length} icon={Globe} title="Web addresses">
      {items.map((item) => (
        <Row key={item.step} step={item.step} badge={<Badge tone="neutral">{webBadge(item)}</Badge>}>
          {item.host ? <span className="font-medium">{item.host}</span> : SET_WHEN_RUN}
          {item.url ? <span className="block truncate font-mono text-[11px] text-muted" title={item.url}>{item.url}</span> : null}
          {item.emailTo?.length ? <span className="block break-words text-muted">To: {item.emailTo.join(", ")}</span> : null}
        </Row>
      ))}
    </Group>
  );
}

function Agents({ items }) {
  return (
    <Group count={items.length} icon={Bot} title="Agent steps">
      {items.map((item) => (
        <Row
          key={item.step}
          step={item.step}
          badge={item.sandbox === "off" ? <Badge tone="warning">Sandbox off</Badge> : null}
        >
          <span className="font-medium">{PROVIDER_NAMES[item.provider] ?? item.provider}</span>
          {item.model ? <span className="text-muted"> · {item.model}</span> : null}
          {item.mcpServers?.length ? <span className="text-muted"> · MCP servers: {item.mcpServers.join(", ")}</span> : null}
        </Row>
      ))}
    </Group>
  );
}

function RemSteps({ items }) {
  return (
    <Group count={items.length} icon={MessagesSquare} title="Rem steps">
      {items.map((item) => (
        <Row
          key={item.step}
          step={item.step}
          badge={item.allowActions
            ? <Badge tone="warning">Rem can act</Badge>
            : <Badge tone="neutral">{item.type}</Badge>}
        >
          {item.type === "rem-task" ? (
            <span>Runs task <code className="font-mono text-[11px]">{item.taskId}</code></span>
          ) : (
            <span className="block max-h-24 overflow-y-auto whitespace-pre-wrap">{item.prompt || SET_WHEN_RUN}</span>
          )}
        </Row>
      ))}
    </Group>
  );
}

function McpServers({ items }) {
  return (
    <Group count={items.length} icon={Plug} title="MCP servers">
      {items.map((item) => (
        <Row
          key={item.name}
          step={item.steps.join(", ")}
          badge={item.available
            ? <Badge tone="success">On this computer</Badge>
            : <Badge tone="warning">Not on this computer</Badge>}
        >
          <span className="font-medium">{item.name}</span>
        </Row>
      ))}
    </Group>
  );
}

function childBadge(item) {
  if (!item.resolves) return <Badge tone="warning">Not on this computer</Badge>;
  if (item.inBundle) return <Badge tone="neutral">In this bundle</Badge>;
  return <Badge tone="success">On this computer</Badge>;
}

function ChildWorkflows({ items }) {
  return (
    <Group count={items.length} icon={Workflow} title="Child workflows">
      {items.map((item) => (
        <Row key={item.step} step={item.step} badge={childBadge(item)}>
          <span className="font-mono text-[11px]">{item.path ?? item.workflowId}</span>
          {item.name ? <span className="text-muted"> · {item.name}</span> : null}
        </Row>
      ))}
    </Group>
  );
}
