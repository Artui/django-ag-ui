# How a thread is stored

This page is for whoever changes how a run is saved or resumed. What a host sees of it is under
[Which run a resume continues](concepts.md#which-run-a-resume-continues).

## The rule

**The stored row is the thread.** The thread a run leaves is the row it began on, then its new turn, then its own
steps. The model's history decides only what the model reads, so a compaction changes nothing in the thread.

The other way round, the thread can decide what the model reads. A prompt that is sent again cuts the history where its
request records it. Where a compaction removed that request, or left a summary ahead of it, which may tell of what is
cut, the model reads the row up to the prompt instead. With no row, or where a call ahead of the prompt still waits, the
history is cut at that request, if it still holds it, and the summary stays.

So can a host that rewords or deletes a prompt or an answer. `split_saved_run` compares the row with what its last run
stored, and `with_host_changes` makes the same change in the history of the run that is resumed. Where a summary may tell
of the old text, or the history no longer says which text it was, the model reads the row instead, less what the host
added, and a later compaction sums that up. The history records each change it follows, so that the row is not read again
on the next run. A call and its result stay in the history together, since a model is refused one without the other,
and go together where the row is read and no prompt is left ahead of them. A deleted answer that led to no call
takes its reasoning with it. A prompt or an answer that the host added is not sent.

With the first prompt gone, a call can open the history, and a sliding window then keeps its result, which was sent beside
the next prompt, and drops the call. No run is resumed from such a history, and one resumed from before it would lose
the turns between. So `drop_lone_results` takes the result out ahead of the run's next step.

The row is saved twice in a run: at the run's first model request, with the new turn, and as it ends, with the steps.
`OnceResumable` finds that request, and has its history stored as a step snapshot ahead of the row, since
`StepPersistence` stores none before a reply. A resume that answers a call which that history lacks is still refused: the
answer would be dropped. The row is not saved sooner, because a run killed before that request cannot be resumed: the
client goes on from the run before, and the row still has to be that run's. A run that was killed later
missed the second save. It differs from a saved one only in where its steps come from: its log, not the row.

A run that resumes nothing says with its post which part of the row it stands for. `shown_from` finds it:

| The post holds | It stands for |
| --- | --- |
| one new prompt and nothing of the row | no turn: it is added after the row |
| anything else and nothing of the row | the whole row |
| turns of the row, and a start is at or before the first of them | the turns from the last such start on |
| turns of the row, and no start is | the whole row |

A start is the first message of a post that was added to a row. The record in the row lists them in `starts`, since the
client that sent such a post may go on to post only what followed it. The turns ahead of that part stay as they are, with
what a host changed in them. The post replaces the part, as it replaces the whole row where there is no start. So a post
without a prompt that a host put ahead is not taken for one since a lone prompt: no start is recorded before what it
holds. A system or developer message and an activity do not count as held, and a prompt with the id of a stored answer is
new. Where no id is known, a post that opens with the texts of a stored prompt and its answer holds those. So does one that
has any stored prompt with its answer, since a host may have changed what is ahead of them: the part then begins at the
nearest texts ahead of that turn which both have.

The model reads the post alone. A resume of that run reads the row, where it has to, from the start on: `_first_read`
finds it by the first prompt that the run's snapshot lists.

Where a post holds neither the first message of its part nor an answer of it, as an edit of a later prompt posted alone, it
would replace turns that the client never showed it holds. The first save is then left out, and only the run's end
replaces them. If the run is killed, the row stays, and a resume of it reads its log.

A record in the row, an activity of the type `SAVED_RUN_ACTIVITY_TYPE`, says who saved it. `split_saved_run` takes it
out before anything reads the row, and no client is sent it.

| Field | What it says |
| --- | --- |
| `run` | the run that saved the row |
| `last` | the id of the message the row ended on then |
| `began` | the row was saved at the run's first request, and the run has not saved its end |
| `asked` | with `began`: the ids posted to runs that never ended, which may be posted again |
| `said` | the id of each prompt and answer in the row, with a digest of its text, about 56 bytes a message |
| `changed` | what a host had changed in the row before that save: the digests of the old texts, and of the one it left |
| `starts` | the first message of each post that was added after turns it did not hold, while the row has it |
| `waits` | the calls the run ended on that wait on an approval or a question |
| `left` | the calls the run ended on that the page answers |
| `stopped` | why the page started no further run, and its limit |

## What a page stores without a run

`store_stop` is the one write to a row that no run makes. A page that met its limit of rounds gives the last round's results
and says so, and both go into the row of the run that left the calls: the results at the end, the reason in the record as
`stopped`. The record still names that run, and every other field stays, so for a resume the row is what the run left. The
next run writes a record of its own, which is what clears the reason.

It is refused unless the row is as that run left it: its record names the run, its end was saved, the host changed nothing at
the end, and no other run has claimed the thread. It takes results for the calls in `left` alone: a tool may send the model a
prompt of its own beside them, so where the last turn began does not tell. `waits` and `left` are there for this alone. A mount without a run store has nothing else
that tells an approval from a page's call.

A resume of that run gets the results as if it had posted them (`_with_stopped_results`), since the model's history ends
at the open call. So everything after goes by one rule, that of a result that is posted.

The row and the run store are read once more right before the write, and the post is refused if a run began or the thread was
deleted meanwhile. The thread is not claimed in the run store: a start, an approval or a wake at that moment would find it
busy.

The write itself is `save_existing`, where the conversation store has it: it writes only if the thread still has the messages
that the post was judged by. If it does not, the post is judged again, by the thread as it is now. So a run that saved
meanwhile refuses it, a deleted thread is not found, and the same post sent twice at once is answered alike. A post that is
overtaken three times is refused. The write names no parent and no lineage, since it would undo an unlink made since the
read.

Once the results are stored, `settle_stop` asks the run store to stop waiting on the calls they answer, so that the thread is
[not listed as waiting](concepts.md#a-run-that-met-the-pages-limit).

A store without `save_existing` is saved to with `save`. What that leaves, between the last read and the write:

- A run that saves its start has it overwritten. Its next save puts it right, and if it is killed first, its log has the
  copy.
- A thread that is deleted comes back with its messages.

With either store, a run that read the thread before the write, and saves after it, saves it without the results, unless they
were posted to it. Without a run store nothing tells that a run has begun until it saves.

## A thread deleted during a run

A run knows whether its thread was stored. If the view, or the headless start, loaded the thread as it prepared the run, it
was. Otherwise the run asks the conversation store as it begins. If the thread was stored, or once the run has saved it, each
later save is a `save_existing` that asks only whether the thread still exists. So a thread that is deleted during the run
stays deleted, however the run ends, and a new thread, or a fork, is made by the first save. Any other change costs the run
nothing: it replaces the row as before.

A `load` may open a thread to a person who does not own it, and what that person's run saves is a thread of their own. So
`stored_for_caller` counts a loaded thread only if it names the caller as its owner, or `exists` finds it, which is the
owner's as every write is. An anonymous visitor whom `exists` refuses has none.

A headless run given a parent, lineage or routine writes it on the thread first, with a `save_existing` that holds only
while the messages are as it read them. Where they changed, it reads the thread and tries again, and if they change at each
of three tries the start fails with a `RuntimeError` and no link is written. Where the save is refused and they did not
change, as for a thread that `load` opens to someone who does not own it, the thread is saved with `save`.

A queued start keeps with the run's input, as `thread_stored`, that the thread was stored when it was enqueued. If the thread is
gone when a worker takes the run up, no model is asked: the run is finished as `cancelled`, as one that a person cancelled in
the queue is. If it goes in the instant after that, before the worker has read it, the run fails with a `LookupError`, since
the limits of a child session went with its thread.

An answer of an [`AnswersServer`](answers.md) is a stored thread too. One that is deleted while it is written again stays
deleted, and the next request for it runs anew.

A run whose save finds the thread deleted records no wait either, so an approval or a question it ended on can no longer be
answered. Its log and step snapshots are the stores' own: `DefaultConversationStore` leaves those of a live run.

What is left:

- With a store that lacks `save_existing`, a thread deleted during a run comes back when the run saves.
- A thread deleted as a headless start, or its enqueue, links it is stored anew, without its old messages, and the run
  saves into it. A worker of a run queued on a stored thread does not do this.
- A thread deleted before the start reads it is a new one to the run, and its first save makes it: a person wrote to it again.
- A run that was queued by 0.150.0 or older makes a thread that was deleted in the queue anew, since its input does not say
  that the thread was stored.
- A new thread that no save has reached cannot be deleted, so its first save makes it.

## Where a resumed run's thread comes from

`_run_thread` in `django_agui_view.py` reads the stores and returns a `RunThread`. `_left_by` in `agent_session.py` turns
it into messages. The first line that applies is used:

| What is stored | The thread the run left |
| --- | --- |
| the row, saved by the run as it ended | the row as it is |
| the row, saved by the run at its first request | the row, then the steps in its log |
| a row that another run saved, and a log with a copy of the thread the run began on | the copy, then the steps in the log |
| the same, and a copy that lacks a file the row does not hold either | the copy without that file, then the steps in the log |
| the same, and a log without a copy: it is from before 0.131.0, or the store refused the copy | the row matched against the model's history, then what the log says the run was sent, then its steps |
| no log: no `run_store=`, an anonymous caller, or a log that was pruned | the row matched against the model's history |

The last four can hold a text from before a host changed the row, so `with_host_texts` makes the changes in `changed`
again.

Then `with_new_turn` puts the new turn on it. A prompt that is sent again cuts the thread there, a result has to answer
a call that the thread holds, and an id that is taken gets a new one. Every route ends in that function.

The last two lines of the table are the weak ones. Nothing stored says what the run began on, so `with_history` has to
guess it from messages that a compaction may have removed. The logs of the runs before it are not read: until 0.144.0 they
were. A fault found there is better fixed by storing what was missing than by
a finer guess.

A summary in the history says that it was compacted. A prompt sent again can cut that summary off, so a prompt that the
snapshot lists and the history lacks says it too.

`steps_of` reads the steps. The log has them as they were streamed, and the step snapshot adds what is never streamed.

## What was decided

Each of these is a case in `tests/agent/replay/decided.py`, played with the run killed and with it saved. Both have to
leave the same thread.

| Decision | Case |
| --- | --- |
| A turn that only another branch holds leaves the thread, also after a compaction | `another_branch_goes_after_a_compaction`, `another_branch_goes_when_a_killed_run_is_resumed` |
| The old answer to an edited prompt goes | `an_edited_prompt_loses_its_old_answer` |
| A new prompt posted alone, naming no run, is added to the thread | `a_prompt_posted_alone_is_added_to_the_thread` |
| So are the posts of the turns since it: the ones before it stay | `the_turns_posted_since_a_prompt_alone_leave_the_ones_before` |
| A prompt replaced by a picture does not fall back to its old text | `a_picture_in_place_of_a_prompt_drops_its_old_text` |
| A killed run that answered a question keeps the call and its result | `a_killed_run_that_answered_a_question_keeps_both` |
| An answer that broke off stays, as far as it had streamed | `a_half_answer_of_a_killed_run_stays` |
| A prompt the host added, reworded or deleted stays that way | the four cases named `a_prompt_the_host_...` |
| So does an answer the host reworded or deleted | the two cases named `an_answer_the_host_...` |

## What is still lost

- **Without a copy in the log, a resume can lose parts of earlier turns or bring back what was replaced.** This is so for a
  log from before 0.131.0, which [the upgrade to 0.144.0](detached-runs.md#upgrading-to-01440) has you prune. It is also so
  for a copy that the store refused, where the row was saved by another run since or the start was not saved. The cases:
    - The turn of a killed run goes where the next run was killed too and that one is resumed, if the history was
      compacted. Its answer can stay without the prompt.
    - The result of a call goes, with an old log, where its run failed and the next was killed. Rarely calls and notes go
      as well. Neither needs a compaction.
    - An answer that a retry had replaced comes back, and so does the turn after a prompt that was edited.
    - An unanswered prompt of another branch stays in the thread.
    - A thread that was forked from a killed run, by a run that was killed too, lacks the turn of the first.
    - An edit of a prompt from a killed run is refused as compacted out of the history, where the history was compacted and a
      later run was saved. The stored thread stays as it was. A copy that the store refused does
      this only where no start was saved either. It is normally permanent for that message. Logs
      pruned before the killed run is resumed often avoid it, and pruned later they seldom do.
- **A file goes where the log's copy lacks it and the row does not hold it**: the run that had it was killed, so was the
  next, and another branch was saved before that next run is resumed, or its start was not saved. It is a picture the model
  made, or any file that a client sent to a queued run, such as a picture, a document, audio or video. A prompt that was
  only that file goes whole.
- **Without a log, a killed run keeps only what its step snapshots hold.** An answer that broke off is not among it.
- **A file sent as bytes goes where another branch was stored over the thread** and a compaction removed the prompt before
  the run took a snapshot, whether the run was killed or saved. The log's copy names the file and does not hold it. A prompt that was only
  that file is left out.
- **An edit that is posted twice around killed runs can lose the prompt after it**, where the start was not saved, there
  is no log and the history was compacted. The answer to the edit can then stand under the old text.
- **The model can still read a text the host changed** where nothing recorded the change: the row was last saved by a
  release before 0.143.0, or the host saved the thread without the record in it, which it gets from its store.
- **What is not the text of a prompt or an answer stays in what the model reads**: a call and its result, a later answer
  that quotes the old text, a file sent as bytes, and a conversation that the provider holds itself.
- **The model reads a prompt without its bytes** where the row is read in place of a summary: a stored thread does not
  hold the files that it was compacted with.
- **A note or a picture goes where the client posts its whole thread without it**, also where the run it posts to is
  then killed. That is so for the note of a killed run, and for a picture where a prompt was asked again unchanged.
- **Where the host deleted a prompt and the client then edits it, the old answer stays** with no prompt above it, until the
  client posts its whole thread. The row no longer says where the prompt was.
- **A prompt the host added goes** where a run answers a call the server never kept, fails, and is resumed.
- **Without a log, two branches that were sent the same prompt and answered alike can lose one turn**, in a thread
  stored by 0.136.0. So can a turn with a call, after a compaction, two killed runs and an edit.
- **Without a log, in a thread stored by 0.136.0 or where the start was not saved**, a picture the model made can be stored
  twice once a question asked beside it is answered. After a compaction, a killed run that was posted an edit with
  the answer to a question can cost the thread that question and its answer.
- **A prompt a host put ahead of the thread goes** where the client posts its thread without it, that run is killed,
  and the next run resumes the one before. 0.136.0 lost it only when the posted run was saved.
- **The turns before a prompt posted alone go** where the client then posts the turns since it and no start is recorded: the
  host saved the thread without the record in it, or another branch was saved over the thread and a later run than the
  prompt's own was then resumed. So they do where a release before 0.143.0 ran the prompt, was killed, and that run is
  resumed: its log holds the prompt alone.
- **The turns before a prompt posted alone go where its run died before any of it was stored** and the client then posts the
  turns since it: nothing in the row tells that post from a whole thread under new ids. 0.142.0 lost them too.
- **A thread posted whole under new ids can be stored after the turns it repeats** where the host reworded the turns before a
  prompt posted alone. The turns since that prompt are replaced, and the reworded ones stay ahead of the client's old texts.
- **A later stored prompt that is sent alone, edited or not, and names no run replaces the thread**, or the part of it since
  a start. That was not decided.
- **A prompt from before a prompt posted alone cannot be edited on a run that began with that one**: the run is refused, as
  its history does not name the prompt.
- **The model reads an earlier prompt again** where a resume posts it without its answer. 0.136.0 did so only on a turn
  without a picture. The stored thread does not change.

## Checking a change

```console
$ uv run python -m tests.agent.replay --short
$ uv run python -m tests.agent.replay plain:213
$ uv run python -m tests.agent.replay an_edited_prompt_loses_its_old_answer
$ uv run python -m tests.agent.replay
```

The first plays 40 generated sequences of each kind in about two minutes. The next two print one sequence, by its number
or as a decided case: every run, and the thread it left on the last release and on this tree, killed and saved. The last
plays them all, and is the one to run before a pull request.

A killed run has to be stored as its saved twin is. "Right on the last release, wrong now" and "Changes of a host that a
later run loses now" have to say `none`. A sequence that can no longer be compared is not a fix.
