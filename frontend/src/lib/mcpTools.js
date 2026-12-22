import { apiUrl } from "./api.js";

// Listing an MCP server's tools from Rem's list, shared by the Studio's mcp-tool
// picker and Thread tools.

// The tool list request: the server starts with these sandbox and network settings,
// as an mcp-tool step with them would start it.
export function mcpToolsQuery(configuration = {}) {
  const params = new URLSearchParams({ name: String(configuration.server ?? "") });
  const network = configuration.network;
  if (network === "any") params.append("network", "any");
  else if (Array.isArray(network)) network.forEach((host) => params.append("network", String(host)));
  if (configuration.sandbox === "off") params.set("sandbox", "off");
  return `/rem-resources/mcp-tools?${params.toString()}`;
}

// The server's tools, or an error carrying the route's own reason it didn't start.
export async function listMcpTools(query) {
  const response = await fetch(apiUrl(query));
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "The server's tools couldn't be listed.");
  return payload.tools ?? [];
}

export function mcpArgumentSummary(tool) {
  const schema = tool?.inputSchema ?? {};
  const required = new Set(schema.required ?? []);
  const entries = Object.entries(schema.properties ?? {});
  if (!entries.length) return "This tool takes no arguments.";
  const shown = entries.map(
    ([name, item]) => `${name}${required.has(name) ? "" : "?"} (${item?.type ?? "any"})`,
  );
  return `Arguments: ${shown.join(", ")}`;
}
