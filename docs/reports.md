# Contract reports

Priscoma can prepare a private report for each user. Open **Reports** in the navigation to create one immediately or configure the weekly email subscription.

## Report contents

The structured report uses the contracts you can read when the report is generated. It lists cancellation deadlines within the chosen 1–365 day look-ahead window and contracts missing a contract number, start date, term, notice period or current cost entry. Deadline calculations use the same contract term rules as reminders. Archived and cancelled contracts are not included.

Reports are private to the user who created them. When a report is opened or emailed, Priscoma checks current permissions again and removes entries for contracts that are no longer visible. Provider and category names are hidden when their own access was revoked. An AI summary is withheld if its source access changed, because it may repeat facts from a contract that is no longer visible.

## AI summary

A report can use the instance default language model or a selected AI profile. The model receives only the structured report facts, with tools disabled. Its response is optional: provider errors, a missing configuration or a report with more than 75 contracts leave the structured report available. Contract text is treated as untrusted input in the summary instructions.

## Weekly email

Each user can enable or disable their subscription, choose a report profile, set a look-ahead window and choose a weekday. The worker checks subscriptions at the existing configured reminder send time, in the application time zone. Reports are uniquely scheduled once per user and calendar week. Email delivery is retried up to two additional times after a failure, and a disabled subscription prevents a pending report from being emailed.

The account must have an email address before a subscription can be enabled. Email uses the user's language. Manual reports do not send email.

## Chat document uploads

The assistant accepts up to five documents on one message, with a combined maximum of 40 MB. Existing per-file type and size checks still apply. The files are stored as individual attachments under the same message and each keeps its own processing status and extracted text in conversation history. A failed file does not prevent other attachments from being processed.
