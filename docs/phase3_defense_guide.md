# Phase 3 – Defense Guide (every team member must know all of it)

The TA asks each of us alone, and "my teammate did that part" is **not accepted**. Every topic below has 5 parts:

1. 🇪🇬 **ببساطة (Egyptian Arabic)**
2. 🔧 **Technical (English)**
3. 📁 **In our project**: a real file, rule or number
4. ❓ **TA question**
5. ✅ **Suggested answer**

> **Golden rule for the defense:** answer, then **show** it. Open the file, run the command, or point at the log line.

**Numbers to remember:**

| What | Number |
|---|---|
| Source rows (API, 21 Nov 2026) | 1,115,182 |
| Source columns | 49 |
| Columns in the clean file | 48 (`location` not loaded) |
| Dimension tables | 6 |
| Foreign keys on the fact table | 7 |
| Cleaning rules | 23 (6 row rules C01–C06, 17 value rules V01–V17) |
| Pre-load checks | 10 (P01–P10) |
| Post-load checks | 40 PASS/FAIL checks (39 in `quality_checks.sql` + FK09 at load time) + 3 INFO counts |

**Exit codes:**

| Code | Meaning |
|---|---|
| 0 | OK |
| 1 | error |
| 2 | pre-load validation failed |
| 3 | quality check failed |

---

# Part A – Python Cleaning

## A1. What does data cleaning mean?

🇪🇬 **ببساطة:** التنظيف يعني ناخد الداتا الخام اللي جاية من المصدر ونصلّح اللي فيها غلط عشان نقدر نثق فيها ونحللها. زي إنك تغسل الخضار قبل ما تطبخ: مش بترمي الخضار كله، بتشيل الحتة البايظة بس.

🔧 **Technical:** Cleaning applies explicit, documented rules that detect and fix invalid, missing, duplicated or inconsistent values. Each rule has an id, a reason and a counter. The result is typed data that the relational model accepts and the analysis can trust.

📁 **In our project:** `scripts/cleaning.py` has 23 rules.
- `C01`–`C06` reject a row. Example: `C05` rejects a row with an invalid `crash_date`.
- `V01`–`V17` fix one value. Example: `V07` turns speed limit `0` into NULL.
- Every rule is counted in `docs/cleaning_report.md`.

❓ **TA:** "How many rows did you delete during cleaning?"

✅ **Answer:** "We don't delete rows just because something is wrong. We reject a row only when it can't be used at all: no `crash_record_id` or no valid `crash_date`. Everything else is fixed inside the row. The exact numbers are in `cleaning_report.md` and in `staging.cleaning_runs`. The source has no duplicate ids and a complete crash date, so almost nothing is rejected. In our full-size test, with synthetic data and planted errors, 9 of 1,115,182 rows were rejected. On the real data the number is in `cleaning_report.md`, and each rejected row has its reason in `staging.crashes_rejected`."

---

## A2. How are missing values handled?

🇪🇬 **ببساطة:** مش كل قيمة فاضية زي التانية. لو الـ ID أو تاريخ الحادثة مش موجود → الصف ملوش لازمة فبنرفضه. لو حاجة تانية فاضية → بنحط NULL ونسيب الحادثة. وعلم Y/N الفاضي معناه "متسجلش"، مش "لأ".

🔧 **Technical:** The policy depends on the column's role:

| Column type | What happens when it is missing |
|---|---|
| required (PK, `crash_date`) | the row is rejected |
| derived (hour, day, month) | always recomputed from `crash_date` |
| category labels | NULL foreign key, row kept |
| flags | NULL = "not recorded" |
| `injuries_total` with all 4 parts present | rebuilt from the sum of the parts |

Disguised missing values (`UNKNOWN`, `UNABLE TO DETERMINE`) are kept as labels and flagged. They are not deleted.

📁 **In our project:**
- `hit_and_run_i` is empty in about 68 % of rows. We keep it NULL instead of guessing "No".
- `contributory_cause.is_undetermined = TRUE` marks the cause labels that carry no information, so view Q2 can exclude them.
- Rules `C01`, `C05`, `V12`, `V17`.

❓ **TA:** "Why didn't you just drop rows with NULLs?"

✅ **Answer:** "Because almost every crash has some empty field. `lane_cnt` alone is 82 % empty. Dropping NULL rows would delete most of the dataset and bias the results. We drop only what makes a row unusable for all three questions. For the rest, a null-threshold check makes sure the columns we need, like weather, cause and injuries, are at most 1 % NULL."

---

## A3. How are duplicates detected?

🇪🇬 **ببساطة:** بنرتب الصفوف حسب الـ ID، فأي نسختين لنفس الحادثة بيقعوا جنب بعض. لو النسختين متطابقين بالظبط → نشيل الزيادة. لو مختلفين → نحتفظ بأحسن نسخة (اللي فيها تاريخ صح وبيانات أكتر).

🔧 **Technical:** The raw rows are read `ORDER BY btrim(crash_record_id) COLLATE "C"`, so duplicates are adjacent and can be found with constant memory (`group_by_id`).
- All 49 values identical → `C03_DUPLICATE_EXACT`.
- Values differ → `C04_DUPLICATE_ID_CONFLICT`.

