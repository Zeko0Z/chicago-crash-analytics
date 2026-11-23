# Analytical Views - results after the last successful load

> Generated automatically by `scripts/transformation.py` (run `20261123T060635Z-9373eb`) after all mandatory quality checks passed. SQL: [`sql/views.sql`](../sql/views.sql), [`sql/analytical_queries.sql`](../sql/analytical_queries.sql).

| View | Rows |
|---|---:|
| `analytics.v_crashes_enriched` | 1,115,837 |
| `analytics.v_q1_injury_rate_by_day_hour` | 168 |
| `analytics.v_q2_cause_severity` | 26 |
| `analytics.v_q3_weather_lighting_risk` | 25 |
| `analytics.v_monthly_trend` | 111 |

## Q1 - most dangerous day x hour (top 5 by injury-crash %)

| day_name | crash_hour | crash_count | injury_crash_pct |
|---|---|---|---|
| Sunday | 2 | 4443 | 20.23 |
| Sunday | 4 | 3013 | 19.88 |
| Wednesday | 21 | 3606 | 19.72 |
| Monday | 22 | 2894 | 19.38 |
| Thursday | 23 | 2955 | 19.36 |

## Q2 - most dangerous primary causes (top 5 by severe crashes per 1,000)

| prim_contributory_cause | crash_count | severe_crashes_per_1000 |
|---|---|---|
| PHYSICAL CONDITION OF DRIVER | 5284 | 104.28 |
| EXCEEDING AUTHORIZED SPEED LIMIT | 1035 | 78.26 |
| UNDER THE INFLUENCE OF ALCOHOL/DRUGS (USE WHEN ARREST IS EFFECTED) | 4247 | 60.04 |
| DISREGARDING TRAFFIC SIGNALS | 18014 | 59.62 |
| DISREGARDING OTHER TRAFFIC SIGNS | 1870 | 49.73 |

## Q3 - riskiest weather x lighting combinations (relative risk, 1.00 = average)

| weather_condition | lighting_condition | crash_count | injury_crash_pct | relative_injury_risk |
|---|---|---|---|---|
| OTHER | DARKNESS, LIGHTED ROAD | 988 | 24.09 | 1.52 |
| FOG/SMOKE/HAZE | DARKNESS, LIGHTED ROAD | 504 | 23.02 | 1.45 |
| RAIN | DARKNESS, LIGHTED ROAD | 23202 | 21.45 | 1.35 |
| CLOUDY/OVERCAST | DARKNESS, LIGHTED ROAD | 2624 | 19.55 | 1.23 |
| RAIN | DAWN | 2026 | 19.50 | 1.23 |
