import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'preact';
import { FilterBar, type FilterBarSegment } from '../components/FilterBar';

/**
 * External-behavior tests: the bar is a row of native controls — segment buttons, a search
 * input, and whatever the host puts in the right-hand action slot. Everything is focusable and
 * activatable by keyboard because it is native elements all the way down.
 */

const SEGMENTS: readonly FilterBarSegment[] = [
  { value: 'all', label: '全部', count: 12 },
  { value: 'inferred', label: '推断', count: 9 },
  { value: 'confirmed', label: '已确认' },
];

function mount(props: Partial<Parameters<typeof FilterBar>[0]> = {}): {
  container: HTMLElement;
  onSegmentChange: ReturnType<typeof vi.fn>;
  onSearchChange: ReturnType<typeof vi.fn>;
} {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const onSegmentChange = vi.fn();
  const onSearchChange = vi.fn();
  render(
    <FilterBar
      segments={SEGMENTS}
      activeSegment="all"
      onSegmentChange={onSegmentChange}
      searchText=""
      onSearchChange={onSearchChange}
      searchPlaceholder="搜索"
      {...props}
    />,
    container,
  );
  return { container, onSegmentChange, onSearchChange };
}

function segmentButtons(container: HTMLElement): HTMLButtonElement[] {
  return [...container.querySelectorAll<HTMLButtonElement>('[role="group"] button')];
}

function searchInput(container: HTMLElement): HTMLInputElement {
  const input = container.querySelector<HTMLInputElement>('input');
  expect(input).not.toBeNull();
  return input as HTMLInputElement;
}

beforeEach(() => {
  document.body.replaceChildren();
});

describe('FilterBar', () => {
  it('renders one native button per segment, pressed only for the active one', () => {
    const { container } = mount();

    const buttons = segmentButtons(container);
    expect(buttons.map((b) => b.textContent)).toEqual(['全部12', '推断9', '已确认']);
    expect(buttons.map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'false', 'false']);
    for (const button of buttons) {
      expect(button.getAttribute('type')).toBe('button');
    }
  });

  it('shows a segment count next to its label when one is known', () => {
    const { container } = mount();
    const texts = segmentButtons(container).map((b) => b.textContent);
    expect(texts[0]).toContain('12');
    expect(texts[2]).not.toContain('undefined'); // an absent count stays absent, never printed
  });

  it('reports the clicked segment by value', () => {
    const { container, onSegmentChange } = mount();
    const buttons = segmentButtons(container);

    buttons[1].focus();
    expect(document.activeElement).toBe(buttons[1]);
    buttons[1].click();

    expect(onSegmentChange).toHaveBeenCalledWith('inferred');
  });

  it('reports every keystroke in the search input', () => {
    const { container, onSearchChange } = mount();
    const input = searchInput(container);

    input.focus();
    expect(document.activeElement).toBe(input);
    input.value = '三体';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.value = '三体2';
    input.dispatchEvent(new Event('input', { bubbles: true }));

    expect(onSearchChange).toHaveBeenCalledWith('三体');
    expect(onSearchChange).toHaveBeenLastCalledWith('三体2');
  });

  it('gives the search input an accessible name and a placeholder', () => {
    const { container } = mount();
    const input = searchInput(container);
    expect(input.tagName).toBe('INPUT');
    expect(input.placeholder).toBe('搜索');
    expect(input.getAttribute('aria-label')).not.toBeNull();
  });

  it('labels the segment group so a screen reader says what it filters', () => {
    const { container } = mount({ label: '按状态筛选' });
    const group = container.querySelector('[role="group"]');
    expect(group).not.toBeNull();
    expect(group?.getAttribute('aria-label')).toBe('按状态筛选');
  });

  it('renders the right-hand action slot content as the host provided it', () => {
    const { container } = mount({
      actions: <button type="button" class="ark-filterbar-action">清除筛选</button>,
    });
    const slotAction = container.querySelector('.ark-filterbar-action');
    expect(slotAction?.textContent).toBe('清除筛选');
  });

  it('renders the search alone when no segments are given, and the segments alone without search', () => {
    const noSegments = mount({ segments: undefined, onSegmentChange: undefined });
    expect(segmentButtons(noSegments.container)).toHaveLength(0);
    expect(searchInput(noSegments.container)).not.toBeNull();

    const noSearch = mount({ searchText: undefined, onSearchChange: undefined });
    expect(noSearch.container.querySelector('input')).toBeNull();
    expect(segmentButtons(noSearch.container)).toHaveLength(3);
  });

  it('renders a second independent group with its own name, value and handler', () => {
    const onScopeChange = vi.fn();
    const container = document.createElement('div');
    document.body.appendChild(container);
    render(
      <FilterBar
        label="按状态筛选"
        segments={[
          { value: 'open', label: '未解决' },
          { value: 'resolved', label: '已解决' },
        ]}
        activeSegment="open"
        onSegmentChange={() => {}}
        secondary={{
          label: '按范围筛选',
          segments: [
            { value: 'page', label: '当前页', count: 2 },
            { value: 'all', label: '全部笔记', count: 5 },
          ],
          activeSegment: 'page',
          onSegmentChange: onScopeChange,
        }}
      />,
      container,
    );

    const groups = [...container.querySelectorAll('[role="group"]')];
    expect(groups.map((group) => group.getAttribute('aria-label'))).toEqual([
      '按状态筛选',
      '按范围筛选',
    ]);
    const scopeButtons = [...groups[1].querySelectorAll('button')];
    expect(scopeButtons.map((button) => button.textContent)).toEqual(['当前页2', '全部笔记5']);
    expect(scopeButtons.map((button) => button.getAttribute('aria-pressed'))).toEqual([
      'true',
      'false',
    ]);

    scopeButtons[1].click();
    expect(onScopeChange).toHaveBeenCalledWith('all');
  });
});
