import { beforeEach, describe, expect, it } from 'vitest';
import { render } from 'preact';
import { STATUS_BADGE_TONES, StatusBadge, type StatusBadgeTone } from '../components/StatusBadge';

/**
 * A badge is a status word with a status colour — never decoration. Tests assert the words a
 * person reads and the semantic tone a host styles, not internal DOM structure.
 */

function mount(label: string, tone?: StatusBadgeTone, title?: string): HTMLElement {
  const container = document.createElement('div');
  document.body.appendChild(container);
  render(<StatusBadge tone={tone} label={label} title={title} />, container);
  return container;
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('StatusBadge', () => {
  it('shows the status word it was given', () => {
    expect(mount('已确认').textContent).toBe('已确认');
  });

  it('carries one class per semantic tone, for every tone in the set', () => {
    const tones: Record<StatusBadgeTone, string> = {
      success: 'ark-badge-success',
      warning: 'ark-badge-warning',
      danger: 'ark-badge-danger',
      neutral: 'ark-badge-neutral',
      accent: 'ark-badge-accent',
    };
    expect([...STATUS_BADGE_TONES]).toEqual(Object.keys(tones));
    for (const [tone, className] of Object.entries(tones)) {
      const container = mount('等待', tone as StatusBadgeTone);
      const badge = container.firstElementChild as HTMLElement;
      expect(badge.className).toContain(className);
    }
  });

  it('falls back to neutral for an unknown tone instead of throwing or leaking junk into a class', () => {
    const container = mount('检查中', 'banana' as StatusBadgeTone);
    const badge = container.firstElementChild as HTMLElement;
    expect(badge.className).toContain('ark-badge-neutral');
    expect(badge.className).not.toContain('banana');
    expect(badge.textContent).toBe('检查中');
  });

  it('carries the optional hover text on the badge itself, and omits the attribute entirely when absent', () => {
    const withTitle = mount('已确认', 'success', 'mem-01');
    const badge = withTitle.firstElementChild as HTMLElement;
    expect(badge.getAttribute('title')).toBe('mem-01');

    const withoutTitle = mount('已确认');
    expect((withoutTitle.firstElementChild as HTMLElement).hasAttribute('title')).toBe(false);
  });
});