`version_rank` keeps the best version: a valid date first, then the most filled fields, then the latest police notification. The choice is deterministic.

📁 **In our project:** `split_duplicates()` in `cleaning.py`. Uniqueness is then proven twice:
- `P07` in Python checks that the clean file is strictly sorted;
- `PK01` in SQL checks `count(*) - count(DISTINCT crash_record_id) = 0`.

The PRIMARY KEY on `core.crashes` makes a duplicate impossible.

❓ **TA:** "Show me how you know there are no duplicate primary keys."

✅ **Answer:** "Three layers. Cleaning keeps one version per id. Check PK01 counts duplicates after the load; it must be 0 or the load is rolled back. And the table has a PRIMARY KEY, so PostgreSQL itself refuses a duplicate. In the bad-data test you can see PK01 FAIL and PostgreSQL error 23505."

---

## A4. How are data types converted?

🇪🇬 **ببساطة:** في الطبقة الخام كل حاجة نص (TEXT). في التنظيف بنحوّل كل عمود لنوعه الصح: التاريخ يبقى TIMESTAMP، الأرقام SMALLINT أو INTEGER، و Y/N تبقى BOOLEAN. لو قيمة مينفعش تتحوّل → NULL ونعدّها.

🔧 **Technical:** Explicit parsers convert each field:
- `parse_timestamp`: `MM/DD/YYYY HH:MI:SS AM` → `datetime`; impossible dates return None.
- `_int`: accepts `4.0` and `1,234` (rule V04); rejects text and SMALLINT/INTEGER overflow (V05).
- `_decimal`: rounds to `NUMERIC(9,6)`.
- `_flag`: Y/N → bool.

PostgreSQL casts again during `COPY` into the typed temp table. Before that, Gate 1 (P05) checks that every value can be cast.

📁 **In our project:** the source really contains `num_units` values like `4.0` and `5.0` (we saw it in the API). Rule `V04` turns them into 4 and 5. The type table is in `phase3_notes.md` §5.

❓ **TA:** "What happens if a text value like 'abc' is in a numeric column?"

✅ **Answer:** "Cleaning sets it to NULL and counts it as `V05_NOT_A_NUMBER`. If one ever slipped through because of a bug, Gate 1 check P05 would fail before loading. And if it still reached COPY, PostgreSQL would refuse to cast it and the transaction would roll back. It can't get into the typed table."

---

## A5. Why must the raw data remain untouched?

🇪🇬 **ببساطة:** الخام هو "الأصل". لو غلطنا في التنظيف، نرجع للأصل ونعيد. لو كنا عدّلنا الخام نفسه، الغلطة تبقى دايمة ومحدش يعرف الداتا الأصلية كانت إيه.

🔧 **Technical:** The raw layer is the system of record for reproducibility and lineage. Phase 3 only `SELECT`s from `staging.crashes_raw`. Cleaned data goes to a separate schema (`core`). Rejected rows are copied, with their original values as JSON, to `staging.crashes_rejected`.

📁 **In our project:** our integration test computes an md5 over every raw row before and after `transform`, and it is identical. A unit test also checks that `transformations.sql` and `phase3_schema.sql` never mention `crashes_raw`.

❓ **TA:** "Did your cleaning change `staging.crashes_raw`?"

✅ **Answer:** "No. The pipeline only reads it, inside a read-only cursor. We proved it with an md5 fingerprint of all rows, identical before and after. You can also compare `relationships.sql` query 4: the raw count is still the original number."

---

## A6. What does pre-load validation do?

🇪🇬 **ببساطة:** قبل ما نحط أي صف في الداتابيز، بنفحص الملف النضيف: الأعمدة صح؟ الأنواع تتحوّل؟ في تكرار؟ الأعداد مظبوطة؟ لو أي حاجة غلط → نوقف فورًا ومنكتبش ولا صف.

🔧 **Technical:** Gate 1 (`validation.py`) has ten checks on the clean file, P01–P10:
- schema and header: an exact 48-column contract, which detects schema changes;
- field count;
- required fields;
- type convertibility and lengths;
- domains;
- id uniqueness;
- row-count reconciliation;
- reject threshold;
- the rejected-file format.

Any failure raises `PreLoadValidationError` → exit code 2, and the database is not touched.

📁 **In our project:** the logs show `Pre-load validation summary:` with 10 `[PASS]` lines. In Scenario B, B1 fails P04, P06 and P07, and the load never starts.

❓ **TA:** "What if the City renames a column tomorrow?"

✅ **Answer:** "Phase 2 already compares the CSV header with our 49 columns and stops on schema drift. In Phase 3, P02 checks that the clean file has exactly our 48 columns in order, and the COPY uses `HEADER MATCH`, so PostgreSQL checks the header too. Nothing is loaded with wrong columns."

---

# Part B – Database Design

## B1. What is relational modeling?

🇪🇬 **ببساطة:** بنقسم الداتا لجداول مترابطة بدل جدول واحد ضخم. كل جدول بيوصف حاجة واحدة، والجداول بتتربط ببعض بمفاتيح.

