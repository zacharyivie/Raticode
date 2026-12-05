import { Brain, Folder, GitBranch, Globe, Megaphone, Search, SquareKanban, Waypoints } from "lucide-react";
import RatFaceIcon from "./RatFaceIcon.jsx";

export const PLUGIN_ICONS = Object.freeze({
  rem: RatFaceIcon,
  workflows: Waypoints,
  files: Folder,
  browser: Globe,
  search: Search,
  "source-control": GitBranch,
  kanban: SquareKanban,
  posts: Megaphone,
  "second-brain": Brain,
});
