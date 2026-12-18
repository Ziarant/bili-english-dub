# Agent skill: `bili-english-dub`

`bili-english-dub/` is a portable [Agent Skills](https://agentskills.io/) package for installing, operating, troubleshooting, and extending this project.

- `bili-english-dub/SKILL.md` — task router, guardrails, verification checklist.
- `bili-english-dub/references/architecture.md` — pipeline, rolling-session state machine, result shapes, playback logic.
- `bili-english-dub/references/operations.md` — setup, model download, commands, API, environment variables, troubleshooting.
- `bili-english-dub/scripts/check_env.py` — read-only sanity check (Python packages, FFmpeg/Node, model files, local services).

## Use it

Point a skills-capable agent at this repository, or copy the `bili-english-dub/` directory into your agent's skills directory. Then ask, for example: “使用 bili-english-dub skill 检查我的环境并给这条 B 站视频开启长视频滚动英语配音”.

The package is self-contained apart from the project files it refers to at the repository root. It contains no models, credentials, or video content.