🔧 **Technical:** Data is organised into tables (relations) with typed columns, keys and constraints. Relationships are expressed with primary and foreign keys. This removes repetition (each label stored once) and lets the database enforce correctness.

📁 **In our project:** instead of repeating "CLEAR" 600,000 times, `core.weather_condition` stores it once with an id. `core.crashes` stores only that small number (`weather_condition_id`).

❓ **TA:** "Why not keep one big table?"

✅ **Answer:** "A wide table repeats every label in every row, lets spelling variants appear, and can't enforce valid categories. With dimensions, each label exists once, a CHECK forces one spelling, and the foreign key guarantees that every crash points to a real category."

---

## B2. What is a star schema?

🇪🇬 **ببساطة:** جدول في النص (Fact) فيه الأحداث والأرقام، وحواليه جداول صغيرة (Dimensions) فيها الأوصاف. لو رسمتها هتبان زي النجمة.

🔧 **Technical:** A dimensional model has a central fact table at a defined grain, plus denormalised dimension tables joined by surrogate keys. It is optimised for `GROUP BY` analysis.

📁 **In our project:**
- The fact is `core.crashes`, with grain = one crash.
- There are 6 dimensions: weather, lighting, road surface, first crash type, contributory cause and damage category.
- `contributory_cause` is a **role-playing dimension**: it is used twice, for the primary and the secondary cause.
- See `docs/er_diagram.png`.

❓ **TA:** "Is this really a star schema? Where is the date dimension?"

✅ **Answer:** "Yes: one fact at crash grain, six dimensions. We considered a date dimension and a location dimension and rejected them on purpose. Our questions need only hour, day of week and year, and those are columns of the fact derived from `crash_date`. The brief also says no unnecessary tables. An extra date table would add a join without answering anything new."

---

## B3. Fact vs dimension tables

🇪🇬 **ببساطة:** الـ Fact = "حصل إيه وكام": كل حادثة وعدد المصابين. الـ Dimension = "في ظروف إيه": الجو، النور، السبب. الـ Fact كبير جدًا (مليون صف)، والـ Dimension صغير (عشرات الصفوف).

🔧 **Technical:**
- **Fact:** events and numeric measures. It is large and holds foreign keys.
- **Dimension:** descriptive attributes used to filter and group. It is small and has a surrogate primary key and a unique natural label.

📁 **In our project:** `core.crashes` has 1.1 M rows. Its measures are `injuries_total`, `injuries_fatal`, `injuries_incapacitating` and `num_units`. A dimension like `core.damage_category` has 3 rows, and `core.weather_condition` has about 12.

❓ **TA:** "Is `crash_type` a dimension?"

✅ **Answer:** "In our model it is a descriptive attribute stored on the fact, also called a degenerate dimension. No question groups by it, so a separate table would not add value. The attributes our questions group by (cause, weather, lighting, damage) are real dimension tables."

---

## B4. Primary keys

🇪🇬 **ببساطة:** المفتاح الأساسي هو "الرقم القومي" للصف: فريد ومينفعش يبقى فاضي.

🔧 **Technical:** A primary key is unique and NOT NULL, and PostgreSQL enforces it with a unique index.
- **Natural key:** comes from the source.
- **Surrogate key:** generated by the database.

📁 **In our project:**
- `core.crashes`: the natural key `crash_record_id`, a 128-character id from the source that also links to the City's People and Vehicles datasets.
- Dimensions: surrogate `SMALLINT GENERATED ALWAYS AS IDENTITY` ids, plus UNIQUE labels. Damage uses fixed ids 1–3.
- Audit tables: `cleaning_runs.run_id`, and the composite key `(run_id, raw_row_number)` on `crashes_rejected`.

❓ **TA:** "Why a surrogate key for the dimensions and a natural key for the fact?"

✅ **Answer:** "The crash id is a real, stable, unique id from the City, and other datasets join on it, so we keep it. Dimension labels are long text that could change spelling, so a small number is faster to join and stable. Our load uses `ON CONFLICT DO NOTHING`, so the ids stay the same between runs. We tested that."

---

## B5. Foreign keys

🇪🇬 **ببساطة:** المفتاح الأجنبي عمود في جدول بيشاور على مفتاح أساسي في جدول تاني. يعني "الحادثة دي جوها رقم 3"، ورقم 3 لازم يكون موجود فعلًا في جدول الجو.

🔧 **Technical:** A foreign key constraint guarantees that every non-NULL value exists in the referenced primary key. It defines an N:1 relationship.

📁 **In our project:** `core.crashes` has 7 FKs:
- `weather_condition_id`, `lighting_condition_id`, `roadway_surface_condition_id`, `first_crash_type_id`, `damage_category_id`;
- `prim_contributory_cause_id` and `sec_contributory_cause_id` (both pointing to `contributory_cause`).

There is also `crashes_rejected.run_id` → `cleaning_runs`. List them live with `docker compose exec postgres psql -f /sql/relationships.sql`.

❓ **TA:** "Why can a foreign key be NULL here?"

✅ **Answer:** "NULL means the label was missing in the source. The crash is still valid and must count in the totals. So the FK is nullable, the relationship is 0..1 from the crash side, and the views use LEFT JOIN. A NULL is not an orphan: an orphan is a value that points to a row that does not exist, and that is what FK01–FK07 check."

