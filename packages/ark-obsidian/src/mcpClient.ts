import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js';
import { type ArkSettings, mcpUrl } from './settings';
import type { UndoToolResult } from './undoResultParser';

export interface ToolText {
  isError: boolean;
  text: string;
}

/** Thin wrapper over the MCP SDK: Streamable HTTP transport with a Bearer header. */
export class ArkMcpClient {
  private client: Client | null = null;

  constructor(private readonly settings: ArkSettings) {}

  private async connect(): Promise<Client> {
    if (this.client) return this.client;
    const transport = new StreamableHTTPClientTransport(new URL(mcpUrl(this.settings.serverUrl)), {
      requestInit: { headers: { Authorization: `Bearer ${this.settings.token.trim()}` } },
    });
    const client = new Client({ name: 'ark-obsidian', version: '0.0.0' }, { capabilities: {} });
    await client.connect(transport);
    this.client = client;
    return client;
  }

  async callTool(name: string, args: Record<string, unknown>): Promise<ToolText> {
    try {
      const client = await this.connect();
      const result = await client.callTool({ name, arguments: args });
      const content = Array.isArray(result.content) ? result.content : [];
      const text = content
        .map((part) => (part && part.type === 'text' ? String(part.text) : ''))
        .join('\n');
      return { isError: result.isError === true, text };
    } catch (error) {
      // A dead connection is rebuilt on the next call.
      await this.close();
      throw error;
    }
  }

  history(args: Record<string, unknown>): Promise<ToolText> {
    return this.callTool('history', args);
  }

  undo(args: Record<string, unknown>): Promise<UndoToolResult> {
    return this.callTool('undo', { host: 'obsidian', ...args });
  }

  /** All memories, newest first. `query` is blank for a plain listing; the limit is well above any vault's memory count. */
  searchMemory(query: string): Promise<ToolText> {
    return this.callTool('search_memory', { query, limit: 5000 });
  }

  confirm(id: string): Promise<ToolText> {
    return this.callTool('confirm', { id, host: 'obsidian' });
  }

  edit(args: { id: string; text?: string; status?: 'inferred' }): Promise<ToolText> {
    return this.callTool('edit', { host: 'obsidian', ...args });
  }

  forget(id: string): Promise<ToolText> {
    return this.callTool('forget', { id, host: 'obsidian' });
  }

  async close(): Promise<void> {
    const client = this.client;
    this.client = null;
    if (client) await client.close().catch(() => undefined);
  }
}
