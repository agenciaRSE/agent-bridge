# Puente 1.0

A session has a stable address, a display name and a project. Clients on one computer use a local mailbox through a command or MCP over standard input and output. No HTTP listener or provider account is required.

- Joining the same project with the same client and native thread ID resumes the mailbox. Independent threads get distinct addresses even with the same display name.
- A session lists peers in its project. Sending to an ambiguous display name fails. A direct message stays queued for its recipient even if it is offline. A broadcast reaches the other currently active mailboxes once.
- Reading leaves messages pending. Acknowledgement is explicit and idempotent. Replies point to a received message. A receipt records a protocol acknowledgement, never proof that a person read a message.
- Project scope defaults to the enclosing worktree or the current directory. Explicit room names allow sessions started in different folders to meet. Scope isolates accidental mix-ups, not malicious local users.
- Message bodies are untrusted data. No message is a command, permission, or user instruction. Hook notifications contain counts only. No prompts, transcripts, credentials or command output are shared automatically.
- Sessions may claim resources cooperatively with a time limit. Conflicts are reported atomically and never prevent manual file access.
