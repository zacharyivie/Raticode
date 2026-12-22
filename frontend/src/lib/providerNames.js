// Each provider's name as people know it: the renderer's one table of provider names.
// The backend's table is PROVIDER_LABELS in src/gofer/core/provider_groups.py. The extra
// keys (claude, agy, openai, anthropic) are other spellings usage records carry.
export const PROVIDER_NAMES = {
  codex: "Codex", claude: "Claude Code", claude_code: "Claude Code", cursor: "Cursor", copilot: "GitHub Copilot",
  opencode: "OpenCode", antigravity: "Antigravity", agy: "Antigravity", grok: "Grok",
  openai: "OpenAI API", anthropic: "Anthropic API",
  openai_api: "OpenAI API", anthropic_api: "Anthropic API",
  jev: "Jev (TypeSafe)",
};

// The coding apps Raticode runs, in the order Settings lists them (provider_groups.CLI_PROVIDERS).
export const CLI_PROVIDER_IDS = ["codex", "claude_code", "cursor", "copilot", "opencode", "antigravity", "grok"];
