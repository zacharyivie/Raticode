// Where a workflow secret's value would come from, as gofer.rattish.workflow_secrets.
// secret_status names it. Workflow settings > Secrets and Thread tools' server form
// show the same pill.
const STATUS = {
  saved: ["Saved", "border-emerald-500/60 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"],
  "secrets folder": ["Secrets folder", "border-sky-500/60 bg-sky-500/10 text-sky-700 dark:text-sky-300"],
  environment: ["From environment", "border-line bg-slate-100 text-slate-700"],
  missing: ["Missing", "border-amber-500/60 bg-amber-500/10 text-amber-700 dark:text-amber-300"],
};

export function SecretStatusPill({ status }) {
  const [label, tone] = STATUS[status] ?? STATUS.missing;
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full border px-1.5 py-px text-[10px] font-semibold ${tone}`}>
      {label}
    </span>
  );
}
