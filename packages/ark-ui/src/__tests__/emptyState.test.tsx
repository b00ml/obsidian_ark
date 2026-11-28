import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'preact';
import { EmptyState } from '../components/EmptyState';

/**
 * An empty list is a status to announce and a decision to offer, never a dead end. Tests assert
 * the words, the announced role, and that the recovery action is a real, working button.
 */

function mount(overrides: Partial<Parameters<typeof EmptyState>[0]> = {}): {
  container: HTMLElement;
  onAction: ReturnType<typeof vi.fn>;
} {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const onAction = vi.fn();
  render(
    <EmptyState
      title="还没有记忆"
      description="对话里出现值得记住的偏好时，Ark 会写进这里。"
      actionLabel="刷新"
      onAction={onAction}
      {...overrides}
    />,
    container,
  );
  return { container, onAction };
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('EmptyState', () => {
  it('shows the title and the short description', () => {
    const { container } = mount();
    expect(container.textContent).toContain('还没有记忆');
    expect(container.textContent).toContain('对话里出现值得记住的偏好时，Ark 会写进这里。');
  });

  it('always offers the recovery action as a working native button', () => {
    const { container, onAction } = mount();
    const buttons = [...container.querySelectorAll('button')];
    expect(buttons).toHaveLength(1);
    expect(buttons[0].getAttribute('type')).toBe('button');
    expect(buttons[0].textContent).toBe('刷新');

    buttons[0].focus();
    expect(document.activeElement).toBe(buttons[0]);
    buttons[0].click();
    expect(onAction).toHaveBeenCalledTimes(1);
  });

  it('announces itself politely to assistive tech instead of appearing silently', () => {
    const { container } = mount();
    expect(container.firstElementChild?.getAttribute('role')).toBe('status');
  });

  it('renders without a description when the title alone says it all', () => {
    const { container } = mount({ description: undefined });
    expect(container.textContent).toContain('还没有记忆');
    expect(container.querySelectorAll('button')).toHaveLength(1);
  });
});