---

## B6. Referential integrity

🇪🇬 **ببساطة:** يعني مفيش "مرجع مقطوع": مفيش حادثة بتشاور على جو أو سبب مش موجود.

🔧 **Technical:** Every foreign key value matches an existing parent row. PostgreSQL enforces this on insert, update and delete. Our SQL checks verify it independently with `LEFT JOIN ... WHERE parent IS NULL` (an anti-join).

📁 **In our project:**
- Checks FK01–FK07 look for orphan rows.
- FK09 makes sure every label found its dimension row at load time.
- In Scenario B we set `weather_condition_id = 9999` on a copy: FK01 FAILs, and B3 shows PostgreSQL error `23503 ... violates foreign key constraint`.

❓ **TA:** "If PostgreSQL already enforces FKs, why do you check them again?"

✅ **Answer:** "Defense in depth. FK constraints are implemented with triggers, and a bulk load with `session_replication_role = replica` disables them. A table may also be created without its constraints by mistake. The checks prove integrity whatever happened, and they run before COMMIT. Scenario B shows them catching an orphan on tables without constraints."

---

## B7. Why did we select this schema?

🇪🇬 **ببساطة:** لأنه معمول مخصوص للتلات أسئلة بتوعنا. كل حاجة السؤال بيجمّع عليها بقت جدول، والباقي فضل عمود. ومن غير جداول زيادة ملهاش لازمة.

🔧 **Technical:**
- The design follows the queries: Q2 groups by cause, Q3 by weather × lighting and damage band, Q1 by hour × day.
- Each grouping attribute became a dimension, or a fact column for the time parts.
- The model is the Phase 1 design, hardened in Phase 3 with NOT NULL and CHECK constraints and clean-label checks. It was not rebuilt.
- Audit tables give traceability.

📁 **In our project:** `sql/schema.sql` (Phase 1) + `sql/phase3_schema.sql` (Phase 3 additions) + `docs/er_diagram.png`.

❓ **TA:** "What would you change if a fourth question asked about police beats or community areas?"

✅ **Answer:** "Then a location dimension would be justified, with beat, district and community area. We'd add it as a new dimension with its own surrogate key and one more FK on the fact. The star schema grows easily without touching the other dimensions."

---

## B8. Why a full refresh and not an upsert?

🇪🇬 **ببساطة:** كل مرة بنمسح جدول الحوادث ونملاه من جديد من آخر نسخة raw، بدل ما نحدّث صف صف. ليه؟ لأن Phase 2 أصلاً بتجيب الداتا كلها كل مرة. كده أي بلاغ اتعدّل بيتحدّث لوحده، وأي بلاغ المدينة مسحته بيختفي. وكله جوه transaction واحدة، فلو حاجة فشلت بيرجع الجدول القديم زي ما هو.

🔧 **Technical:**
- `load_fact` = `TRUNCATE core.crashes` + `INSERT ... SELECT` from the cleaned temp table, in the **same transaction** as the dimension load and Gate 2.
- PostgreSQL `TRUNCATE` is transactional: a ROLLBACK restores the old rows.
- An upsert (`INSERT ... ON CONFLICT DO UPDATE`) cannot remove rows that disappeared from the source; it would need an extra delete step.
- Dimensions use `ON CONFLICT DO NOTHING`, so their ids stay stable between runs.
- Trade-off: the full refresh rewrites ~1.1 M rows each run (the whole transform took 2 min 47 s in our full-size sandbox test; the load + quality gate part 1 min 3 s). That is acceptable for a daily batch.

📁 **In our project:** `sql/transformations.sql` (`-- @step load_fact`). The Phase 1 proposal planned an upsert; `docs/phase3_notes.md` §6 explains the change. Scenario D shows the rollback: core was identical before and after the failed run.

❓ **TA:** "Your proposal said upsert. Why did you change it?"

✅ **Answer:** "Because Phase 2 ingests a full snapshot, not changes. Rebuilding from the snapshot is simpler and also handles deleted reports, which an upsert misses. It is safe because the TRUNCATE is in the same transaction as the quality gate: if any mandatory check fails, we roll back and the old table stays."

---

# Part C – SQL

## C1. INNER JOIN vs LEFT JOIN

🇪🇬 **ببساطة:** INNER JOIN بيرجّع بس الصفوف اللي ليها مقابل في الجدولين. LEFT JOIN بيرجّع كل صفوف الجدول الشمال، واللي ملوش مقابل ياخد NULL. يعني INNER ممكن "يوقّع" صفوف من غير ما تحس.

🔧 **Technical:** An INNER JOIN keeps only matching pairs. A LEFT JOIN keeps every left row and fills NULLs where there is no match. Choosing correctly decides whether rows silently disappear.

📁 **In our project:**
- The fact load (`transformations.sql`) and the base view `v_crashes_enriched` use **LEFT JOIN**, so crashes with a missing label are still counted.
- Q2a uses an **INNER JOIN** to the cause dimension, because a crash without a cause can't be ranked.
- Query **J1** in `analytical_queries.sql` prints both row counts for each dimension, showing exactly how many rows an INNER JOIN would lose.

