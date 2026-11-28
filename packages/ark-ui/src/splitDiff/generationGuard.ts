/**
 * Request-generation race guard.
 *
 * Any panel that loads data asynchronously (history snapshots, diffs, future annotation and
 * gardener lists) can be hit by the same race: the user changes a filter or clicks another item
 * while the previous request is still in flight, and the OLDER response arrives LAST. Without a
 * guard it overwrites the newer view state. The contract here makes that impossible:
 *
 *  - every `run` starts a new generation (and `next()` starts one without launching a task);
 *  - a run that settles while a newer generation exists resolves `null` — the host silently
 *    discards it, including its errors. It can neither overwrite state nor raise a stale error;
 *  - only the newest run delivers its value (or rethrows its error) to the caller.
 */

export interface GenerationGuard {
  /** Start a new generation, invalidating every request launched before it. */
  next(): number;
  /** The current generation number (starts at 0 before the first run). */
  current(): number;
  /** True when `generation` is still the newest one. */
  isCurrent(generation: number): boolean;
  /**
   * Run one async request bound to a fresh generation. Resolves with the task's value only if
   * this run is still the newest when it settles; otherwise resolves `null` (silent discard —
   * stale errors are swallowed too). The task receives the generation it was bound to.
   */
  run<T>(task: (generation: number) => Promise<T>): Promise<T | null>;
}

export function createGenerationGuard(): GenerationGuard {
  let current = 0;
  return {
    next(): number {
      current += 1;
      return current;
    },
    current: () => current,
    isCurrent: (generation: number) => generation === current,
    run<T>(task: (generation: number) => Promise<T>): Promise<T | null> {
      const generation = current + 1;
      current = generation;
      return task(generation).then(
        (value) => (current === generation ? value : null),
        (error: unknown) => {
          if (current !== generation) return null;
          throw error;
        },
      );
    },
  };
}
