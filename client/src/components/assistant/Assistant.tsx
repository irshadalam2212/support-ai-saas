import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  Check,
  Copy,
  History,
  LoaderCircle,
  MessageSquarePlus,
  PlugZap,
  SearchX,
  SendHorizontal,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  TriangleAlert,
} from "lucide-react";

import AnswerFeedback from "@/components/assistant/AnswerFeedback";
import AnswerSources from "@/components/assistant/AnswerSources";
import AnswerText from "@/components/assistant/AnswerText";
import ConversationList from "@/components/assistant/ConversationList";
import DocumentPicker from "@/components/assistant/DocumentPicker";
import { useAuth } from "@/components/auth/AuthContext";
import ConfirmDialog from "@/components/shared/ConfirmDialog";
import EmptyState from "@/components/shared/EmptyState";
import ErrorState from "@/components/shared/ErrorState";
import LoadingState from "@/components/shared/LoadingState";
import Notice from "@/components/shared/Notice";
import PageHeader from "@/components/shared/PageHeader";
import { Button, buttonVariants } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Textarea } from "@/components/ui/textarea";
import { ApiError } from "@/lib/api";
import {
  askQuestion,
  deleteConversation,
  getConversation,
  isNotFound,
  listConversations,
  MAX_QUESTION_CHARS,
  plainAnswer,
  type AssistantMessage,
  type ConversationDetail,
  type Feedback,
} from "@/lib/assistant.api";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import { isNotConnected, listSources } from "@/lib/knowledge.api";
import { cn } from "@/lib/utils";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 2000);
    return () => window.clearTimeout(timer);
  }, [copied]);
  return (
    <Button
      type="button"
      variant="ghost"
      size="xs"
      onClick={() => {
        navigator.clipboard.writeText(text).then(
          () => { setFailed(false); setCopied(true); },
          () => setFailed(true),
        );
      }}
    >
      {copied ? <Check aria-hidden="true" /> : <Copy aria-hidden="true" />}
      {copied ? "Copied" : failed ? "Couldn't copy" : "Copy answer"}
    </Button>
  );
}

function Answer({
  message,
  workspaceId,
  onFeedback,
}: {
  message: AssistantMessage;
  workspaceId: string;
  onFeedback: (feedback: Feedback | null) => void;
}) {
  const [openRanks, setOpenRanks] = useState<ReadonlySet<number>>(new Set());
  const [showOthers, setShowOthers] = useState(false);
  const [highlighted, setHighlighted] = useState<number | null>(null);
  const sourcesRef = useRef<HTMLDivElement>(null);
  // Nothing found, or an answer that failed the check and so is not shown: said plainly, with the
  // sections that were searched still available below.
  const notFound = isNotFound(message);
  const unverified = message.outcome === "UNVERIFIED";
  // A question back or a greeting: no sources to check and nothing to copy.
  const conversational = message.outcome === "CLARIFY" || message.outcome === "CHAT";
  // Older answers have no outcome; they were not checked.
  const answer = !notFound && !unverified && !conversational;

  function toggle(rank: number) {
    setOpenRanks((current) => {
      const next = new Set(current);
      if (next.has(rank)) next.delete(rank);
      else next.add(rank);
      return next;
    });
  }

  /** A citation was clicked: open its source and bring it into view. */
  function cite(rank: number) {
    setOpenRanks((current) => new Set(current).add(rank));
    if (message.sources.some((s) => s.rank === rank && !s.cited)) setShowOthers(true);
    setHighlighted(rank);
    // After the panel has opened.
    requestAnimationFrame(() => {
      sourcesRef.current
        ?.querySelector<HTMLElement>(`li[data-rank="${rank}"] button`)
        ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    });
  }
  return (
    <div className="flex gap-3">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
        <Bot aria-hidden="true" className="size-4" />
      </span>
      <div className="min-w-0 flex-1 space-y-3">
        {notFound || unverified ? (
          <p className="flex items-start gap-2 text-sm leading-6 text-muted-foreground">
            {unverified
              ? <ShieldAlert aria-hidden="true" className="mt-1 size-4 shrink-0" />
              : <SearchX aria-hidden="true" className="mt-1 size-4 shrink-0" />}
            {message.content}
          </p>
        ) : (
          <AnswerText
            text={message.content}
            sourceCount={message.sources.length}
            onCite={cite}
          />
        )}
        {answer && !message.grounded && (
          <p className="flex items-start gap-1.5 text-xs text-warning">
            <TriangleAlert aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
            This answer doesn't point to a source. Check it against your documents before using it.
          </p>
        )}
        <AnswerSources
          ref={sourcesRef}
          sources={message.sources}
          openRanks={openRanks}
          onToggle={toggle}
          showOthers={showOthers}
          onToggleOthers={() => setShowOthers((value) => !value)}
          highlighted={highlighted}
        />
        {answer && (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <CopyButton text={plainAnswer(message.content)} />
            {message.outcome === "ANSWERED" && message.grounded && (
              <span className="flex items-center gap-1 text-xs text-muted-foreground">
                <ShieldCheck aria-hidden="true" className="size-3.5 text-success" />
                Checked against the sources
              </span>
            )}
          </div>
        )}
        {!conversational && (
          <AnswerFeedback
            area="assistant"
            workspaceId={workspaceId}
            messageId={message.id}
            initial={message.feedback}
            onChange={onFeedback}
          />
        )}
      </div>
    </div>
  );
}

