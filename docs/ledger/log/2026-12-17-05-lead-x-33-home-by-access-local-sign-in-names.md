# 2026-12-17 (Lead: X-33 home by access, local sign-in names)

- Home shows everything a person's access allows; the switch between Developer, Reviewer and Admin is gone.
- Local test sign-ins can carry display names: `LIGHTHOUSE_DEV_NAMES` in `.env` names a git-ignored file (`config/access/*.local.yaml`, lines `<persona key>: <name>`). The sign-in page shows the name and, below it, what the person is. The repository keeps the neutral names.
