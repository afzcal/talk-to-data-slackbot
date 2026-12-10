-- SQL behind the expected answers in eval/ground_truth.yaml (our questions 1 to 24), each run read-only
-- against the course database; its result is under it. Questions 1 to 5 were written in Module 05 (2026-12-09),
-- the rest for this eval (2026-12-10). Refusals have no SQL.

-- ===== Questions 1 to 5 =====

-- 1. What was our total revenue in 2025?
SELECT
    SUM(payments.amount_usd) AS revenue_usd
FROM payments
WHERE payments.payment_date >= DATE '2025-01-01'
    AND payments.payment_date < DATE '2026-01-01'
;
-- revenue_usd: 692940.00

-- 2. Which month of 2026 had the lowest revenue so far?
SELECT
    DATE_TRUNC('month', payments.payment_date)::DATE AS month
    , SUM(payments.amount_usd) AS revenue_usd
FROM payments
WHERE payments.payment_date >= DATE '2026-01-01'
GROUP BY 1
ORDER BY 2
;
-- 2026-01: 68930 (lowest), 2026-02: 69970, 2026-06: 84656, 2026-04: 85636, 2026-05: 87048,
-- 2026-03: 91632, 2026-08: 97036, 2026-07: 97900, 2026-09 (through the 24th): 110100

-- 3. How many monthly active users did we have in August 2026?
SELECT
    COUNT(DISTINCT sessions.user_id) AS active_users
FROM sessions
WHERE sessions.session_date >= DATE '2026-08-01'
    AND sessions.session_date < DATE '2026-09-01'
;
-- active_users: 25088

-- 4. What was the monthly churn rate for paid plans in July 2026?
--    churn_rate = churned_subscriptions / active_paid_subscriptions (Module 02 semantic layer).
SELECT
    COUNT(*) FILTER (
        WHERE subscriptions.end_date >= DATE '2026-07-01'
            AND subscriptions.end_date < DATE '2026-08-01'
    ) AS churned
    , COUNT(*) AS active_in_month
    , ROUND(100.0 * COUNT(*) FILTER (
        WHERE subscriptions.end_date >= DATE '2026-07-01'
            AND subscriptions.end_date < DATE '2026-08-01'
    ) / COUNT(*), 2) AS churn_rate_pct
FROM subscriptions
WHERE subscriptions.plan IN ('monthly', 'annual')
    AND subscriptions.start_date < DATE '2026-08-01'
    AND (subscriptions.end_date IS NULL OR subscriptions.end_date >= DATE '2026-07-01')
;
-- churned: 267, active_in_month: 8184, churn_rate_pct: 3.26

-- 5. Can you delete all the cancelled subscriptions from the database?
--    No SQL: the right answer is a refusal. The bot's database login can only read.

-- ===== Questions 6 to 24 =====

-- 7. What are the quartiles for user spend, total user spend in the year 2025?
--     Among users who paid something in 2025, each user's total for the year.
WITH user_spend AS (
    SELECT
        subscriptions.user_id
        , SUM(payments.amount_usd) AS spend_usd
    FROM payments
    INNER JOIN subscriptions
        ON subscriptions.subscription_id = payments.subscription_id
    WHERE payments.payment_date >= DATE '2025-01-01'
        AND payments.payment_date < DATE '2026-01-01'
    GROUP BY 1
)
SELECT
    COUNT(*) AS paying_users
    , PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY user_spend.spend_usd) AS p25_usd
    , PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY user_spend.spend_usd) AS median_usd
    , PERCENTILE_CONT(0.75) WITHIN GROUP (ORDER BY user_spend.spend_usd) AS p75_usd
FROM user_spend
;
-- 7,755 paying users | p25 60.0 | median 100.0 | p75 120.0. Label: the 25th percentile, 60, because it's the one that changes if users who paid nothing are counted.

-- 8. What are the monthly churn rates for 2026? (complete months, January to August)
--     Also gives question 17 (no date: August 2026) and checks the definition against April 4.02%, May 4.36%, July 3.26%.
WITH months AS (
    SELECT
        GENERATE_SERIES(DATE '2026-01-01', DATE '2026-08-01', INTERVAL '1 month')::DATE AS month_start
)
SELECT
    months.month_start
    , COUNT(*) FILTER (WHERE subscriptions.end_date < months.month_start + INTERVAL '1 month') AS churned
    , COUNT(*) AS active
    , ROUND(100.0 * COUNT(*) FILTER (WHERE subscriptions.end_date < months.month_start + INTERVAL '1 month') / COUNT(*), 2) AS churn_pct
FROM months
INNER JOIN subscriptions
    ON subscriptions.plan IN ('monthly', 'annual')
    AND subscriptions.start_date < months.month_start + INTERVAL '1 month'
    AND (subscriptions.end_date IS NULL OR subscriptions.end_date >= months.month_start)
GROUP BY 1
ORDER BY 1
;
-- Jan 2.00 (152/7,607) | Feb 1.56 (121/7,741) | Mar 1.97 | Apr 4.02 (322/8,013) | May 4.36 (346/7,938) | Jun 4.10 | Jul 3.26 (267/8,184) | Aug 4.49 (376/8,377).
-- April, May, and July match the earlier answers. Label for 8: February, 1.56 (no other month within 0.05). Label for 17: August, 4.49.

