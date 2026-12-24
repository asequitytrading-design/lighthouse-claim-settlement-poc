/** Which conversation the chat view shows (X-82). Work started for one view asks its `hold()` before it touches the
 * screen, so an answer that arrives after the person moved on is dropped. */
export function chatScope() {
  let session: string | null | undefined; // undefined: nothing shown yet
  let view = 0;
  return {
    /** Where the next message goes: the conversation on screen. */
    get session(): string | null {
      return session ?? null;
    },
    /** The address names `id`. True when that is another conversation than the one on screen. */
    show(id: string | null): boolean {
      if (id === session) return false;
      session = id;
      view++;
      return true;
    },
    /** The conversation on screen got its ID from the reply's stream. */
    adopt(id: string): void {
      session = id;
    },
    /** A check that stays true while the view is the one it is now. */
    hold(): () => boolean {
      const held = view;
      return () => held === view;
    },
  };
}
