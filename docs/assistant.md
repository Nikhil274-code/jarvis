# Working with Jarvis

These commands run in the Mac voice and text interfaces. The new local commands are excluded from phone requests and automatic rules. Restart Jarvis for source changes to take effect.

## Track work across days

1. Say “Track goal finish statistics assignment by Wednesday.” Use a weekday, tomorrow or a date. “Before Wednesday” means Tuesday is the last work day.
2. Say “List my goals” and use the spoken number. “Focus on goal 2” makes it the default.
3. With a saved document in front, say “Link this file to goal 2” and confirm. “Open the file for goal 2” reopens it. “Check progress on goal 2” reads a limited extract of the saved file locally. Unsaved changes won't appear.
4. Say “Goal 2 progress finished the regression” and “Goal 2 next step write the conclusion.” Only your updates change the tracked progress. The model's review is advisory.
5. Say “What should I work on?” or “Plan goal 2.” Calendar availability ignores all-day entries. With notices enabled in Jarvis.app, an approaching goal can trigger one daily suggestion while you're at the Mac and have at least 55 minutes available.
6. Say “Pause goal 2”, “Resume goal 2”, “Complete goal 2” or “Forget goal 2”. Forgetting clears the goal record, not the linked document or conversation logs.

## Pause an adaptive job

For a request such as “Find my statistics assignment, see what's left and plan my evening”, press Escape during planning or execution to stop between steps. For the next 15 minutes in this process, use “Review paused job”, “Resume job”, “Update job with only plan tomorrow morning” or “Discard paused job”. An action already running may finish. Check the recorded result before resuming. Ordinary single commands and fixed lists of commands do not use this job checkpoint.

## Edit a proposed day

After “Plan my evening”, try “Add revise calculus to my plan”, “Remove calculus from my plan”, “Move my plan to tomorrow morning”, “Undo last plan change”, “Review my plan” or “Discard my plan”. Edits rebuild from calendar availability. Proposals stay in memory for 15 minutes after creation or revision.

“Add that plan to my calendar” writes events. On a partial save, check the first unconfirmed time. Repeat the command within the proposal window to retry remaining blocks. Jarvis checks existing titles and times before adding. Undo applies only to the unsaved proposal.

## Research while you work

“Research free machine learning courses in the background” starts a single persistent brief. Only the search topic goes to search, and Jarvis may fetch article pages. Local synthesis uses up to three sources and waits for the conversation to finish. An in-flight fetch may finish after a pause, but its obsolete result is discarded.

- “Research status”, “Pause research”, “Resume research”, “Retry research”.
- “Update research with only university courses” adds a constraint. “Change research to Python courses” replaces the topic. “Undo research” restores the previous topic. Edits start a fresh lookup.
- “Read my brief” and “Show research sources”. The brief can contain mistakes, and a snippet may substitute for an unavailable article.
- “Cancel research” clears the saved brief. A new brief replaces the previous finished one. A working brief resumes when Jarvis starts again.

## Teach an opening sequence

Say “Record workflow study setup”, then bring the desired apps, documents and pages to the front in order. Pause a couple of seconds on each. Recording samples once a second for up to three minutes or twelve transitions. “Review workflow” previews the current recording. “Save workflow” asks before saving. “Cancel workflow” discards the recording.

“List workflows”, “Review workflow study setup”, “Run workflow study setup”, “Resume workflow study setup” and “Forget workflow study setup” manage saved sequences. Only the latest interrupted position is retained. Replay can repeat the first unverified opening. It uses the default browser for web links, strips query strings and fragments, and may stop at redirects. It does not reproduce mouse gestures, keystrokes, logins, browser profiles or arbitrary business processes.

## Navigate an unfamiliar app

Say “Navigate in this app to Preferences”. Use the label you expect to see. Jarvis reads accessible controls in the front window and suggests one press at a time. Confirm each proposed control. It stops at the destination label, on ambiguity, if the app changes, on a repeated screen or after six presses. It cannot see every custom control. Press Escape to stop between steps.

## Context and evidence

“Where did I leave off?” combines the active goal, research and recent tool activity. Relevant follow-ups may use recent app switches, front window title and recent tool targets. Speech hints expire after 100 seconds. Uncertain follow-up questions can receive a second transcription. “Should I charge my laptop?” reads the actual charging state.

Goals, workflow steps, the last replay position and the research brief live in data/assistant.sqlite3. Normal conversation and action logs are independent. The reliability report distinguishes unverified actions from observed failures. Older entries may have no status.

## Restore the pre-upgrade checkpoint

The hidden .checkpoints folder contains jarvis-before-20261214.tar and its SHA-256 file. The archive contains local personal data and models. Keep it private. Quit Jarvis first. From .checkpoints, verify with `shasum -a 256 -c jarvis-before-20261214.sha256`. Extract into a new empty directory. To restore only code, use the archived jarvis directory in place of the current one after moving the current directory aside, and restore README.md and docs. Keep current data if you want to preserve subsequent activity. A complete rollback including data returns saved state to the backup date. The running socket is recreated at launch. The source comparison covered project files, not a transactional snapshot of live data.
