// The double-submit token (cookie lh_csrf, ADR-028) every change must echo once access control is on. With proxy
// sign-in the request that starts a session has no token yet: the server refuses it, does nothing and sets the
// cookies, and the change is sent again with the new token (X-75). Another site cannot do that: it cannot read it.

export type Send = (path: string, init: RequestInit) => Promise<Response>;

function token(cookies: string): string | null {
  const m = cookies.match(/(?:^|;\s*)lh_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : null;
}

export function csrfHeaders(cookies: string = document.cookie): Record<string, string> {
  const value = token(cookies);
  return value ? { "X-Lighthouse-CSRF": value } : {};
}

/** A change (not for reads). Sent a second time only when it was refused and that answer brought a new token. */
export async function sendChange(
  path: string,
  init: RequestInit,
  send: Send = (p, i) => fetch(p, i),
  cookies: () => string = () => document.cookie,
): Promise<Response> {
  const withToken = () => ({ ...init, headers: { ...(init.headers as Record<string, string>), ...csrfHeaders(cookies()) } });
  const before = token(cookies());
  const response = await send(path, withToken());
  if (response.status !== 403 || token(cookies()) === before) return response;
  return send(path, withToken());
}
