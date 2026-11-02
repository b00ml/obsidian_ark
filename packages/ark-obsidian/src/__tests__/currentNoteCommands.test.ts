import { describe, expect, it } from 'vitest';
import { generatePrompt } from '../currentNoteCommands';

describe('generatePrompt', () => {
  describe('summarize command', () => {
    it('generates prompt with note path', () => {
      const result = generatePrompt('summarize', 'notes/meeting.md');
      expect(result).toBe('Use /summarize to summarize notes/meeting.md');
    });

    it('handles paths with spaces', () => {
      const result = generatePrompt('summarize', 'meeting notes.md');
      expect(result).toBe('Use /summarize to summarize meeting notes.md');
    });

    it('handles paths with Chinese characters', () => {
      const result = generatePrompt('summarize', '笔记/日志.md');
      expect(result).toBe('Use /summarize to summarize 笔记/日志.md');
    });

    it('returns null when no note path', () => {
      const result = generatePrompt('summarize', null);
      expect(result).toBeNull();
    });
  });

  describe('organize command', () => {
    it('generates prompt with note path', () => {
      const result = generatePrompt('organize', 'notes/meeting.md');
      expect(result).toBe('Use /organize to organize notes/meeting.md');
    });

    it('handles paths with spaces', () => {
      const result = generatePrompt('organize', 'meeting notes.md');
      expect(result).toBe('Use /organize to organize meeting notes.md');
    });

    it('handles paths with Chinese characters', () => {
      const result = generatePrompt('organize', '笔记/日志.md');
      expect(result).toBe('Use /organize to organize 笔记/日志.md');
    });

    it('returns null when no note path', () => {
      const result = generatePrompt('organize', null);
      expect(result).toBeNull();
    });
  });

  describe('ask command', () => {
    it('generates prompt with user input and note path', () => {
      const result = generatePrompt('ask', 'notes/meeting.md', 'What are the action items?');
      expect(result).toBe('What are the action items? (regarding notes/meeting.md)');
    });

    it('trims user input', () => {
      const result = generatePrompt('ask', 'notes/meeting.md', '  What are the action items?  ');
      expect(result).toBe('What are the action items? (regarding notes/meeting.md)');
    });

    it('handles paths with spaces', () => {
      const result = generatePrompt('ask', 'meeting notes.md', 'What was discussed?');
      expect(result).toBe('What was discussed? (regarding meeting notes.md)');
    });

    it('handles paths with Chinese characters', () => {
      const result = generatePrompt('ask', '笔记/日志.md', '今天写了什么？');
      expect(result).toBe('今天写了什么？ (regarding 笔记/日志.md)');
    });

    it('returns null when no note path', () => {
      const result = generatePrompt('ask', null, 'What is this about?');
      expect(result).toBeNull();
    });

    it('returns null when user input is empty', () => {
      const result = generatePrompt('ask', 'notes/meeting.md', '');
      expect(result).toBeNull();
    });

    it('returns null when user input is only whitespace', () => {
      const result = generatePrompt('ask', 'notes/meeting.md', '   ');
      expect(result).toBeNull();
    });

    it('returns null when user input is undefined', () => {
      const result = generatePrompt('ask', 'notes/meeting.md');
      expect(result).toBeNull();
    });
  });
});
