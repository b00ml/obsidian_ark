/** The receiver-side display of one notification: its body text and, when the producer
 * provided one, its openable location. The shell shows this element inside an Obsidian
 * Notice; clicking the location opens the note. */
export interface ReminderNotification {
  id: string;
  body: string;
  path?: string | null;
}

/** Where a notification's location points when it names a plugin view rather than a note. */
export interface ViewTarget {
  /** The view's qualified id, as the shell registers it: `plugin:<name>/<view>`. */
  viewId: string;
  /** What to position that view at, e.g. `{job: '<id>'}`; empty for a bare view. */
  payload: Record<string, string>;
}

/** A plugin-view location: `ark://plugin/<name>/<view>` with an optional `?key=value` query. */
const VIEW_SCHEME = 'ark://plugin/';

/**
 * The view a location names, or null when it names anything else.
 *
 * Producers outside the shell cannot create a plugin tab - a notice can only open a *note*.
 * So a location that is genuinely "open this page at this thing" says so with this scheme,
 * and the shell routes it to that view instead of handing a fake note path to the workspace.
 * Anything unparseable returns null on purpose: the caller then falls back to the old
 * open-as-note behaviour rather than dropping the only affordance the notice has.
 */
export function viewTargetOf(path: unknown): ViewTarget | null {
  if (typeof path !== 'string' || !path.startsWith(VIEW_SCHEME)) return null;
  const [route, query = ''] = path.slice(VIEW_SCHEME.length).split('?', 2);
  const [name, view, ...rest] = route.split('/');
  if (rest.length || !name || !view) return null;
  const payload: Record<string, string> = {};
  for (const [key, value] of new URLSearchParams(query)) payload[key] = value;
  return { viewId: `plugin:${name}/${view}`, payload };
}

/** The button's text for a location: a URL is not something to read in a notice. */
function locationLabel(notification: ReminderNotification, target: ViewTarget | null): string {
  if (target === null) return String(notification.path);
  const payload = Object.values(target.payload)[0];
  return payload === undefined ? '打开页面' : `打开页面并定位到 ${payload}`;
}

export function notificationElement(notification: ReminderNotification,
                                     openNote: (path: string) => void,
                                     openView?: (viewId: string, payload: Record<string, string>) => void): HTMLElement {
  const element = document.createElement('div');
  const text = document.createElement('div');
  text.textContent = notification.body;
  element.append(text);
  if (notification.path) {
    // A view location needs a handler that knows about views. Without one (a receiver built
    // against the two-argument form) the location still opens - as a note path, the only
    // affordance such a shell can offer - which is exactly the previous behaviour.
    const target = openView ? viewTargetOf(notification.path) : null;
    const location = document.createElement('button');
    location.type = 'button';
    location.className = 'ark-notification-location';
    location.textContent = locationLabel(notification, target);
    location.onclick = () => (target === null
      ? openNote(notification.path!)
      : openView!(target.viewId, target.payload));
    element.append(location);
  }
  return element;
}