❓ **TA:** "Why does your fact load use LEFT JOIN and not INNER JOIN?"

✅ **Answer:** "The load turns labels into ids. With an INNER JOIN, a crash whose secondary cause is empty would be dropped from the fact table, and we'd lose crashes without noticing. With LEFT JOIN the crash is loaded with a NULL FK. Check FK09 confirms that no non-empty label was left unmapped."

---

## C2. GROUP BY

🇪🇬 **ببساطة:** بيجمّع الصفوف اللي ليها نفس القيمة في مجموعة واحدة، وبعدين نحسب لكل مجموعة: عدد، مجموع، نسبة.

🔧 **Technical:** `GROUP BY` partitions rows by key columns, and aggregate functions are computed per group. `HAVING` filters groups after aggregation; `WHERE` filters rows before it.

📁 **In our project:** Q1a uses `GROUP BY crash_day_of_week, crash_hour` with `HAVING count(*) >= 500`. Q2a uses `GROUP BY contributory_cause_name` with `HAVING count(*) >= 1000`, which ignores small causes because their rates are unstable.

❓ **TA:** "What is the difference between WHERE and HAVING in your Q2 query?"

✅ **Answer:** "WHERE removes rows before grouping: crashes outside 2018–2025 and undetermined causes. HAVING removes whole groups after counting: causes with fewer than 1,000 crashes. You can't put `count(*) >= 1000` in WHERE, because the count doesn't exist yet at that point."

---

## C3. Aggregations

🇪🇬 **ببساطة:** دوال بتلخّص مجموعة صفوف في رقم واحد: COUNT, SUM, AVG, MIN, MAX.

🔧 **Technical:** We use `count(*)`, `count(*) FILTER (WHERE ...)`, `sum`, `avg(CASE WHEN ... THEN 1 ELSE 0 END)` (a rate), `round`, and the window function `RANK() OVER (...)` for ranking.

📁 **In our project:**
- The injury-crash % is `100.0 * count(*) FILTER (WHERE injuries_total > 0) / count(*)`.
- Severe crashes per 1,000 is `1000.0 * count(*) FILTER (WHERE injuries_fatal + injuries_incapacitating > 0) / count(*)`.
- Q3's relative risk divides each group's injury rate by the overall average.

❓ **TA:** "Why `100.0` and not `100`?"

✅ **Answer:** "Both counts are integers. In PostgreSQL integer division truncates, so 37/100 would be 0. Writing `100.0` makes the expression numeric, so we get the real percentage."

---

## C4. SQL views

🇪🇬 **ببساطة:** الـ View = استعلام محفوظ باسم. بنستخدمه زي جدول، بس هو مش بيخزن داتا، كل مرة بيحسب من الجداول الحقيقية.

🔧 **Technical:** A view is a named, stored `SELECT`. It always reflects the current committed data. It hides join logic and gives the dashboard a stable interface.

📁 **In our project:** `sql/views.sql` (Phase 1, unchanged):
- `analytics.v_crashes_enriched` joins the fact to all dimension roles and adds helper flags;
- `v_q1_injury_rate_by_day_hour` has 168 rows (7 days × 24 hours);
- `v_q2_cause_severity` ranks the causes;
- `v_q3_weather_lighting_risk` compares weather × lighting combinations.

After every successful run the pipeline queries them and writes `docs/analytics_report.md`.

❓ **TA:** "If the load fails, do the views show bad data?"

✅ **Answer:** "No. Views read only committed data. On a failed check we ROLLBACK, so the views still show the previous good snapshot. The pipeline also doesn't reach the analytics step."

---

## C5. How do our queries answer the three questions?

🇪🇬 **ببساطة:** كل سؤال من مرحلة 1 ليه View واستعلام بيجاوبه بالظبط، وماغيرناش الأسئلة.

🔧 **Technical:** The window is 2018–2025: complete years with citywide coverage.

| Question | What it computes | Where |
|---|---|---|
| **Q1 (when)** | injury-crash % per day × hour, top 10 cells; weekday/weekend × time band with CASE WHEN | `v_q1_...`, Q1a/Q1b |
| **Q2 (why)** | severe crashes per 1,000 per primary cause (≥ 1,000 crashes, undetermined excluded); primary + secondary pairs | `v_q2_...`, Q2a/Q2b |
| **Q3 (conditions)** | injury rate vs average (relative risk) per weather and lighting; % of crashes over $1,500 | `v_q3_...`, Q3a/Q3b |

📁 **In our project:** `docker compose exec postgres psql -f /sql/analytical_queries.sql` prints all of them. The top answers are in `docs/analytics_report.md`.

❓ **TA:** "Show me the most dangerous hour."

✅ **Answer:** run `docker compose exec postgres psql -c "SELECT * FROM analytics.v_q1_injury_rate_by_day_hour ORDER BY injury_rate_rank LIMIT 5;"` and read the first row: day, hour, injury-crash %.

---

# Part D – Data Quality

## D1. What does data quality mean?

🇪🇬 **ببساطة:** الداتا "كويسة" لو صح، كاملة، مش متكررة، ومتسقة، عشان نقدر نبني عليها قرار. إحنا مش بنقول "شكلها كويس"، إحنا بنقيس بأرقام.

