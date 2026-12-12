import React, { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  AlertTriangle,
  BookOpen,
  Check,
  Database,
  Edit3,
  Plus,
  RefreshCw,
  Search,
  ShieldCheck,
  Trash2,
  X,
} from 'lucide-react';
import { apiFetch } from '../utils/apiClient';

export interface MemoryItem {
  id: number;
  content: string;
  created_at?: string;
}

export interface PersonalMemoryItem {
  id: number;
  content: string;
  summary?: string;
  category: string;
  source_type?: string;
  user_approval_status?: string;
  archive_status?: string;
  relevance_score?: number;
  retrieval_mode?: string;
  duplicate_detected?: boolean;
  potential_conflicts?: Array<{ id: number; content: string; reason?: string }>;
  created_at?: string;
  updated_at?: string;
}

export interface SemanticMemoryStatus {
  memory_enabled: boolean;
  emergency_stopped: boolean;
  secret_protection_active: boolean;
  approved_memories_count: number;
  pending_approvals_count: number;
  retrieval_mode: string;
  cache_entries: number;
  embedding: {
    provider: string;
    model: string;
    dimensions: number;
    available: boolean;
    reason?: string | null;
  };
  memory_index: {
    indexed: number;
    pending: number;
    failed: number;
    total: number;
  };
  knowledge: {
    total_documents: number;
    archived_documents: number;
    indexed_documents: number;
    chunks: {
      indexed: number;
      pending: number;
      failed: number;
      total: number;
    };
    cache_entries: number;
    retrieval_mode: string;
  };
}

export interface KnowledgeSearchItem {
  id: number;
  title: string;
  category?: string;
  knowledge_type?: string;
  matched_passage?: string;
  summary?: string;
  relevance_score?: number;
  source_reference?: {
    id?: number;
    title?: string;
    source_url?: string | null;
    category?: string;
    updated_at?: string;
  };
  updated_at?: string;
}

export interface MemoryViewProps {
  memories: MemoryItem[];
  memoryInput: string;
  setMemoryInput: (input: string) => void;
  memoryBusy: boolean;
  addMemory: (e: FormEvent) => Promise<void>;
  removeMemory: (id: number) => Promise<void>;
  loadMemories: () => Promise<void>;
  error: string;
  memoryEnabled?: boolean;
  memoryToggleBusy?: boolean;
  onToggleMemoryEnabled?: (enabled: boolean) => Promise<void>;
  baseApi?: string;
  emergencyStopped?: boolean;
}

const CATEGORY_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'saved_facts', label: 'Saved Fact' },
  { value: 'user_preferences', label: 'Preference' },
  { value: 'user_instructions', label: 'Standing Instruction' },
  { value: 'project_context', label: 'Project Context' },
  { value: 'long_term_goals', label: 'Long-Term Goal' },
  { value: 'ongoing_tasks', label: 'Ongoing Task' },
];

