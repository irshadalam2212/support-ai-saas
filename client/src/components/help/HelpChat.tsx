import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Bot,
  FileText,
  Headset,
  History,
  LifeBuoy,
  LoaderCircle,
  MessageSquarePlus,
  PlugZap,
  SearchX,
  SendHorizontal,
  Trash2,
} from "lucide-react";

import AnswerFeedback from "@/components/assistant/AnswerFeedback";
import AnswerText from "@/components/assistant/AnswerText";
import ConversationList from "@/components/assistant/ConversationList";
import { useAuth } from "@/components/auth/AuthContext";
import HandoverSheet from "@/components/help/HandoverSheet";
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
import { describeLocation, MAX_QUESTION_CHARS, type Feedback } from "@/lib/assistant.api";
import type { WorkspaceSummary } from "@/lib/fastapi.api";
import {
  askHelp,
  deleteHelpConversation,
  getHelpConversation,
  listHelpConversations,
  type HelpConversation,
  type HelpMessage,
} from "@/lib/help.api";
import { isNotConnected } from "@/lib/knowledge.api";
import { cn } from "@/lib/utils";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function Reply({
  message,
  workspaceId,
  onFeedback,
}: {
  message: HelpMessage;
  workspaceId: string;
  onFeedback: (feedback: Feedback | null) => void;
}) {
  const unanswered = message.outcome === "NOT_FOUND" || message.outcome === "UNVERIFIED";
  return (
    <div className="flex gap-3">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
        <Bot aria-hidden="true" className="size-4" />
      </span>
      <div className="min-w-0 flex-1 space-y-3">
        {unanswered ? (
          <p className="flex items-start gap-2 text-sm leading-6 text-muted-foreground">
            <SearchX aria-hidden="true" className="mt-1 size-4 shrink-0" />
            {message.content}
          </p>
        ) : (
          // Citation numbers stay as plain text; they match the list of documents below.
          <AnswerText text={message.content} sourceCount={0} />
        )}
        {message.sources.length > 0 && (
          <div className="space-y-1">
            <p className="text-xs font-medium text-muted-foreground">From our help articles</p>
            <ul className="space-y-1">
              {message.sources.map((source) => {
                const location = describeLocation(source.location);
                return (
                  <li key={source.rank} className="flex items-start gap-2 text-xs text-muted-foreground">
                    <span className="mt-px flex h-4 min-w-4 items-center justify-center rounded bg-muted px-1 text-[0.65rem] font-semibold">
                      {source.rank}
                    </span>
                    <FileText aria-hidden="true" className="mt-px size-3.5 shrink-0" />
                    <span className="min-w-0 break-words">
                      <span className="font-medium text-foreground">{source.document_title}</span>
                      {location && ` · ${location}`}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        )}
        {message.outcome !== "CHAT" && message.outcome !== "CLARIFY" && (
          <AnswerFeedback
            area="help"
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

export default function HelpChat({ workspace }: { workspace: WorkspaceSummary }) {
  const { session } = useAuth();
  const token = session?.access_token;
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = searchParams.get("c");
  const conversationId = requested && UUID.test(requested) ? requested : null;
  const [draft, setDraft] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [handoverOpen, setHandoverOpen] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const listKey = ["help", workspace.id, "conversations"];
  const detailKey = (id: string) => ["help", workspace.id, "conversation", id];

  const listQuery = useQuery({
    queryKey: listKey,
    queryFn: () => listHelpConversations(token!, workspace.id),
    enabled: Boolean(token),
    retry: (count, error) => !isNotConnected(error) && count < 2,
  });
  const notConnected = isNotConnected(listQuery.error);

  const detailQuery = useQuery({
    queryKey: detailKey(conversationId ?? "none"),
    queryFn: () => getHelpConversation(token!, workspace.id, conversationId!),
    enabled: Boolean(token && conversationId),
    retry: (count, error) => !(error instanceof ApiError && error.status === 404) && count < 2,
  });
  const conversation = conversationId ? detailQuery.data : undefined;

  const askMutation = useMutation({
    mutationFn: (question: string) => askHelp(token!, workspace.id, question, conversationId),
    onSuccess: (result) => {
      queryClient.setQueryData<HelpConversation>(detailKey(result.conversation_id), (current) => ({
        id: result.conversation_id,
        title: current?.title ?? result.question.content,
        created_at: current?.created_at ?? result.question.created_at,
        updated_at: result.answer.created_at,
        ticket_number: result.ticket_number,
        handover_offered: result.handover_offered,
        messages: [...(current?.messages ?? []), result.question, result.answer],
      }));
      if (result.conversation_id !== conversationId) setSearchParams({ c: result.conversation_id });
      void queryClient.invalidateQueries({ queryKey: listKey });
    },
    onError: (_error, question) => setDraft((current) => current || question),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => deleteHelpConversation(token!, workspace.id, id),
    onSuccess: () => {
      setDeleteOpen(false);
      setSearchParams({}, { replace: true });
      void queryClient.invalidateQueries({ queryKey: listKey });
    },
  });

  const messages = conversation?.messages ?? [];
  const pendingQuestion = askMutation.isPending ? askMutation.variables : null;
  const lastQuestion = [...messages].reverse().find((m) => m.role === "USER")?.content ?? "";
  const ticketNumber = conversation?.ticket_number ?? null;

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages.length, pendingQuestion, conversationId]);

  /** Keeps the cached conversation in step with a rating that was just saved or taken back. */
  function rated(id: string, messageId: string, feedback: Feedback | null) {
    queryClient.setQueryData<HelpConversation>(detailKey(id), (current) =>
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
          description="It may have been deleted."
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
          icon={LifeBuoy}
          title="How can we help?"
          description={`Ask a question and get an answer from ${workspace.name}'s help articles. If that doesn't solve it, you can pass the conversation to the support team.`}
          action={<Link to="/tickets" className={buttonVariants({ variant: "outline" })}>See my requests</Link>}
        />
      );
    }
    return (
      <>
        <ol className="space-y-6" aria-label="Conversation">
          {messages.map((message) => (
            <li key={message.id}>{message.role === "USER" ? <Question text={message.content} /> : <Reply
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
                Looking for an answer…
              </li>
            </>
          )}
        </ol>
        {!pendingQuestion && conversation?.handover_offered && (
          <div className="mt-6 flex flex-col gap-3 rounded-xl border bg-muted/30 p-4 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm">
              <span className="font-medium">Need a person to help?</span>{" "}
              <span className="text-muted-foreground">Our support team can take it from here.</span>
            </p>
            <Button onClick={() => setHandoverOpen(true)}>
              <Headset aria-hidden="true" />
              Contact support
            </Button>
          </div>
        )}
      </>
    );
  }

  const tooLong = draft.length > MAX_QUESTION_CHARS;
  const blocked = conversationId !== null && detailQuery.isError;
  const canHandOver = Boolean(conversation) && ticketNumber === null && !askMutation.isPending;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Get help"
        description={`Answers from ${workspace.name}'s help articles, and a way to reach the support team.`}
        actions={
          !notConnected && (
            <>
              <Button variant="outline" className="lg:hidden" onClick={() => setHistoryOpen(true)}>
                <History aria-hidden="true" />
                History
              </Button>
              {canHandOver && (
                <Button variant="outline" onClick={() => setHandoverOpen(true)}>
                  <Headset aria-hidden="true" />
                  <span className="hidden sm:inline">Contact support</span>
                  <span className="sm:hidden">Support</span>
                </Button>
              )}
              {conversation && (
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
              <Button
                variant="outline"
                onClick={() => openConversation(null)}
                disabled={askMutation.isPending || !conversationId}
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
            title="Help isn't available yet"
            description="This service doesn't offer the help assistant yet. You can still contact the support team from My requests."
            action={<Link to="/tickets" className={buttonVariants({ variant: "outline" })}>Open my requests</Link>}
          />
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-[16rem_minmax(0,1fr)]">
          <Card className="hidden self-start overflow-hidden py-0 lg:block">
            <h2 className="border-b px-4 py-3 text-sm font-semibold">Your conversations</h2>
            <div className="max-h-[calc(100dvh-16rem)] overflow-y-auto">{history}</div>
          </Card>

          <Card className="flex h-[calc(100dvh-13rem)] min-h-[28rem] flex-col gap-0 overflow-hidden py-0">
            {ticketNumber !== null && (
              <div className="border-b px-4 py-3 sm:px-6">
                <Notice tone="success">
                  This conversation was passed to the support team as request #{ticketNumber}.{" "}
                  <Link to={`/tickets/${ticketNumber}`} className="font-medium underline underline-offset-4">View request</Link>
                </Notice>
              </div>
            )}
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
                <label htmlFor="help-question" className="sr-only">Your question</label>
                <Textarea
                  id="help-question"
                  ref={inputRef}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onKeyDown={onKeyDown}
                  placeholder="Ask about an order, a product, or a policy…"
                  rows={1}
                  className="max-h-40 min-h-11 resize-none"
                  aria-invalid={tooLong || undefined}
                  aria-describedby="help-question-help"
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
              <p id="help-question-help" className={cn("text-xs text-muted-foreground", tooLong && "text-destructive")}>
                {tooLong
                  ? `${draft.length.toLocaleString()} / ${MAX_QUESTION_CHARS.toLocaleString()} characters. Shorten your question.`
                  : "Answers are written by an AI assistant from our help articles and can be incomplete. The support team sees a conversation only if you pass it to them."}
              </p>
            </form>
          </Card>
        </div>
      )}

      {conversation && (
        <ConfirmDialog
          open={deleteOpen}
          onOpenChange={setDeleteOpen}
          title="Delete this conversation?"
          description={
            ticketNumber === null
              ? "Its questions and answers are removed for good."
              : `Its questions and answers are removed for good. Request #${ticketNumber} stays open with the support team.`
          }
          confirmLabel="Delete conversation"
          destructive
          pending={deleteMutation.isPending}
          error={deleteMutation.error?.message}
          onConfirm={() => deleteMutation.mutate(conversation.id)}
        />
      )}

      {conversation && (
        <HandoverSheet
          open={handoverOpen}
          onOpenChange={setHandoverOpen}
          workspaceId={workspace.id}
          conversationId={conversation.id}
          suggestedMessage={lastQuestion}
          onDone={() => {
            void queryClient.invalidateQueries({ queryKey: detailKey(conversation.id) });
            void queryClient.invalidateQueries({ queryKey: listKey });
            void queryClient.invalidateQueries({ queryKey: ["tickets", workspace.id] });
          }}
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
