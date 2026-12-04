-- The reporting grain is one reference per extract and currency (MXN).
-- Aggregate each source before joining to prevent a many-to-many multiplication.
WITH ledger_by_reference AS (
    SELECT reference, COUNT(*) AS row_count, SUM(amount_cents) AS cents
    FROM ledger
    GROUP BY reference
),
bank_by_reference AS (
    SELECT reference, COUNT(*) AS row_count, SUM(amount_cents) AS cents
    FROM bank
    GROUP BY reference
),
reference_keys AS (
    SELECT reference FROM ledger_by_reference
    UNION
    SELECT reference FROM bank_by_reference
),
joined AS (
    SELECT k.reference,
           COALESCE(l.row_count, 0) AS ledger_rows,
           COALESCE(b.row_count, 0) AS bank_rows,
           COALESCE(l.cents, 0) AS ledger_cents,
           COALESCE(b.cents, 0) AS bank_cents
    FROM reference_keys AS k
    LEFT JOIN ledger_by_reference AS l ON l.reference = k.reference
    LEFT JOIN bank_by_reference AS b ON b.reference = k.reference
)
SELECT reference, ledger_rows, bank_rows, ledger_cents, bank_cents,
       ledger_cents - bank_cents AS difference_cents,
       CASE
           WHEN ledger_rows > 1 OR bank_rows > 1 THEN 'Repeated reference'
           WHEN bank_rows = 0 THEN 'Ledger only'
           WHEN ledger_rows = 0 THEN 'Bank only'
           WHEN ledger_cents <> bank_cents THEN 'Amount mismatch'
           ELSE 'Matched'
       END AS status
FROM joined
ORDER BY ABS(ledger_cents - bank_cents) DESC, reference;