function formatCategoryLabel(category: string): string {
  const match = CATEGORY_OPTIONS.find((opt) => opt.value === category);
  if (match) return match.label;
  return category.replace(/_/g, ' ').replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function formatSourceLabel(sourceType?: string): string {
  if (!sourceType || sourceType === 'explicit_user') return 'User fact';
  if (sourceType === 'user_correction') return 'User correction';
  if (sourceType === 'ai_inferred_suggestion') return 'AI suggestion (needs approval)';
  if (sourceType.includes('summary')) return 'AI summary';
  return sourceType.replace(/_/g, ' ');
}

function formatShortDate(iso?: string): string {
  if (!iso) return '';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return '';
  return parsed.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export const MemoryView: React.FC<MemoryViewProps> = ({
  memories,
  memoryInput,
  setMemoryInput,
  memoryBusy,
  addMemory,
  removeMemory,
  loadMemories,
  error,
  memoryEnabled = true,
  memoryToggleBusy = false,
  onToggleMemoryEnabled,
  baseApi,
  emergencyStopped = false,
}) => {
  const [personalMemories, setPersonalMemories] = useState<PersonalMemoryItem[]>([]);
  const [semanticStatus, setSemanticStatus] = useState<SemanticMemoryStatus | null>(null);
  const [category, setCategory] = useState<string>('saved_facts');
  const [approvalTab, setApprovalTab] = useState<'approved' | 'pending'>('approved');
  const [memorySearch, setMemorySearch] = useState<string>('');
  const [localError, setLocalError] = useState<string>('');
  const [noticeMessage, setNoticeMessage] = useState<string>('');
  const [conflictHint, setConflictHint] = useState<Array<{ id: number; content: string; reason?: string }>>([]);
  const [loadingStructured, setLoadingStructured] = useState<boolean>(false);
  const [savingStructured, setSavingStructured] = useState<boolean>(false);
  const [reindexing, setReindexing] = useState<boolean>(false);

  // Inline correction state
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editingValue, setEditingValue] = useState<string>('');
  const [editingBusy, setEditingBusy] = useState<boolean>(false);

  // Knowledge base semantic search state
  const [kbQuery, setKbQuery] = useState<string>('');
  const [kbResults, setKbResults] = useState<KnowledgeSearchItem[]>([]);
  const [kbRetrievalMode, setKbRetrievalMode] = useState<string>('');
  const [kbSearching, setKbSearching] = useState<boolean>(false);
  const [kbSearchedOnce, setKbSearchedOnce] = useState<boolean>(false);

  const abortRef = useRef<AbortController | null>(null);

  const fetchSemanticData = useCallback(
    async (queryText: string = memorySearch, tab: 'approved' | 'pending' = approvalTab) => {
      if (!baseApi) return;
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      setLoadingStructured(true);
      setLocalError('');

      try {
        const params = new URLSearchParams();
        params.set('approval_status', tab);
        params.set('status', 'active');
        params.set('limit', '60');
        if (queryText.trim()) {
          params.set('q', queryText.trim());
        }

        const [memResp, statusResp] = await Promise.all([
          apiFetch(baseApi, `/personal-memories?${params.toString()}`, { signal: controller.signal }),
          apiFetch(baseApi, '/memories/semantic-status', { signal: controller.signal }),
        ]);

        if (memResp.ok) {
          const data = await memResp.json();
          if (Array.isArray(data?.memories)) {
            setPersonalMemories(data.memories);
          }
        }
        if (statusResp.ok) {
          const statusData = await statusResp.json();
          setSemanticStatus(statusData);
        }
      } catch (err) {
        if ((err as Error)?.name !== 'AbortError') {
          setLocalError('Could not load semantic memory status from the local backend.');
        }
      } finally {
        setLoadingStructured(false);
      }
    },
    [baseApi, memorySearch, approvalTab]
  );

  useEffect(() => {
    void fetchSemanticData(memorySearch, approvalTab);
    return () => {
      abortRef.current?.abort();
    };
  }, [baseApi, approvalTab]);

  const effectiveEmergencyStopped = Boolean(emergencyStopped || semanticStatus?.emergency_stopped);

  const handleSaveMemory = async (e: FormEvent) => {
    e.preventDefault();
    const clean = memoryInput.trim();
    if (!clean || !memoryEnabled) return;

    if (!baseApi) {
      await addMemory(e);
      return;
    }

    setSavingStructured(true);
    setLocalError('');
    setNoticeMessage('');
    setConflictHint([]);
    try {
      const resp = await apiFetch(baseApi, '/personal-memories', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          content: clean,
          category,
          source_type: 'explicit_user',
        }),
      });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setLocalError(payload?.detail || 'Could not save memory.');
        return;
      }

      setMemoryInput('');
      if (payload?.duplicate_detected) {
        setNoticeMessage('An identical memory is already stored; kept the existing record without creating a duplicate.');
      } else {
        setNoticeMessage('Memory saved with your explicit approval.');
      }
      if (Array.isArray(payload?.potential_conflicts) && payload.potential_conflicts.length > 0) {
        setConflictHint(payload.potential_conflicts);
      }

      await Promise.all([fetchSemanticData(memorySearch, 'approved'), loadMemories()]);
      setApprovalTab('approved');
    } catch {
      setLocalError('Network error while saving memory.');
    } finally {
      setSavingStructured(false);
    }
  };

  const handleCorrectMemory = async (id: number) => {
    if (!baseApi) return;
    const clean = editingValue.trim();
    if (clean.length < 3) {
      setLocalError('Correction must be at least 3 characters.');
      return;
    }
    setEditingBusy(true);
    setLocalError('');
    setNoticeMessage('');
    try {
      const resp = await apiFetch(baseApi, `/personal-memories/${id}/correct`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ new_content: clean }),
      });
      const payload = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        setLocalError(payload?.detail || 'Failed to update memory.');
        return;
      }
      setEditingId(null);
      setEditingValue('');
      setNoticeMessage('Memory updated. Previous version was superseded and preserved in provenance history.');
      await Promise.all([fetchSemanticData(memorySearch, approvalTab), loadMemories()]);
    } catch {
      setLocalError('Network error while correcting memory.');
    } finally {
      setEditingBusy(false);
    }
  };

  const handleApprovalAction = async (id: number, decision: 'approved' | 'rejected') => {
    if (!baseApi) return;
    setLocalError('');
    try {
      const resp = await apiFetch(baseApi, `/personal-memories/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_approval_status: decision }),
      });
      if (!resp.ok) {
        const payload = await resp.json().catch(() => ({}));
        setLocalError(payload?.detail || 'Failed to update memory approval.');
        return;
      }
      setNoticeMessage(decision === 'approved' ? 'Memory approved and indexed.' : 'Memory suggestion rejected.');
      await Promise.all([fetchSemanticData(memorySearch, approvalTab), loadMemories()]);
    } catch {
      setLocalError('Network error while updating memory approval.');
    }
  };

  const handleDeletePersonalMemory = async (id: number) => {
    if (!baseApi) {
      await removeMemory(id);
      return;
    }
    setLocalError('');
    try {
      const resp = await apiFetch(baseApi, `/personal-memories/${id}`, { method: 'DELETE' });
      if (!resp.ok) {
        const payload = await resp.json().catch(() => ({}));
        setLocalError(payload?.detail || 'Failed to delete memory.');
        return;
      }
      setNoticeMessage('Memory and its semantic index entry were permanently deleted.');
      await Promise.all([fetchSemanticData(memorySearch, approvalTab), loadMemories()]);
    } catch {
      setLocalError('Network error while deleting memory.');
    }
  };

  const handleSearchMemories = (e: FormEvent) => {
    e.preventDefault();
    void fetchSemanticData(memorySearch, approvalTab);
  };

  const handleReindexAll = async () => {
    if (!baseApi || effectiveEmergencyStopped) return;
    setReindexing(true);
    setLocalError('');
    setNoticeMessage('');
    try {
      const [memIdxResp, kbIdxResp] = await Promise.all([
        apiFetch(baseApi, '/memories/reindex', { method: 'POST' }),
        apiFetch(baseApi, '/knowledge/reindex', { method: 'POST' }),
      ]);
      const memData = memIdxResp.ok ? await memIdxResp.json().catch(() => ({})) : {};
      const kbData = kbIdxResp.ok ? await kbIdxResp.json().catch(() => ({})) : {};
      setNoticeMessage(
        `Index refreshed: ${memData.indexed ?? 0} memory entry(s) and ${kbData.chunks_indexed ?? 0} knowledge passage(s) updated.`
      );
      await fetchSemanticData(memorySearch, approvalTab);
    } catch {
      setLocalError('Could not complete re-indexing right now.');
    } finally {
      setReindexing(false);
    }
  };

  const handleSearchKnowledge = async (e: FormEvent) => {
    e.preventDefault();
    if (!baseApi) return;
    const clean = kbQuery.trim();
    setKbSearching(true);
    setKbSearchedOnce(true);
    setLocalError('');
    try {
      const qs = clean ? `?q=${encodeURIComponent(clean)}&limit=8` : '?limit=8';
      const resp = await apiFetch(baseApi, `/knowledge${qs}`);
      if (resp.ok) {
        const data = await resp.json();
        setKbResults(Array.isArray(data?.items) ? data.items : []);
        setKbRetrievalMode(String(data?.retrieval_mode || ''));
      }
    } catch {
      setLocalError('Could not search Knowledge Base right now.');
    } finally {
      setKbSearching(false);
    }
  };

  const retrievalLabel = semanticStatus
    ? semanticStatus.embedding.available
      ? `Hybrid Semantic (${semanticStatus.embedding.model}, ${semanticStatus.embedding.dimensions}d)`
      : 'Keyword Fallback (Offline Safe)'
    : 'Local Private Storage';

  const combinedError = localError || error;
  const showStructuredList = Boolean(baseApi);

  return (
    <section className="module-page">
      <div className="eyebrow">
        <Database size={15} /> PERSONAL CONTEXT &amp; KNOWLEDGE
      </div>
      <h1>Memory &amp; Long-Term Intelligence</h1>
      <p className="page-description">
        Review, search, correct, or delete approved personal memories and inspect Knowledge Base indexing. Passwords, API keys, OTPs, and private tokens are automatically rejected.
      </p>

      <div className="feature-panel">
        {onToggleMemoryEnabled && (
          <div className="memory-item mb-3.5 items-center justify-between gap-3">
            <div>
              <strong>Persistent Memory: {memoryEnabled ? 'Enabled' : 'Paused'}</strong>
              <p className="page-description mt-1 mb-0">
                {memoryEnabled
                  ? 'Relevant approved memories are retrieved before answering while staying separated from conversation history.'
                  : 'Persistent memory is paused. Existing items remain inspectable and deletable below without being injected into prompts.'}
              </p>
            </div>
            <button
              type="button"
              className={memoryEnabled ? 'secondary-button' : 'primary-button'}
              disabled={memoryToggleBusy}
              aria-pressed={memoryEnabled}
              onClick={() => void onToggleMemoryEnabled(!memoryEnabled)}
            >
              {memoryToggleBusy
                ? 'Updating…'
                : memoryEnabled
                  ? 'Pause Memory'
                  : 'Enable Memory'}
            </button>
          </div>
        )}

        <div
          className="flex flex-wrap items-center gap-x-3 gap-y-1.5 pb-3.5 mb-3.5 text-xs text-[#91a2bf]"
          style={{ borderBottom: '1px solid #243550' }}
        >
          <span className="inline-flex items-center gap-1.5 text-[#dbe5f8]">
            <ShieldCheck size={14} className="text-[#7de1bd]" />
            Secret protection active
          </span>
          <span>·</span>
          <span>Explicit approval required</span>
          <span>·</span>
          <span>Retrieval: {retrievalLabel}</span>
          {effectiveEmergencyStopped && (
            <>
              <span>·</span>
              <span className="inline-flex items-center gap-1 text-[#ffb2bb] font-medium">
                <AlertTriangle size={13} />
                Emergency Stop active (automated writes paused)
              </span>
            </>
          )}
        </div>

        <form className="memory-form flex-wrap sm:flex-nowrap" onSubmit={handleSaveMemory}>
          {showStructuredList && (
            <select
              aria-label="Memory category"
              value={category}
              onChange={(e) => setCategory(e.target.value)}
              disabled={!memoryEnabled || savingStructured}
              className="bg-[#0b1425] text-[#dbe5f8] text-xs px-2.5 py-2 rounded-md border border-[#344768] outline-none"
            >
              {CATEGORY_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          )}
          <input
            value={memoryInput}
            onChange={(e) => setMemoryInput(e.target.value)}
            placeholder={
              memoryEnabled
                ? 'Save an approved fact or preference (e.g., Always explain answers concisely in Hinglish)…'
                : 'Enable persistent memory above to save new facts…'
            }
            aria-label="New memory fact"
            maxLength={2000}
            disabled={!memoryEnabled || savingStructured}
          />
          <button
            type="submit"
            className="primary-button"
            disabled={!memoryEnabled || !memoryInput.trim() || memoryBusy || savingStructured}
          >
            <Plus size={16} /> {savingStructured ? 'Saving…' : 'Save memory'}
          </button>
        </form>

        {combinedError && (
          <div className="chat-error mt-3" role="alert">
            {combinedError}
          </div>
        )}

        {noticeMessage && (
          <p className="mt-3 mb-0 text-xs text-[#7de1bd]" role="status">
            {noticeMessage}
          </p>
        )}

        {conflictHint.length > 0 && (
          <div className="memory-item mt-3 flex-col items-start gap-1.5" role="status">
            <strong className="text-[#ffd28a] text-xs flex items-center gap-1.5">
              <AlertTriangle size={14} /> Potential conflict detected with an existing memory
            </strong>
            <p className="m-0 text-xs text-[#91a2bf]">
              You can edit or delete the older memory below so NEXORA keeps only your latest preference:
            </p>
            {conflictHint.map((c) => (
              <div key={c.id} className="text-xs text-[#dbe5f8]">
                Existing #{c.id}: {c.content}
              </div>
            ))}
          </div>
        )}

        {showStructuredList && (
          <div className="flex flex-wrap items-center justify-between gap-2.5 mt-4">
            <div className="flex items-center gap-2">
              <button
                type="button"
                className={approvalTab === 'approved' ? 'primary-button' : 'secondary-button'}
                onClick={() => setApprovalTab('approved')}
              >
                Approved ({semanticStatus?.approved_memories_count ?? personalMemories.length})
              </button>
              <button
                type="button"
                className={approvalTab === 'pending' ? 'primary-button' : 'secondary-button'}
                onClick={() => setApprovalTab('pending')}
              >
                Pending Review ({semanticStatus?.pending_approvals_count ?? 0})
              </button>
            </div>

            <form onSubmit={handleSearchMemories} className="flex items-center gap-2 flex-1 max-w-sm">
              <input
                value={memorySearch}
                onChange={(e) => setMemorySearch(e.target.value)}
                placeholder="Search memories…"
                aria-label="Search memories"
                className="flex-1 bg-[#0b1425] text-[#dbe5f8] text-xs px-3 py-2 rounded-md border border-[#344768] outline-none"
              />
              <button type="submit" className="secondary-button" disabled={loadingStructured}>
                <Search size={14} /> Search
              </button>
            </form>
          </div>
        )}

        <div className="memory-list" role="list">
          {showStructuredList ? (
            personalMemories.length === 0 ? (
              <p>
                {loadingStructured
                  ? 'Loading memories…'
                  : approvalTab === 'pending'
                    ? 'No pending memory suggestions waiting for your review.'
                    : memorySearch.trim()
                      ? 'No approved memories matched your search query.'
                      : 'No approved memories saved yet. Add a preference or fact above.'}
              </p>
            ) : (
              personalMemories.map((m) => {
                const isEditing = editingId === m.id;
                const dateText = formatShortDate(m.updated_at || m.created_at);
                return (
                  <div className="memory-item flex-col sm:flex-row sm:items-center gap-3" key={m.id} role="listitem">
                    <div className="flex-1 min-w-0 w-full">
                      {isEditing ? (
                        <div className="flex flex-col sm:flex-row gap-2">
                          <input
                            value={editingValue}
                            onChange={(e) => setEditingValue(e.target.value)}
                            aria-label="Edit memory content"
                            maxLength={2000}
                            className="flex-1 bg-[#080f1d] text-[#dbe5f8] text-xs px-3 py-2 rounded-md border border-[#4a628a] outline-none"
                          />
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              className="primary-button"
                              disabled={editingBusy || editingValue.trim().length < 3}
                              onClick={() => void handleCorrectMemory(m.id)}
                            >
                              <Check size={14} /> Save
                            </button>
                            <button
                              type="button"
                              className="secondary-button"
                              disabled={editingBusy}
                              onClick={() => {
                                setEditingId(null);
                                setEditingValue('');
                              }}
                            >
                              <X size={14} /> Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div className="text-[#dbe5f8] text-xs leading-relaxed break-words">{m.content}</div>
                          <div className="mt-1 text-[11px] text-[#8394b1] flex flex-wrap gap-x-2 gap-y-0.5">
                            <span>{formatCategoryLabel(m.category)}</span>
                            <span>·</span>
                            <span>{formatSourceLabel(m.source_type)}</span>
                            {dateText && (
                              <>
                                <span>·</span>
                                <span>{dateText}</span>
                              </>
                            )}
                            {typeof m.relevance_score === 'number' && (
                              <>
                                <span>·</span>
                                <span className="text-[#b8adff]">
                                  Match {Math.round(m.relevance_score * 100)}%
                                </span>
                              </>
                            )}
                          </div>
                        </>
                      )}
                    </div>

                    {!isEditing && (
                      <div className="flex items-center gap-1.5 shrink-0">
                        {approvalTab === 'pending' ? (
                          <>
                            <button
                              type="button"
                              className="primary-button"
                              onClick={() => void handleApprovalAction(m.id, 'approved')}
                              aria-label="Approve memory"
                            >
                              <Check size={14} /> Approve
                            </button>
                            <button
                              type="button"
                              className="danger-button"
                              onClick={() => void handleApprovalAction(m.id, 'rejected')}
                              aria-label="Reject memory"
                            >
                              <X size={14} /> Reject
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              className="secondary-button"
                              onClick={() => {
                                setEditingId(m.id);
                                setEditingValue(m.content);
                              }}
                              aria-label="Correct memory"
                            >
                              <Edit3 size={14} /> Correct
                            </button>
                            <button
                              type="button"
                              className="danger-button"
                              onClick={() => void handleDeletePersonalMemory(m.id)}
                              aria-label="Delete memory"
                            >
                              <Trash2 size={15} />
                            </button>
                          </>
                        )}
                      </div>
                    )}
                  </div>
                );
              })
            )
          ) : memories.length === 0 ? (
            <p>No saved memories yet. Add a fact above.</p>
          ) : (
            memories.map((m) => (
              <div className="memory-item" key={m.id} role="listitem">
                <span>{m.content}</span>
                <button
                  type="button"
                  className="danger-button"
                  onClick={() => void removeMemory(m.id)}
                  aria-label="Delete memory"
                >
                  <Trash2 size={16} />
                </button>
              </div>
            ))
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            className="secondary-button"
            onClick={() => {
              void loadMemories();
              void fetchSemanticData(memorySearch, approvalTab);
            }}
          >
            <RefreshCw size={15} /> Refresh memories
          </button>
          {showStructuredList && (
            <button
              type="button"
              className="secondary-button"
              disabled={reindexing || effectiveEmergencyStopped}
              onClick={() => void handleReindexAll()}
            >
              <RefreshCw size={15} /> {reindexing ? 'Re-indexing…' : 'Re-index pending'}
            </button>
          )}
        </div>
      </div>

      {showStructuredList && (
        <div className="feature-panel mt-5">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
            <h3 className="m-0 flex items-center gap-2 text-[#dbe5f8]">
              <BookOpen size={16} className="text-[#b8adff]" /> Knowledge Base Status &amp; Passage Search
            </h3>
            <span className="text-xs text-[#8394b1]">
              {semanticStatus
                ? `${semanticStatus.knowledge.total_documents} docs · ${semanticStatus.knowledge.chunks.indexed} indexed passages · ${semanticStatus.knowledge.chunks.pending + semanticStatus.knowledge.chunks.failed} pending · ${semanticStatus.cache_entries} cached vectors`
                : 'Checking index status…'}
            </span>
          </div>
          <p className="page-description mt-1 mb-3">
            Search your saved notes, guides, and research documents to inspect matched passages and source references.
          </p>

          <form className="memory-form" onSubmit={handleSearchKnowledge}>
            <input
              value={kbQuery}
              onChange={(e) => setKbQuery(e.target.value)}
              placeholder="Search Knowledge Base passages (e.g., SQLite WAL mode, architecture notes)…"
              aria-label="Search knowledge base"
              maxLength={300}
            />
            <button type="submit" className="primary-button" disabled={kbSearching}>
              <Search size={15} /> {kbSearching ? 'Searching…' : 'Search KB'}
            </button>
          </form>

          {kbSearchedOnce && (
            <div className="memory-list mt-3.5" role="list">
              {kbResults.length === 0 ? (
                <p>No matching knowledge passages found.</p>
              ) : (
                kbResults.map((doc) => (
                  <div className="memory-item flex-col items-start gap-1.5" key={doc.id} role="listitem">
                    <div className="w-full flex flex-wrap items-baseline justify-between gap-2">
                      <strong className="text-[#dbe5f8] text-xs">{doc.title}</strong>
                      <span className="text-[11px] text-[#8394b1]">
                        {doc.category || 'General'}
                        {typeof doc.relevance_score === 'number'
                          ? ` · Match ${Math.round(doc.relevance_score * 100)}%`
                          : ''}
                        {kbRetrievalMode ? ` · ${kbRetrievalMode.replace(/_/g, ' ')}` : ''}
                      </span>
                    </div>
                    <p className="m-0 text-xs text-[#b5c4df] leading-relaxed">
                      {doc.matched_passage || doc.summary || ''}
                    </p>
                    {doc.source_reference?.source_url && (
                      <span className="text-[11px] text-[#8394b1] break-all">
                        Source: {doc.source_reference.source_url}
                      </span>
                    )}
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
};