🔧 **Technical:** Data quality is fitness for use, measured along dimensions: uniqueness, completeness, validity, consistency, referential integrity and timeliness/reconciliation. Each one is expressed as an automated rule with a threshold.

📁 **In our project:** there are four layers (cleaning, Gate 1, Gate 2, constraints), and every rule is listed in `DATA_QUALITY.md`.

❓ **TA:** "Which quality dimensions do your checks cover?"

✅ **Answer:**

| Dimension | Checks |
|---|---|
| uniqueness | PK01–PK03 |
| referential integrity | FK01–FK09 |
| completeness | NL01–NL08 |
| validity | NR01–NR10 |
| consistency | CV01–CV04, NR08 |
| reconciliation | RC01–RC06 |

"Plus P01–P10 on the file before loading."

---

## D2. Uniqueness

🇪🇬 **ببساطة:** كل حادثة تتسجل مرة واحدة بس.

🔧 **Technical:** No duplicate primary keys or natural keys. Measured as `count(*) - count(DISTINCT key)`.

📁 **In our project:** PK01 for the fact, PK03 for the dimensions (ids and labels), P07 for the file, and the PRIMARY KEY constraint.

❓ **TA:** "Is a duplicate CRASH_RECORD_ID always an error?"

✅ **Answer:** "In the raw data it's an amended report or a double load, so cleaning resolves it: C03 for exact copies, C04 for different versions. In `core` it must never exist, so PK01 has threshold 0 and is mandatory."

---

## D3. Completeness

🇪🇬 **ببساطة:** الأعمدة المهمة مش فاضية أكتر من الحد المسموح.

🔧 **Technical:** The share of NULLs per column, compared with a threshold that depends on how important the column is.

📁 **In our project:**
- NL01–NL02: 0 % (crash date and time parts);
- NL03–NL07: ≤ 1 % (injuries, cause, weather, lighting, damage), MANDATORY;
- NL08: coordinates ≤ 2 %, WARNING.

❓ **TA:** "Why is `lane_cnt` not in your completeness checks? It is 82 % empty."

✅ **Answer:** "No question uses it, and it's empty in the source itself. That is a property of the data, not a load error. We check completeness only where the answers depend on the column. A rule that always fails would teach people to ignore failures."

---

## D4. Validity

🇪🇬 **ببساطة:** القيمة منطقية ومسموحة: الساعة من 0 لـ 23، مفيش أعداد سالبة، السرعة مضاعف 5.

🔧 **Technical:** Values must fall inside their domain: ranges, sets and formats. These are checked in cleaning (fixes), in Gate 1 (P05/P06), in Gate 2 (NR01–NR09) and by CHECK constraints.

📁 **In our project:**
- Speed limit: a multiple of 5 between 5 and 70 (MUTCD; Illinois maximum). In the source there are 7,949 zeros and 826 invalid values.
- Lane count ≤ 12. The source has values up to 1,191,625.
- Coordinates must be inside Chicago. The 75 zero coordinates become NULL.

❓ **TA:** "Isn't 70 an arbitrary limit?"

✅ **Answer:** "No. 70 mph is the Illinois legal maximum, and US signs use 5-mph steps (MUTCD 2B.13). Values like 99 or 33 can't be real posted limits. We set them to NULL instead of guessing what the officer meant."

---

## D5. Referential integrity (as a quality rule)

🇪🇬 **ببساطة:** كل مرجع في جدول الحوادث لازم يلاقي صاحبه في جدول الأبعاد.

🔧 **Technical:** Orphan detection with an anti-join per FK, plus a load-time label-mapping check.

📁 **In our project:** FK01–FK07 count orphans, FK08 checks that no dimension is empty, FK09 checks that every label was mapped. In B2 the planted `weather_condition_id = 9999` makes FK01 measure 1 → FAIL.

❓ **TA:** "How would an orphan appear if you have FK constraints?"

✅ **Answer:** "Through a load path that bypasses them: disabled triggers, a table created without constraints, or a manual edit. That's why our bad-data test uses `qa_test` tables without constraints. It shows the SQL check catches what the database wouldn't."

---

## D6. Null thresholds

🇪🇬 **ببساطة:** بنحدد أقصى نسبة فاضية مسموحة لكل عمود مهم. لو زادت → في مشكلة كبيرة → نوقف.

🔧 **Technical:** A threshold = the measured source rate + a margin.
- Source rates (API, 21 Nov 2026): weather, lighting, cause and damage are 0 % NULL; `injuries_total` is 0.21 %.
- The 1 % ceiling absorbs daily noise, but catches structural problems such as a broken label mapping (about 100 % NULL) or many unknown labels.

📁 **In our project:** in the Gate 2 failure test, a new snapshot had 2 % unknown damage labels. Cleaning set them to NULL (V16), and NL07 measured 1.93 % > 1 % → FAIL → ROLLBACK, exit 3.

❓ **TA:** "Why not 0 %?"

✅ **Answer:** "Because the source itself has some NULLs, like 0.21 % for injuries. A 0 % threshold would fail every day and people would ignore it. 1 % is about five times the normal rate, and still small enough that the Q2/Q3 rates can't be biased much. It's documented in DATA_QUALITY.md."

