import { Citation } from "./api";

export interface StoredMessage {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  rewrittenQuery?: string | null;
}

export interface ChatSession {
  id: string;
  repoId: string;
  title: string;
  updatedAt: number;
  messages: StoredMessage[];
}

const STORAGE_KEY_PREFIX = "codebase_rag_chat_history_v1";
const MAX_SESSIONS = 30;

function keyForUser(userId?: string): string {
  return userId ? `${STORAGE_KEY_PREFIX}_${userId}` : STORAGE_KEY_PREFIX;
}

export function loadChatSessions(userId?: string): ChatSession[] {
  if (typeof window === "undefined") return [];
  try {
    const raw = localStorage.getItem(keyForUser(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function saveChatSessions(sessions: ChatSession[], userId?: string): void {
  if (typeof window === "undefined") return;
  try {
    localStorage.setItem(
      keyForUser(userId),
      JSON.stringify(sessions.slice(0, MAX_SESSIONS))
    );
  } catch {
    // Ignore storage quota errors
  }
}

export function createSessionId(): string {
  return `chat_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
}

export function deriveTitle(messages: StoredMessage[]): string {
  const firstUser = messages.find((m) => m.role === "user" && m.content.trim());
  if (!firstUser) return "New chat";
  const text = firstUser.content.trim().replace(/\s+/g, " ");
  return text.length > 42 ? `${text.slice(0, 42)}…` : text;
}
