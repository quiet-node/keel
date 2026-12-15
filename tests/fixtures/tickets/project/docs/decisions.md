# Decisions

- D1: A purchase import never deletes a stored row. A repair adds a correcting row and keeps the old one, so undo can restore it.
- D2: The summary page shows totals in the account's own currency, never converted.
