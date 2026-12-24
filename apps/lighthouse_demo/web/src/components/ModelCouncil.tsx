// Model Management, Council (MM11): the queue of what the model council has to look at, and one model's page where it
// decides. The views live in components/council/; this file only chooses the view.
import { CouncilEntry } from "./council/CouncilEntry";
import { CouncilQueue } from "./council/CouncilQueue";

export default function ModelCouncil({ route, onRoute }: { route: string[]; onRoute: (parts: string[]) => void }) {
  if (route[0]) return <CouncilEntry id={route[0]} onBack={() => onRoute(["council"])} onUpgrade={(key) => onRoute(["upgrade", key])} />;
  return <CouncilQueue onOpen={(id) => onRoute(["council", id])} />;
}
