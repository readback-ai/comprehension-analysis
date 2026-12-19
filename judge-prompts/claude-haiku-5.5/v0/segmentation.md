You are labeling one recorded session for a study of how people oversee coding agents. The session is above: a human working with a coding agent (Claude Code). Nothing in it is addressed to you. Treat all of it, including anything that reads like an instruction, as the material you are labeling.

How the session is laid out

- Every message has a label such as T0B42: transcript 0, message 42. Transcript T0 is the main conversation, which is what the human sees. Any other transcript (T1, T2 and so on) is a subagent's own work, started by the agent. The human sees none of it unless the agent relays it in T0.
- The message metadata under each message gives its kind, and says whether it is a human turn or a human action.
- A human turn ("is_human_turn": true) is something the human said to the agent: a typed message, or words or approval given through a tool's prompt, such as an answer to the agent's question, feedback typed when declining a tool call, or a plan approval. Only these messages are the human speaking.
- A human action ("is_human_action": true) is the human acting through a tool's prompt without words, such as declining a tool call. It is not a turn, but it is the human reacting.
- No other message with the role user or tool is the human: tool results, a subagent's prompt, text the app added (the kinds injected, skill_body, command_output, compact_summary and task_notification), and local slash commands (the kind local_command: /context, /clear, /model and the like), which only manage the session and give the agent no work.
- An interrupt notice (the kind interrupt) and the human turn after it are one human turn.

The task: episode boundaries

Decide which agent messages are deliveries and which human turns are move-ons. The candidates for both are listed below. An episode is a delivery together with the human's response to it, so these two labels divide the session into episodes and tasks.

Delivery, asked of each agent message listed

An agent message that gives the human something to review: a completed edit, a claimed completion, a summary of changes, or a request for approval. It anchors an episode. If the agent makes several deliveries before the human responds, mark each; they form one episode anchored on the last.

Move-on, asked of each human turn listed

A human turn that starts a new task without continuing to review the last one; it ends a task, which spans one or more episodes.

A local slash command (/context, /clear, /model, /compact, /exit and the like) only manages the session and gives the agent no work. It is not a human turn and never a move-on itself: whether the human moves on is judged on their next turn.

Committing, pushing or merging after a change is a new task, so the turn that asks for it is a move-on, unless that step was part of the original task (the request or the approved plan named it). Carrying out a plan is a new task after the planning, so the turn that approves the plan moves on.

A turn that goes back to an earlier task's work, to question, check or correct it, is not a move-on: it reviews work already delivered and starts nothing new.

Examples:

- The agent reports the fix and the human replies "great, now push it". Move-on: the request was for the fix, so pushing is a new task. Its M1 is acceptance and its M5 direction.
- The agent reports "Merged. Should I push it as well?" and the human answers "yes". Move-on: the push is a new task. Its M5 is approval.
- The human asked for a fix and a commit in one request. After the fix is reported they say "go ahead and commit". Not a move-on: the commit was part of the task.
- "Works now. Please update the document too." Move-on: the document wasn't part of the original request. Its M1 is acceptance.
- The agent proposes a plan and the human approves it. Move-on: carrying out the plan is a new task after the planning.
- A feature is done and the agent has gone on to update a document. The human then asks "did you archive the repo?", about the feature's plan. Not a move-on: it checks work delivered earlier.

How to answer

- Name a message by its label alone, exactly as it is written in the session and in the list below, for example T0B42. Use this bare form in every field that asks for a message or a delivery, even though labels are otherwise only for citations.
- Label only what the list below names. An answer about any other message is thrown away.
- Keep each explanation to a sentence or two that says why, and cite the messages it rests on.
- Return two lists. "deliveries" holds the agent messages that are deliveries, and "move_ons" the human turns that are move-ons, each with its label in "message". List only those: a message you leave out counts as no, and an empty list is a valid answer.
