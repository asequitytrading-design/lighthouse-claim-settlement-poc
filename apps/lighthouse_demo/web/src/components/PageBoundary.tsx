// A page that fails while drawing shows a notice instead of blanking the whole app (ADR-023: never a
// blank page or raw error text). The left panel stays usable; moving to another page or pressing
// "Reload this page" draws it again. The error goes to the browser console only.
import { Component, ReactNode } from "react";
import { ErrorNotice } from "./ui";

type Props = { resetKey: string; children: ReactNode };
type State = { failed: boolean };

export default class PageBoundary extends Component<Props, State> {
  state: State = { failed: false };
  static getDerivedStateFromError(): State {
    return { failed: true };
  }
  componentDidCatch(error: unknown) {
    console.error("page_render_failed", error);
  }
  componentDidUpdate(prev: Props) {
    if (prev.resetKey !== this.props.resetKey && this.state.failed) this.setState({ failed: false });
  }
  render() {
    if (!this.state.failed) return this.props.children;
    const notice = {
      code: "page_render_failed",
      title: "This page could not be shown",
      message: "Something on this page failed while it was being drawn. Your data and the rest of the app are not affected.",
      action:
        "Reload this page, or open another page from the left panel. If it happens again, tell a platform administrator which page and what you clicked.",
      retryable: true,
    };
    return (
      <div className="p-6">
        <ErrorNotice error={notice} onRetry={() => this.setState({ failed: false })} />
      </div>
    );
  }
}
