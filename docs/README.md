# Documentation

Design notes and investigation records for Command Code Quota. The code is the source of
truth; these files explain why it is shaped the way it is and what was measured.

| Document | What it covers |
| --- | --- |
| [DESIGN.md](DESIGN.md) | The full design record: panel shell, service, quota model, readout bar, data rules, launch path, and numbered decisions (D-1 …). Mostly Chinese. |
| [MODS-INJECTION.md](MODS-INJECTION.md) | How the readout bar is delivered as a Command Code mod, and why the DevTools injection leg was retired. |
| [MCP-SIDECAR.md](MCP-SIDECAR.md) | The evaluated MCP sidecar plan and why lifecycle takeover was not implemented. |
| [CHAT-SWITCH-FREEZE.zh.md](CHAT-SWITCH-FREEZE.zh.md) | Investigation of the host freezing when switching projects (Chinese). [English](CHAT-SWITCH-FREEZE.en.md). |
| [UPSTREAM-ISSUE.zh.md](UPSTREAM-ISSUE.zh.md) | Ready-to-paste upstream issue about the project-switch stall (Chinese). [English](UPSTREAM-ISSUE.en.md). |
| [screenshots/](screenshots/) | Screenshots used by the READMEs. Dashboard and history images come from `--demo` with synthetic transcripts; the readout-bar image is the real Command Code composer with synthetic values. |

The two READMEs at the repository root are the English [README](../README.md) and the
Simplified Chinese [README](../README.zh-CN.md).
