import React from 'react';
import { Search, Plus, X, Edit2, Check, Trash2, AlertCircle, History, RefreshCw } from 'lucide-react';
import type { ConversationSummary } from '../utils/chatStream';

export interface ConversationHistoryProps {
  historyDrawerOpen: boolean;
  setHistoryDrawerOpen: (open: boolean) => void;
  conversations: ConversationSummary[];
  historyLoading: boolean;
  historyError: string;
  loadConversations: () => Promise<void>;
  historySearch: string;
  setHistorySearch: (search: string) => void;
  filteredHistory: ConversationSummary[];
  conversationId: string | null;
  selectConversation: (id: string) => void;
  newConversation: () => Promise<void>;
  sending: boolean;
  editingConvId: string | null;
  editingTitle: string;
  setEditingTitle: (title: string) => void;
  setEditingConvId: (id: string | null) => void;
  submitRenameConversation: (id: string) => Promise<void>;
  confirmDeleteId: string | null;
  setConfirmDeleteId: (id: string | null) => void;
  confirmDeleteConversation: (id: string) => Promise<void>;
  startRenameConversation: (conv: ConversationSummary) => void;
  formatRelativeActivity: (dateStr: string) => string;
}

export const ConversationHistory: React.FC<ConversationHistoryProps> = ({
  historyDrawerOpen,
  setHistoryDrawerOpen,
  conversations,
  historyLoading,
  historyError,
  loadConversations,
  historySearch,
  setHistorySearch,
  filteredHistory,
  conversationId,
  selectConversation,
  newConversation,
  sending,
  editingConvId,
  editingTitle,
  setEditingTitle,
  setEditingConvId,
  submitRenameConversation,
  confirmDeleteId,
  setConfirmDeleteId,
  confirmDeleteConversation,
  startRenameConversation,
  formatRelativeActivity,
}) => {
  return (
    <>
      {historyDrawerOpen && (
        <div
          className="history-backdrop"
          onClick={() => setHistoryDrawerOpen(false)}
          aria-hidden="true"
        />
      )}
      <aside
        className={`history-sidebar ${historyDrawerOpen ? "history-open" : ""}`}
        aria-label="Conversation history"
      >
        <div className="history-header">
          <strong><History size={15}/> Conversations</strong>
          <div className="history-header-actions">
            <button
              type="button"
              className="icon-button"
              onClick={() => void loadConversations()}
              title="Refresh conversations"
              aria-label="Refresh conversations"
            >
              <RefreshCw size={14}/>
            </button>
            <button
              type="button"
              className="primary-button new-chat-btn"
              onClick={() => void newConversation()}
              disabled={sending}
              title="Start new conversation"
            >
              <Plus size={14}/> New
            </button>
            <button
              type="button"
              className="icon-button mobile-history-close"
              onClick={() => setHistoryDrawerOpen(false)}
              aria-label="Close history"
            >
              <X size={16}/>
            </button>
          </div>
        </div>

        <div className="history-search">
          <Search size={14}/>
          <input
            value={historySearch}
            onChange={e => setHistorySearch(e.target.value)}
            placeholder="Search conversations…"
            aria-label="Search conversations"
            maxLength={100}
          />
          {historySearch && (
            <button
              type="button"
              className="icon-button"
              onClick={() => setHistorySearch("")}
              aria-label="Clear search"
            >
              <X size={13}/>
            </button>
          )}
        </div>

        {historyError && (
          <div className="history-error" role="alert">
            <span><AlertCircle size={13}/> {historyError}</span>
            <button type="button" className="secondary-button" onClick={() => void loadConversations()}>
              Retry
            </button>
          </div>
        )}

        <div className="history-list" role="list">
          {historyLoading && conversations.length === 0 ? (
            <div className="history-empty" role="status">Loading conversations…</div>
          ) : filteredHistory.length === 0 ? (
            <div className="history-empty">
              {historySearch ? "No matching conversations found." : "No saved conversations yet. Start chatting!"}
            </div>
          ) : (
            filteredHistory.map(conv => {
              const isActive = conv.id === conversationId;
              const isEditing = editingConvId === conv.id;
              const isConfirmingDelete = confirmDeleteId === conv.id;

              return (
                <div
                  key={conv.id}
                  role="listitem"
                  className={`history-item ${isActive ? "active" : ""}`}
                >
                  {isEditing ? (
                    <div className="history-rename-row">
                      <input
                        value={editingTitle}
                        onChange={e => setEditingTitle(e.target.value)}
                        maxLength={120}
                        autoFocus
                        aria-label="Edit conversation title"
                        onKeyDown={e => {
                          if (e.key === "Enter") void submitRenameConversation(conv.id);
                          if (e.key === "Escape") setEditingConvId(null);
                        }}
                      />
                      <button
                        type="button"
                        className="icon-button"
                        onClick={() => void submitRenameConversation(conv.id)}
                        aria-label="Save title"
                      >
                        <Check size={14}/>
                      </button>
                      <button
                        type="button"
                        className="icon-button"
                        onClick={() => setEditingConvId(null)}
                        aria-label="Cancel rename"
                      >
                        <X size={14}/>
                      </button>
                    </div>
                  ) : isConfirmingDelete ? (
                    <div className="history-confirm-delete">
                      <span>Delete this chat?</span>
                      <div className="history-confirm-actions">
                        <button
                          type="button"
                          className="danger-button"
                          onClick={() => void confirmDeleteConversation(conv.id)}
                        >
                          Delete
                        </button>
                        <button
                          type="button"
                          className="secondary-button"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="history-select-btn"
                        onClick={() => selectConversation(conv.id)}
                        aria-current={isActive ? "true" : undefined}
                      >
                        <div className="history-title-row">
                          <strong className="history-title">{conv.title}</strong>
                          <small className="history-time tabular-nums">{formatRelativeActivity(conv.updated_at)}</small>
                        </div>
                        {conv.last_message && (
                          <p className="history-preview">{conv.last_message}</p>
                        )}
                      </button>
                      <div className="history-item-actions">
                        <button
                          type="button"
                          className="icon-button"
                          onClick={() => startRenameConversation(conv)}
                          title="Rename conversation"
                          aria-label={`Rename ${conv.title}`}
                        >
                          <Edit2 size={13}/>
                        </button>
                        <button
                          type="button"
                          className="icon-button delete-icon"
                          onClick={() => setConfirmDeleteId(conv.id)}
                          title="Delete conversation"
                          aria-label={`Delete ${conv.title}`}
                        >
                          <Trash2 size={13}/>
                        </button>
                      </div>
                    </>
                  )}
                </div>
              );
            })
          )}
        </div>
      </aside>
    </>
  );
};