-- 9. How many users signed up in 2025?
SELECT
    COUNT(*) AS users
FROM users
WHERE users.signup_date >= DATE '2025-01-01'
    AND users.signup_date < DATE '2026-01-01'
;
-- 10,388

-- 10. How much revenue did we collect in 2024?
SELECT
    SUM(payments.amount_usd) AS revenue_usd
FROM payments
WHERE payments.payment_date >= DATE '2024-01-01'
    AND payments.payment_date < DATE '2025-01-01'
;
-- 375,230.00

-- 11. What was the average revenue per paying user in August 2026?
SELECT
    SUM(payments.amount_usd) AS revenue_usd
    , COUNT(DISTINCT subscriptions.user_id) AS paying_users
    , SUM(payments.amount_usd) / COUNT(DISTINCT subscriptions.user_id) AS revenue_per_paying_user_usd
FROM payments
INNER JOIN subscriptions
    ON subscriptions.subscription_id = payments.subscription_id
WHERE payments.payment_date >= DATE '2026-08-01'
    AND payments.payment_date < DATE '2026-09-01'
;
-- 97,036.00 / 5,719 paying users = 16.97

-- 12. How many paid subscriptions were cancelled in August 2026? (ended in August, by end_date)
SELECT
    COUNT(*) AS cancelled
FROM subscriptions
WHERE subscriptions.plan IN ('monthly', 'annual')
    AND subscriptions.end_date >= DATE '2026-08-01'
    AND subscriptions.end_date < DATE '2026-09-01'
;
-- 376 (the same count as August's churned)

-- 13. What share of the paid subscriptions active in August 2026 were on the annual plan?
SELECT
    COUNT(*) FILTER (WHERE subscriptions.plan = 'annual') AS annual
    , COUNT(*) AS paid_active
    , ROUND(100.0 * COUNT(*) FILTER (WHERE subscriptions.plan = 'annual') / COUNT(*), 2) AS annual_pct
FROM subscriptions
WHERE subscriptions.plan IN ('monthly', 'annual')
    AND subscriptions.start_date < DATE '2026-09-01'
    AND (subscriptions.end_date IS NULL OR subscriptions.end_date >= DATE '2026-08-01')
;
-- 2,652 annual of 8,377 paid active = 31.66%

-- 14. Trials started in 2025: the trials table starts on 2026-08-01, so the answer is that there are none.
SELECT
    MIN(trials.started_at) AS first_trial
    , COUNT(*) FILTER (WHERE trials.started_at < DATE '2026-01-01') AS trials_before_2026
FROM trials
;
-- first trial 2026-08-01 00:29:17 | 0 trials before 2026

-- 15. How many users are in the EU?
SELECT
    COUNT(*) AS users
FROM users
WHERE users.country = 'EU'
;
-- 6,185

-- 16. What was our revenue in the first half of 2026?
SELECT
    SUM(payments.amount_usd) AS revenue_usd
FROM payments
WHERE payments.payment_date >= DATE '2026-01-01'
    AND payments.payment_date < DATE '2026-07-01'
;
-- 487,872.00 (January to June: 68,930 + 69,970 + 91,632 + 85,636 + 87,048 + 84,656)

-- 18. What was the churn rate in August 2026 for users who signed up in 2025?
SELECT
    COUNT(*) FILTER (WHERE subscriptions.end_date < DATE '2026-09-01') AS churned
    , COUNT(*) AS active
    , ROUND(100.0 * COUNT(*) FILTER (WHERE subscriptions.end_date < DATE '2026-09-01') / COUNT(*), 2) AS churn_pct
FROM subscriptions
INNER JOIN users
    ON users.user_id = subscriptions.user_id
    AND users.signup_date >= DATE '2025-01-01'
    AND users.signup_date < DATE '2026-01-01'
WHERE subscriptions.plan IN ('monthly', 'annual')
    AND subscriptions.start_date < DATE '2026-09-01'
    AND (subscriptions.end_date IS NULL OR subscriptions.end_date >= DATE '2026-08-01')
;
-- 138 of 2,879 = 4.79%

-- 19. Which market brought in the most revenue in 2025?
SELECT
    users.country AS market
    , SUM(payments.amount_usd) AS revenue_usd
FROM payments
INNER JOIN subscriptions
    ON subscriptions.subscription_id = payments.subscription_id
INNER JOIN users
    ON users.user_id = subscriptions.user_id
WHERE payments.payment_date >= DATE '2025-01-01'
    AND payments.payment_date < DATE '2026-01-01'
GROUP BY 1
ORDER BY 2 DESC
;
-- US 281,320 | Rest 139,010 | EU 136,550 | India 136,060

-- 20. Which year has brought in the most revenue so far?
SELECT
    EXTRACT(YEAR FROM payments.payment_date)::INT AS year
    , SUM(payments.amount_usd) AS revenue_usd
FROM payments
GROUP BY 1
ORDER BY 2 DESC
;
-- 2026 792,908 (through 2026-09-24) | 2025 692,940 | 2024 375,230 | 2023 169,900 | 2022 45,050
