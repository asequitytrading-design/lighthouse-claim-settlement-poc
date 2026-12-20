# 2026-12-14 (Lead: AC7 admin error details)

- AC7 built locally: failures keep their details by reference in memory (error chain, traceback, the
  request's log lines; secrets and e-mails masked; 24 h, 500 entries); *View details* on notices for
  `error.details.view`, decided by the policy even in audit mode; other orgs, unknown and expired
  references answer 404. Tested: offline (who sees what in enforce and audit, masking, bounds),
  `npm run build`. Not tested: several app instances (details are per instance), Databricks (AC12).
