"""X-66: Home asks for the review queue once. Home, the left panel's waiting count and the Review & publish page read
the queue through one shared load per page shown (`src/lib/reviewQueue.ts`, built on `sharedPer` in
`src/lib/shared.ts`), and a decision or publish makes them ask again.

The sharing itself is tested with Node's test runner (`src/lib/shared.test.ts`, `npm test`); these checks keep the
components on the shared load.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "apps" / "lighthouse_demo" / "web" / "src"


def _source(rel: str) -> str:
    return re.sub(r"\s+", "", (SRC / rel).read_text(encoding="utf-8"))


def test_only_the_shared_load_asks_for_the_review_queue():
    callers = sorted(
        str(path.relative_to(SRC))
        for path in SRC.rglob("*.ts*")
        if "generated" not in path.parts and re.search(r"\.reviewQueue\(\)", path.read_text(encoding="utf-8"))
    )
    assert callers == ["lib/reviewQueue.ts"], callers


def test_home_the_panel_and_the_queue_page_read_the_shared_load():
    assert 'useReviewQueue("home",org,load.queue)' in _source("components/Home.tsx")
    assert "useReviewQueue(view,me?.active_org?.org_id,decides)" in _source("components/Sidebar.tsx")
    assert 'useReviewQueue("review",me?.active_org?.org_id)' in _source("components/ReviewQueue.tsx")


def test_the_queue_is_shared_per_page_and_organization():
    hook = _source("lib/reviewQueue.ts")
    assert "sharedPer(()=>api.reviewQueue())" in hook
    assert 'queue.get(`${view}|${org??""}`)' in hook
    assert "useSyncExternalStore(queue.subscribe,queue.version)" in hook
    assert "constrelease=queue.hold();" in hook and "release();" in hook  # dropped once nothing shows it


def test_a_decision_publish_or_refresh_makes_everybody_ask_again():
    registry = (SRC / "components" / "registry" / "Review.tsx").read_text(encoding="utf-8")
    decide = registry[registry.index("await api.decide(") : registry.index("async function doPublish")]
    publish = registry[registry.index("await api.publish(") :][:400]
    assert "reviewQueueChanged()" in decide
    assert "reviewQueueChanged()" in publish
    page = _source("components/ReviewQueue.tsx")
    assert 'onClick={reviewQueueChanged}className={btn.secondary}title="Reloadthequeue"' in page
    assert "onRetry={reviewQueueChanged}" in page
