# Test logs – PASS / FAIL scenarios (development sandbox)

These are the **unedited console logs** of real pipeline runs on PostgreSQL 16.15, made on 21 Nov 2026 with the final code. Only the temporary folder paths were shortened to `<work>/`.

> **Test data:** synthetic raw rows in the exact format of the Chicago CSV export, with **known planted problems**. These logs prove that the code behaves correctly. They are **not** the statistics of the real dataset. The real figures come from your own run (see the bottom of this page).

## Pipeline runs

| File | Scenario | Expected | Result |
|---|---|---|---|
| `scenario_A_pass_20k.log` | A – clean pipeline, 20,005 raw rows | exit 0 | exit 0; 19,996 loaded, 9 rejected (5 duplicates); 38/40 PASS, 0 mandatory FAIL, 2 warnings |
| `scenario_A_pass_full_scale_1115182_rows.log` | A – full size, 1,115,182 raw rows | exit 0 | exit 0; 1,115,173 loaded in 2m 47s; 38/40 PASS, 0 mandatory FAIL, 2 warnings |
| `quality_manual_PASS.log` | `quality` command on the full-size data | exit 0 | exit 0; 37/39 PASS, 2 warnings (FK09 runs only during a load) |
| `scenario_B_bad_data_test_FAIL.log` | B – duplicate PK, negative value, orphan FK, missing date | exit 3 | exit 3; B1 fails P04, P06, P07; B2 fails PK01, NR01, FK01, RC02; B3 errors 23505, 23514, 23503; production unchanged |
| `scenario_C_gate1_preload_FAIL.log` | 2 % unreadable crash dates in a new raw snapshot | exit 2 | exit 2 (P09), nothing written to core |
| `scenario_D_gate2_quality_FAIL_rollback.log` | 2 % unknown damage labels in a new raw snapshot | exit 3 | exit 3 (NL07), **ROLLBACK**, previous data kept |
| `scenario_F_empty_raw_FAIL.log` | `transform` before any raw load (empty `staging.crashes_raw`) | exit 1 | exit 1, "run the Phase 2 ingestion first" |

The 2 warnings (`[WARN]`) are **planted on purpose** in the synthetic data: one new weather label (CV04) and injury parts that do not add up (NR10). Warnings are logged but never stop the pipeline.

## SQL outputs (full-size synthetic database)

| File | Command | Shows |
|---|---|---|
| `sql_analytical_queries_output.log` | `psql -f sql/analytical_queries.sql` | the JOIN / GROUP BY / HAVING / CASE queries for the 3 questions, and the INNER vs LEFT JOIN demo |
| `sql_relationships_output.log` | `psql -f sql/relationships.sql` | every PK, FK and CHECK read live from the catalog; raw vs clean reconciliation |

The percentages in these outputs are from synthetic data, so they are **not findings** about Chicago.

In these runs, the database connection used a small test stand-in for psycopg, because psycopg could not be installed in the sandbox. It speaks the real PostgreSQL protocol. All the project code ran unchanged.

## Make the same logs from the real data (Windows PowerShell)

`-T` turns off the pseudo-terminal so the output can be saved; `Out-File -Encoding utf8` keeps the file readable on GitHub.

```powershell
docker compose run --rm -T transform | Out-File -Encoding utf8 docs\test_logs\real_scenario_A_pass.log
echo $LASTEXITCODE                              # 0 = PASS
docker compose run --rm -T transform bad-data-test | Out-File -Encoding utf8 docs\test_logs\real_scenario_B_fail.log
echo $LASTEXITCODE                              # 3 = halted by the quality checks (expected)
```

The same lines are also written to `logs\` by the pipeline itself.
