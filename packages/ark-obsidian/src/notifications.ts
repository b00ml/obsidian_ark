/** The receiver-side display of one notification: its body text and, when the producer
 * provided one, its openable location. The shell shows this element inside an Obsidian
 * Notice; clicking the location opens the note. */
export interface ReminderNotification {
  id: string;
  body: string;
  path?: string | null;
}

export function notificationElement(notification: ReminderNotification,
                                     openNote: (path: string) => void): HTMLElement {
  const element = document.createElement('div');
  const text = document.createElement('div');
  text.textContent = notification.body;
  element.append(text);
  if (notification.path) {
    const location = document.createElement('button');
    location.type = 'button';
    location.className = 'ark-notification-location';
    location.textContent = notification.path;
    location.onclick = () => openNote(notification.path!);
    element.append(location);
  }
  return element;
}
