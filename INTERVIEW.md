# Winfo interview rehearsal

## Opening

> A finance analyst wants to know which suppliers are owed more than five lakh rupees. A SQL query can execute successfully and still overstate that number if it repeats an invoice for every payment. I built a workflow that lets the analyst review the SQL, see how the balance is defined and check the underlying invoices for discrepancies.

The connection to Winfo is natural-language ERP reporting and repeatable validation. Winfo describes these areas in [Ask EBS](https://winfosolutions.com/blogs/how-generative-ai-is-transforming-oracle-ebs-for-enterprises/) and [WinfoTest](https://winfosolutions.com/winfo-ai-solutions/intelligent-test-automation-winfotest/). Describe your demo as a SQLite prototype with synthetic ERP records.

## Three-minute walkthrough

1. **0:00–0:45 · Ask a business question.** Open Enterprise ERP with Manager and Offline. Select **Show outstanding payments by supplier**. Expand the business definitions. Explain how the Payables view sums payments per invoice. Approve the SQL. Eight suppliers have ₹4,879,500 outstanding. Malabar Systems leads with ₹802,500.
2. **0:45–1:10 · Refine it.** Click **Only above ₹5 lakh**. The new SQL uses HAVING after grouping by supplier. Approve it. Six suppliers account for ₹4,108,500. Change Bar to Donut and open Results. Explain that offline questions are curated and the database runs each approved query.
3. **1:10–1:50 · Check the underlying records.** Open Data quality and choose **Reconcile invoice totals with line items**. Review and approve. Invoice 14 and invoice 97 each have ₹500 more in line items than the billed amount. Invoice 119 has no lines. These are seeded exceptions for testing. Describe how an analyst would investigate before acting on them.
4. **1:50–2:25 · Demonstrate enforcement.** Select the Analyst role. The ERP finance checks disappear. In Schema select Employees and review the preview. Replace the SQL with `SELECT salary_inr FROM Employees`, leave the text field and choose **Validate edit**. The database policy blocks it. Explain why schema filtering alone is insufficient.
5. **2:25–3:00 · Show evidence.** Switch to Admin. Open Audit for this session, then Evaluation. Run the offline checks. The expected baseline is 39 saved-result matches and eight blocked requests. Explain that these are regression checks on fixed queries. Live accuracy needs a separate provider-backed run.

## Backup demonstration

Switch to Chinook, choose **Show the top 5 countries by revenue**, approve, choose **Only for 2013**, then **Compare with 2012**. The USA row should show 85.14 and 127.98. Each change pauses for review.

To demonstrate the double-counting rule, replace a proposed Chinook query with the following and validate the edit.

```sql
SELECT SUM(i.Total)
FROM Invoice i
JOIN InvoiceLine l ON i.InvoiceId = l.InvoiceId
```

The rule should block it. There are 412 invoice headers and 2,240 detail rows. The repeated sum would be 20,848.62. The correct total is 2,328.60, obtained by summing headers once or multiplying quantity by unit price at line level. SUM(DISTINCT Total) would also be wrong because two separate invoices can have equal totals.

## Questions to prepare for

- **Why LangGraph?** The workflow pauses for review, resumes with a decision, routes edits through validation and bounds retries. State includes the exact approved statement and clears it on a new request.
- **Where is AI used?** Live mode uses structured LLM output for intent and SQL, then can summarize approved results. Offline mode exercises the same review and database flow through known templates. The glossary retrieves definitions by keyword and current table permissions.
- **How do you measure accuracy?** Compare result rows with saved expectations and independently verify control totals. A different SQL statement can produce equivalent results. Exact row ordering is a limitation of the benchmark.
- **How would you add Oracle?** Introduce a dialect-specific adapter and read-only account, replace SQLite-specific functions, use curated views and database permissions, and repeat the fixture and authorization tests against Oracle.
- **What is still missing for production?** Authenticated identities, separate reviewers, retention policies, encrypted storage, rate limits and validation on unseen questions. Business rules cover known relationships and can miss unusual query shapes.

## Before the interview

Launch the app from the project directory with `.venv/bin/streamlit run app.py --server.address 127.0.0.1`. Use **New conversation** before starting. If you plan to present Live AI, configure your own key and rehearse the same questions in advance. Keep Offline available if internet access or quota fails.
