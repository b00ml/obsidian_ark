/**
 * Generate preset prompts for commands about the current note.
 */

export type CurrentNoteCommand = 'summarize' | 'organize' | 'ask';

/**
 * Generate a prompt for a command about the current note.
 * Returns null if no file is provided.
 * For 'ask' command, userInput is required.
 */
export function generatePrompt(
  command: CurrentNoteCommand,
  notePath: string | null,
  userInput?: string
): string | null {
  if (!notePath) {
    return null;
  }

  switch (command) {
    case 'summarize':
      return `Use /summarize to summarize ${notePath}`;
    case 'organize':
      return `Use /organize to organize ${notePath}`;
    case 'ask':
      if (!userInput?.trim()) {
        return null;
      }
      return `${userInput.trim()} (regarding ${notePath})`;
  }
}