function Question({ text }: { text: string }) {
  return (
    <div className="flex justify-end">
      <p className="max-w-[85%] rounded-2xl rounded-br-md bg-muted px-4 py-2.5 text-sm leading-6 whitespace-pre-wrap break-words">
        {text}
      </p>
    </div>
  );
}

export default function Assistant({ workspace }: { workspace: WorkspaceSummary }) {
  const { session } = useAuth();
  const token = session?.access_token;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get("c");
  const conversationId = requested && UUID.test(requested) ? requested : null;
  const [draft, setDraft] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  // Documents the next questions are limited to; empty means all of them.
  const [chosenSources, setChosenSources] = useState<string[]>([]);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const listKey = ["assistant", workspace.id, "conversations"];
  const detailKey = (id: string) => ["assistant", workspace.id, "conversation", id];

  const listQuery = useQuery({
    queryKey: listKey,
    queryFn: () => listConversations(token!, workspace.id),
    enabled: Boolean(token),
    retry: (count, error) => !isNotConnected(error) && count < 2,
  });
  const notConnected = isNotConnected(listQuery.error);

  const documentsQuery = useQuery({
    queryKey: ["knowledge", workspace.id, "ready-for-assistant"],
    queryFn: () => listSources(token!, workspace.id, { q: "", status: "READY", page: 1, pageSize: 100 }),
    enabled: Boolean(token) && !notConnected,
  });
  const readyDocuments = documentsQuery.data?.items ?? [];
  // A chosen document that has since been deleted or re-processed is dropped from the choice.
  const sourceIds = chosenSources.filter((id) => readyDocuments.some((d) => d.id === id));

  const detailQuery = useQuery({
    queryKey: detailKey(conversationId ?? "none"),
    queryFn: () => getConversation(token!, workspace.id, conversationId!),
    enabled: Boolean(token && conversationId),
    retry: (count, error) => !(error instanceof ApiError && error.status === 404) && count < 2,
  });

  const askMutation = useMutation({
    mutationFn: (question: string) => askQuestion(token!, workspace.id, question, conversationId, sourceIds),
    onSuccess: (result) => {
      const key = detailKey(result.conversation_id);
      queryClient.setQueryData<ConversationDetail>(key, (current) =>
        current
          ? { ...current, updated_at: result.answer.created_at, messages: [...current.messages, result.question, result.answer] }
          : {
              id: result.conversation_id,
              title: result.question.content,
              created_at: result.question.created_at,
              updated_at: result.answer.created_at,
              messages: [result.question, result.answer],
            },
      );
      if (result.conversation_id !== conversationId) {
        setSearchParams({ c: result.conversation_id });
      }
      void queryClient.invalidateQueries({ queryKey: listKey });
    },
    onError: (error, question) => {
      // Give the question back so it can be sent again or changed.
      setDraft((current) => current || question);
      if (error instanceof ApiError && error.status === 422) void documentsQuery.refetch();
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteConversation(token!, workspace.id, id),
    onSuccess: () => {
      setDeleteOpen(false);
      // Replaced, not added, so Back does not return to the deleted conversation.
      setSearchParams({}, { replace: true });
      void queryClient.invalidateQueries({ queryKey: listKey });
    },
  });

  const messages = conversationId ? detailQuery.data?.messages ?? [] : [];
  const pendingQuestion = askMutation.isPending ? askMutation.variables : null;

  // Keep the newest message in view.
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, pendingQuestion, conversationId]);

  /** Keeps the cached conversation in step with a rating that was just saved or taken back. */
  function rated(id: string, messageId: string, feedback: Feedback | null) {
    queryClient.setQueryData<ConversationDetail>(detailKey(id), (current) =>
      current ? { ...current, messages: current.messages.map((m) => (m.id === messageId ? { ...m, feedback } : m)) } : current,
    );
  }

  function openConversation(id: string | null) {
    if (askMutation.isPending) return;
    askMutation.reset();
    setHistoryOpen(false);
    setSearchParams(id ? { c: id } : {});
    inputRef.current?.focus();
  }

  function send(event?: FormEvent) {
    event?.preventDefault();
    const question = draft.trim();
    if (!question || question.length > MAX_QUESTION_CHARS || askMutation.isPending) return;
    askMutation.reset();
    setDraft("");
    askMutation.mutate(question);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) send(event);
  }

  const history = (
    <ConversationList
      conversations={listQuery.data}
      loading={listQuery.isPending && Boolean(token)}
      error={notConnected ? null : listQuery.error}
      onRetry={() => void listQuery.refetch()}
      activeId={conversationId}
      onSelect={openConversation}
    />
  );

  function thread() {
    if (conversationId && detailQuery.isPending) return <LoadingState label="Loading conversation" rows={3} />;
    if (conversationId && detailQuery.isError) {
      return detailQuery.error instanceof ApiError && detailQuery.error.status === 404 ? (
        <EmptyState
          icon={SearchX}
          title="Conversation not found"
          description="It may belong to someone else or to another workspace."
          action={<Button variant="outline" onClick={() => openConversation(null)}>Start a new conversation</Button>}
        />
      ) : (
        <ErrorState
          title="Couldn't load this conversation"
          message={detailQuery.error.message}
          onRetry={() => void detailQuery.refetch()}
          retrying={detailQuery.isFetching}
        />
      );
    }
    if (messages.length === 0 && !pendingQuestion) {
      return (
        <EmptyState
          icon={Bot}
          title="Ask about your knowledge base"
          description={
            <>
              Answers come only from <strong className="font-medium text-foreground">Ready</strong> documents in{" "}
              {workspace.name}, and show the sections they came from. Check the sources before sending an answer to a customer.
            </>
          }
          action={<Link to="/knowledge-base" className={buttonVariants({ variant: "outline" })}>Open knowledge base</Link>}
        />
      );
    }
    return (
      <ol className="space-y-6" aria-label="Conversation">
        {messages.map((message) => (
          <li key={message.id}>{message.role === "USER" ? <Question text={message.content} /> : <Answer
                message={message}
                workspaceId={workspace.id}
                onFeedback={(feedback) => rated(conversationId!, message.id, feedback)}
              />}</li>
        ))}
        {pendingQuestion && (
          <>
            <li><Question text={pendingQuestion} /></li>
            <li className="flex items-center gap-3 text-sm text-muted-foreground" role="status">
              <span className="flex size-8 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <LoaderCircle aria-hidden="true" className="size-4 animate-spin" />
              </span>
              Searching the knowledge base…
            </li>
          </>
        )}
      </ol>
    );
  }

  const tooLong = draft.length > MAX_QUESTION_CHARS;
  const blocked = conversationId !== null && detailQuery.isError;

  return (
    <div className="space-y-6">
      <PageHeader
        title="AI assistant"
        description="Answers from your knowledge base, with the sources they came from."
        actions={
          !notConnected && (
            <>
              <Button variant="outline" className="lg:hidden" onClick={() => setHistoryOpen(true)}>
                <History aria-hidden="true" />
                History
              </Button>
              {conversationId && detailQuery.isSuccess && (
                <Button
                  variant="outline"
                  onClick={() => { deleteMutation.reset(); setDeleteOpen(true); }}
                  disabled={askMutation.isPending}
                  aria-label="Delete conversation"
                >
                  <Trash2 aria-hidden="true" />
                  <span className="hidden sm:inline">Delete</span>
                </Button>
              )}
              <Button variant="outline" onClick={() => openConversation(null)} disabled={askMutation.isPending || !conversationId}
                aria-label="New conversation"
              >
                <MessageSquarePlus aria-hidden="true" />
                <span className="sm:hidden">New</span>
                <span className="hidden sm:inline">New conversation</span>
              </Button>
            </>
          )
        }
      />

      {notConnected ? (
        <Card>
          <EmptyState
            icon={PlugZap}
            title="The AI assistant isn't connected yet"
            description="The API server you're connected to doesn't have the assistant yet. Restart it with the latest code and reload this page."
          />
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <Card className="hidden self-start overflow-hidden py-0 lg:block">
            <h2 className="border-b px-4 py-3 text-sm font-semibold">Your conversations</h2>
            <div className="max-h-[calc(100dvh-16rem)] overflow-y-auto">{history}</div>
          </Card>

          <Card className="flex h-[calc(100dvh-13rem)] min-h-[28rem] flex-col gap-0 overflow-hidden py-0">
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6" aria-live="polite" aria-busy={askMutation.isPending}>
              {thread()}
              <div ref={endRef} />
            </div>
            <form onSubmit={send} className="space-y-2 border-t bg-card p-3 sm:p-4">
              {askMutation.isError && (
                <Notice tone="error">
                  {askMutation.error.message}
                  {askMutation.error instanceof ApiError && askMutation.error.status === 503 && " Your question is back in the box."}
                </Notice>
              )}
              <div className="flex items-end gap-2">
                <label htmlFor="assistant-question" className="sr-only">Your question</label>
                <Textarea
                  id="assistant-question"
                  ref={inputRef}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={onKeyDown}
                  placeholder="Ask about a policy, process, or product…"
                  rows={1}
                  className="max-h-40 min-h-11 resize-none"
                  aria-invalid={tooLong || undefined}
                  aria-describedby="assistant-question-help"
                  disabled={blocked}
                />
                <Button
                  type="submit"
                  size="icon"
                  className="size-11 shrink-0"
                  disabled={!draft.trim() || tooLong || askMutation.isPending || blocked}
                  aria-label="Send question"
                >
                  {askMutation.isPending ? <LoaderCircle aria-hidden="true" className="animate-spin" /> : <SendHorizontal aria-hidden="true" />}
                </Button>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
                <DocumentPicker
                  documents={readyDocuments}
                  selected={sourceIds}
                  onChange={setChosenSources}
                  disabled={askMutation.isPending}
                />
                <p id="assistant-question-help" className={cn("text-xs text-muted-foreground", tooLong ? "text-destructive" : "hidden sm:block")}>
                  {tooLong
                    ? `${draft.length.toLocaleString()} / ${MAX_QUESTION_CHARS.toLocaleString()} characters. Shorten your question.`
                    : "Enter to send, Shift+Enter for a new line. Only you can see your conversations."}
                </p>
              </div>
            </form>
          </Card>
        </div>
      )}

      {conversationId && (
        <ConfirmDialog
          open={deleteOpen}
          onOpenChange={setDeleteOpen}
          title="Delete this conversation?"
          description="Its questions, answers, and quoted sources are removed for good. Your documents are not affected."
          confirmLabel="Delete conversation"
          destructive
          pending={deleteMutation.isPending}
          error={deleteMutation.error?.message}
          onConfirm={() => deleteMutation.mutate(conversationId)}
        />
      )}

      <Sheet open={historyOpen} onOpenChange={setHistoryOpen}>
        <SheetContent side="left" className="data-[side=left]:w-full data-[side=left]:sm:max-w-sm">
          <SheetHeader>
            <SheetTitle>Your conversations</SheetTitle>
          </SheetHeader>
          <div className="min-h-0 flex-1 overflow-y-auto">{history}</div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