---

## D7. Raw vs clean row-count reconciliation

🇪🇬 **ببساطة:** لازم نقدر نقول كل صف خام راح فين: يا اتحمّل في core، يا اترفض ومكتوب ليه. المعادلة: الخام = النضيف + المرفوض.

🔧 **Technical:** `raw_rows = clean_rows + rejected_rows` is enforced at four points:

| Where | How |
|---|---|
| Python | P08 |
| SQL | RC01 (counts), RC02 (fact = clean), RC03 (rejected recorded) |
| SQL, per id | RC04: every raw id is in `crashes` or in `crashes_rejected` |
| database | CHECK constraint `chk_cleaning_counts` on `cleaning_runs` |

📁 **In our project:** `relationships.sql` query 5 shows `raw_rows`, `clean_rows`, `rejected_rows` and `unexplained_rows = 0`. Query 6 shows the rejected rows grouped by rule. Each rejected row keeps its original values in `raw_record` (JSONB).

❓ **TA:** "Raw has 1,115,182 rows and core has fewer. Where are the others?"

✅ **Answer:** run `relationships.sql` and point at it. "The difference equals `rejected_rows`. Here they are by rule, for example 3 exact duplicates and 3 invalid dates, each one with its original values in `staging.crashes_rejected`. RC04 also proves per id that nothing is missing."

---

## D8. Fail-fast validation

🇪🇬 **ببساطة:** أول ما نلاقي مشكلة خطيرة → نوقف فورًا، بصوت عالي، وبرسالة واضحة. مش نكمّل ونقول "تمام".

🔧 **Technical:**
- Mandatory failures raise exceptions: `PreLoadValidationError` and `QualityCheckError`.
- The transaction rolls back.
- The process exits non-zero: 2 or 3.
- The run is marked FAILED with the failed step.
- The summary shows `Status: FAILED`.
- Downstream steps are skipped.

📁 **In our project:** `load_core.py` runs the checks **inside** the load transaction, before COMMIT. `enforce(report)` raises an exception, and `with conn.transaction()` rolls back automatically.

❓ **TA:** "Show me the pipeline stopping."

✅ **Answer:** run `docker compose run --rm transform bad-data-test`, then `echo $LASTEXITCODE`, which prints 3. Point at the `[FAIL]` lines, the `FAILED RULE PK01 / NR01 / FK01 / RC02` lines, `PIPELINE HALTED`, and `Production check: ... UNCHANGED`.

---

## D9. Why should a pipeline stop after a failed check?

🇪🇬 **ببساطة:** لو كمّلنا بداتا غلط، الداشبورد هيطلع أرقام غلط والناس هتاخد قرارات غلط من غير ما تعرف. أحسن نوقف ونصلّح.

🔧 **Technical:** Continuing would publish wrong numbers, and later steps would build on bad data. The error would then be harder to find and more expensive to fix. A loud stop with a non-zero exit lets the orchestrator (Kestra in later phases) alert and retry, and it keeps the last good state.

📁 **In our project:** the Gate 2 failure test shows `The load was ROLLED BACK: core keeps its previous data; the views were not refreshed.` The core fingerprint was identical before and after.

❓ **TA:** "Wouldn't it be better to load the good rows and skip the bad ones?"

✅ **Answer:** "For single bad values, we do exactly that: the cleaning fixes them. The gate checks properties of the whole snapshot, like 2 % of damage missing or duplicate keys. If those fail, the batch as a whole can't be trusted, so we keep the previous good version. Publishing half-trusted data is worse than publishing yesterday's data."

---

# Part E – Implementation

## E1. How does Python communicate with PostgreSQL?

🇪🇬 **ببساطة:** بايثون بيستخدم مكتبة اسمها psycopg 3 عشان يكلّم الداتابيز، بالـ host والـ port والـ user والباسورد اللي جايين من ملف `.env`.

🔧 **Technical:**
- Connection: `psycopg.connect(host, port, dbname, user, password, connect_timeout)` with autocommit, plus explicit `with conn.transaction():` blocks.
- Reading raw: a server-side cursor (`conn.cursor(name="raw_reader")`, 5,000 rows per fetch).
- Bulk load: `cursor.copy("COPY ... FROM STDIN WITH (FORMAT csv, HEADER MATCH)")`, streaming the file in 1 MB chunks.
- Other statements: parameterised queries (`%s`).

📁 **In our project:** `scripts/database.py` (connection with retries), `transformation.py` (cursor), `load_core.py` (COPY + transaction).

❓ **TA:** "Why COPY instead of INSERT?"

✅ **Answer:** "COPY sends all rows in one stream. 1.1 million INSERT statements would take much longer. In our full-size test, COPY plus the fact load plus all quality checks took about one minute."

---

## E2. How do Docker services communicate?

🇪🇬 **ببساطة:** كل الكونتينرز على شبكة واحدة اسمها `crashes_net`، وكل واحد بينادي التاني باسم الخدمة. فبايثون بيكلّم الداتابيز على `postgres:5432` مش `localhost`.

