"""Setup doctor (spec-workspace-v2 Track C): finds what differs between ``config/workspace.yaml``,
the code and the workspace, reports the access the developer has and lacks, and says what to ask
the workspace administrator for. Read-only: it never edits tracked files or creates anything.

- findings:  one row of the report
- code_scan: workspace-specific literals outside ``config/workspace.yaml``
- report:    terminal table, ``doctor-report.md`` and ``workspace.suggested.yaml``
"""
