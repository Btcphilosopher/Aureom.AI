# Security

GENII CODE runs programs that were just written, by a template, a model or you, together with packages
from public registries. All of them are treated as untrusted.

## What a program can reach

Every command, including the terminal and the language servers, runs in a
[bubblewrap](https://github.com/containers/bubblewrap) sandbox:

| | |
|---|---|
| Files | The project and its package cache. System directories and toolchains are read-only. Your home directory is not visible. |
| Git data | Read-only, so a build cannot rewrite history or checkpoints |
| Network | Off, except while declared dependencies are installed, or in a terminal you open with network access |
| Environment | Empty apart from what the build needs. Your variables and keys are not passed on. |
| Resources | Limits on time, memory, processes, file size and output. All processes end with the command. |

If bubblewrap cannot be used, nothing runs. `GENII_ALLOW_UNISOLATED=1` switches to resource limits only.
**That is not a sandbox**: programs then have your permissions. The interface shows which kind is active.

What the sandbox does not do: it shares the kernel with your system, so it does not protect against a
flaw in the kernel. While packages are installed, their install scripts have network access.

When GENII CODE itself writes into a project it never follows links, so a program cannot redirect a write
to a file outside.

## What needs your approval

| Action | Assisted mode | Autonomous mode |
|---|---|---|
| Create or change files | Ask | Allowed |
| Install declared dependencies, send code to the configured model | Allowed | Allowed |
| Delete files, replace your edits, return to a checkpoint, commit, branch | **Ask** | **Ask** |

Each can be set per project. The last row can be forbidden but never allowed in advance, except by
starting a command with `--yes`, which approves everything that one job asks for. There is no function
that pushes, merges or deploys.

## Models

- A model is used only if you configure one. Then your instructions and the project files its agents read
  are sent to that provider. Set `send_to_model` to "ask" or "deny" per project, or `GENII_PROVIDER=none`.
- Agents work in a copy. They cannot read files that usually hold credentials, change files of another
  role, reach the network, or write outside the project.
- Text in files, build output and messages is marked as data. Models can still be misled by it, which is
  why their changes go through the same differences, approval and tests as any other.
- Keys are read by the provider's own library. GENII CODE does not store or log them.

## The server

It listens on 127.0.0.1 and accepts only requests with the access token printed at start, addressed to
this computer, from its own pages. The token is kept in a file only you can read. Do not put the server
on a network: it has one user and can run programs.

## Security review

`genii-code ask "Run a security review." -p PROJECT` looks for credentials in the source and for about
twenty dangerous constructs, and asks the installed audit tools about known vulnerabilities in
dependencies. An empty report means that none of these were found, not that the software is secure.