🔧 **Technical:** Compose creates the user-defined bridge network `crashes_net`, and Docker's internal DNS resolves the service names. Inside a container, `localhost` is the container itself.

📁 **In our project:**
- `transform` and `ingestion` share the `x-pipeline-env` block, which sets `DB_HOST: postgres` and `DB_PORT: "5432"`.
- They use `depends_on: postgres: condition: service_healthy`, so they start only after `pg_isready` succeeds.
- `pgadmin` also reaches the database as `postgres`.

❓ **TA:** "Why does `transform` have no healthcheck?"

✅ **Answer:** "It's a one-shot job, not a server. It runs and exits, and its health signal is the exit code: 0, 1, 2 or 3. The healthcheck that matters is on PostgreSQL, and both jobs wait for it."

---

## E3. How does the complete pipeline run?

🇪🇬 **ببساطة:** أمر واحد: `docker compose run --rm transform`. بيقرا الخام، ينضّف، يفحص الملف، يحمّل في جدول مؤقت ثم في الـ star schema، يشغّل فحوصات الجودة، ولو كله تمام يعمل COMMIT ويحدّث التقارير.

🔧 **Technical:**
1. Connect, take the advisory lock (shared with ingestion), apply `phase3_schema.sql` (idempotent), and register the run (RUNNING).
2. Stream the raw rows → `cleaning.py` → clean and rejected CSV files + the cleaning report.
3. **Gate 1**, `validation.py`.
4. One transaction: temp table + COPY → dimensions → fact (TRUNCATE + INSERT with LEFT JOINs) → rejected rows → **Gate 2** → mark the run SUCCESS → COMMIT.
5. Query the views → `analytics_report.md`.
6. Print the summary, write `runs.jsonl`, release the lock.

📁 **In our project:** `scripts/transformation.py` (`TransformPipeline.transform`).

❓ **TA:** "What happens if ingestion runs at the same time?"

✅ **Answer:** "Both jobs ask PostgreSQL for the same advisory lock, number 852026001. The second one is refused with a clear message. We tested it: the transform exited with code 1 while the lock was held. So the raw data can't change in the middle of a transform."

---

## E4. How do we demonstrate successful and failed tests?

🇪🇬 **ببساطة:** نشغّل مرة على الداتا السليمة → كله PASS وexit 0. ونشغّل اختبار الداتا الوحشة → الفحوصات تمسك الأخطاء، البايبلاين يقف، exit 3، والداتا الحقيقية متتلمسش.

🔧 **Technical:**
- **Scenario A:** the `transform` command → 10/10 pre-load PASS, every mandatory post-load check PASS, COMMIT, views return rows, exit 0.
- **Scenario B:** the `bad-data-test` command, on isolated copies only:
  - **B1** – a corrupted copy of 200 clean rows (duplicate id, `-3` injuries, unknown damage label, empty date) → Gate 1 FAILs on P04, P06 and P07;
  - **B2** – schema `qa_test` (1,000 real rows, tables without constraints), with a baseline run first (0 mandatory FAIL, so the copy itself is fine) → planted duplicate PK, `-5` injuries and FK 9999 → PK01, NR01, FK01 and RC02 FAIL;
  - **B3** – the same errors against a constrained copy → PostgreSQL errors 23505, 23514 and 23503.

  Then `qa_test` is dropped, production is fingerprinted as unchanged, and the run exits with 3.

📁 **In our project:** `scripts/bad_data_test.py`, `docs/bad_data_test_report.md`, `docs/test_logs/`, and the unit tests in `tests/`.

❓ **TA:** "How do you know your bad-data test didn't damage the real data?"

✅ **Answer:** "It never writes to `core` or to raw. It works in the separate schema `qa_test` and in temporary files. Before and after, it compares the row counts and load times of `core.crashes` and `staging.crashes_raw`, and the log prints `UNCHANGED`. At the end `qa_test` is dropped. You can check with `\dn`: it's gone."

---

# Live demo script (about 8 minutes, PowerShell)

```powershell
docker compose up -d ; docker compose ps                         # postgres = healthy
docker compose run --rm transform                                # Scenario A -> Exit code 0
docker compose exec postgres psql -f /sql/relationships.sql      # PK/FK list + raw vs clean (unexplained = 0)
docker compose exec postgres psql -c "SELECT * FROM analytics.v_q1_injury_rate_by_day_hour ORDER BY injury_rate_rank LIMIT 5;"
docker compose exec postgres psql -f /sql/analytical_queries.sql # JOINs + the 3 questions
docker compose run --rm transform bad-data-test                  # Scenario B -> FAIL lines + PIPELINE HALTED
echo $LASTEXITCODE                                               # 3
docker compose exec postgres psql -c "SELECT count(*) FROM core.crashes;"   # same number as after Scenario A
```

**In pgAdmin:** open Servers → Chicago Crashes (Docker) → chicago_crashes → Schemas → core → Tables → `crashes` → Constraints, to show the PK, the FKs and the CHECKs. pgAdmin's ERD tool (right-click the database) draws the relationships, or show `docs/er_diagram.png`.

**Who says what:** each of us should be able to run every step. Practise by switching roles: one types, one explains.
