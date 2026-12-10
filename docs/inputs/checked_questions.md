# Checked questions: seeds for v2's verified questions

Input for v2 only (`docs/design_v2.md`, "Verified Questions"). These are questions asked of PandasAI in Module 05, each with an answer checked against the database (rechecked 2026-12-09). A few questions from that session aren't here, on purpose.

Each verified question in v2 needs its own SQL, written to the rules in `AGENTS.md` and checked to return the answer below. The design asks for 15 to 30; the rest are new questions, each checked against the database the same way.

1. **Trial conversion rate.** Phrasings asked: "What is the trial conversion rate?", "What share of free trials turn into paid subscriptions?", "Of the trials that have ended, what percentage converted?"
   Answer: 53.3% (828 converted of the 1,553 trials whose 14 days were over by 2026-09-24). Open trials are left out, as `semantic_layer/trials.yaml` says. In Module 05, PandasAI failed all three phrasings with a query error.

2. **Revenue per plan in 2025.**
   Answer: monthly 487,440 USD; annual 205,500 USD (payments joined to subscriptions on `subscription_id`, payment_date in 2025).

3. **Monthly churn rate for paid plans in June 2026.**
   Answer: 4.10% (322 of 7,857 paid subscriptions active at any point in June 2026 ended in June). This is `churn_rate`, the default definition. In Module 05, PandasAI without the business rules answered 4.23%.

4. **Churn of the paid subscriptions active at the start of June 2026.**
   Answer: 4.21% (`churn_rate_month_start`: only subscriptions that started before 2026-06-01, in both the numerator and the denominator).
