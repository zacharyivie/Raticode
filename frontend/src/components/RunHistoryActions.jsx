import { FlaskConical, Repeat2, RotateCw } from "lucide-react";
import { useOffReason } from "./OffReason.jsx";

// A chosen run's actions in the graph toolbar's run picker: run again with the same
// inputs, add the run to the workflow's tests, and resume. Kept out of DagCanvas.jsx,
// whose size its own test limits.
export default function RunHistoryActions({ onAddRunToTests, onRerunRun, onResumeRun, run }) {
  const finished = run?.id && run.status !== "running";
  // Omitting onResumeRun hides resume actions for runs the backend cannot resume.
  // Runs say whether they can resume, and resume only where they stopped.
  const resume = run?.resume;
  const canResume = finished && Boolean(onResumeRun) && (!resume || resume.allowed);
  // Runs say whether their saved inputs and trigger events can start a new run.
  const rerun = onRerunRun ? run?.rerun : null;
  const rerunOff = useOffReason(rerun && !rerun.allowed ? rerun.reason || "This run can't start again with the same inputs." : "");
  const resumeOff = useOffReason(canResume ? "" : runResumeOffReason(run));
  // Add to tests reads the same saved values, so it is off for the same reason, and
  // while the run is going, since the case expects the run's outcome.
  const addToTests = onAddRunToTests ? run?.rerun : null;
  const addToTestsOff = useOffReason(
    !addToTests ? "" : !addToTests.allowed ? addToTests.reason || "This run can't start again with the same inputs." : run.status === "running" ? "This run is still going. Add it to tests when it finishes." : "",
  );
  if (!onResumeRun && !rerun && !addToTests) return null;
  return (
    <div className="grid gap-1 border-b border-line bg-slate-50 px-2 py-2">
      {rerun ? (
        <div>
          <button
            {...rerunOff.props}
            className={RUN_HISTORY_ACTION_CLASS}
            title={rerunOff.off ? undefined : "Start a new run of the workflow as it is now, with this run's inputs and trigger events"}
            type="button"
            onClick={rerunOff.guard(() => onRerunRun(run.id))}
          >
            <RotateCw size={13} />
            <span className="truncate">Run again with the same inputs</span>
          </button>
          {rerunOff.line ? <div className="pb-1 pl-[29px] pr-2">{rerunOff.line}</div> : null}
        </div>
      ) : null}
      {addToTests ? (
        <div>
          <button
            {...addToTestsOff.props}
            className={RUN_HISTORY_ACTION_CLASS}
            title={addToTestsOff.off ? undefined : "Open a new test case with this run's inputs and trigger events in the Tests panel"}
            type="button"
            onClick={addToTestsOff.guard(() => onAddRunToTests(run.id))}
          >
            <FlaskConical size={13} />
            <span className="truncate">Add to tests</span>
          </button>
          {addToTestsOff.line ? <div className="pb-1 pl-[29px] pr-2">{addToTestsOff.line}</div> : null}
        </div>
      ) : null}
      {onResumeRun ? (
        <div>
          <button
            {...resumeOff.props}
            className={RUN_HISTORY_ACTION_CLASS}
            title={resumeOff.off ? undefined : "Resume this run"}
            type="button"
            onClick={resumeOff.guard(() => onResumeRun(run.id, {}))}
          >
            <Repeat2 size={13} />
            <span className="truncate">Resume</span>
          </button>
          {resumeOff.line ? <div className="pb-1 pl-[29px] pr-2">{resumeOff.line}</div> : null}
        </div>
      ) : null}
    </div>
  );
}

const RUN_HISTORY_ACTION_CLASS = "flex h-8 w-full items-center gap-2 rounded-md px-2 text-left text-xs font-medium text-ink transition hover:bg-white aria-disabled:cursor-not-allowed aria-disabled:opacity-40 aria-disabled:hover:bg-transparent";

// Why a finished run's Resume is off: the backend's reason, or that the run is still going.
function runResumeOffReason(run) {
  if (!run?.id) return "Choose a run to resume.";
  if (run.status === "running") return "This run is still going. Stop it before resuming.";
  if (run.resume && !run.resume.allowed) return run.resume.reason || "This run can't resume.";
  return "";
}
