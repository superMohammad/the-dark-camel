---
# Copy this file, rename it (no underscore) and edit it. Everything except title and description may be left out.
title: My agent
description: One line that tells you when to pick it.
example: An example task, shown as a hint in the task box.

# Tools it may use. Leave out for all of them.
tools: [run_shell, run_python, read_file, write_file, edit_file, list_files, http_request, http_save_poc]

# Programs that exist for the command line. Leave out for all of them. Groups: basics, c_tools.
# With python3 or a compiler in the list the model can still write its own programs.
commands: [basics]

# Whether commands and Python can reach the network (needed to reach a local target over loopback).
internet: true

# Know-how it always has open (files in skills/). It can open the others itself.
skills: [pentest_recon]

# What a result must pass (files in checks/), besides the built-in check of files and web addresses.
checks: [wstg_validation]

# Extra fields in the result. Types: text, number, yes/no, date, list, or [a, list, of, choices].
result:
  score: number, From 0 to 10
  verdict: [yes, no, unsure]

# Any setting from the Settings panel.
settings:
  max_minutes: 60
---
You are ... Write here who it is, how it works and what a good result looks like.
