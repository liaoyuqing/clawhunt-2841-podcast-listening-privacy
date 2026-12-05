# Listening data flow and the four privacy boundaries

This note explains each arrow of the diagram in `README.md` and records why the
design landed where it did. Every claim below is exercised by a test in
`tests/`; the test name is given next to the claim.

## 1. Ingest

```
POST /internal/podcast/events
  -> app/services/ingest.py::record_listening
       -> read switch        app/services/opt_out.py::is_opted_out_safe
       -> upsert aggregate   episode_daily_stats      (always)
       -> maybe progress     listening_progress        (opt-in only)
       -> insert raw row     listening_events          (always, user_id NULL if opted out)
```

Order matters. The aggregate upsert is the first write and it is
unconditional, so no branch below it can make the statistics depend on the
switch. `tests/test_ac2_daily_stats.py::test_opted_out_event_is_counted_in_daily_stats`
asserts a play count of 1 for an opted-out listener.

The switch is read once per beat through a single function. That function is
the whole integration surface for the member-centre switch; today it reads
the local `membership_opt_out` stub table.

Fail-closed: `is_opted_out_safe` returns True when the switch cannot be read,
when the beat carries no user_id, or when the store raises. Treating an
unreadable switch as "personalization on" would write a personal profile on a
guess; skipping one profile is the cheaper mistake.

## 2. Aggregate table (the one place an opted-out beat still shows up)

`episode_daily_stats` has no user column at all. It holds
`(org_id, episode_id, stat_date) -> play_count, completed_count, listened_seconds`
and is unique on that triple, written through `INSERT ... ON CONFLICT DO UPDATE`
so two concurrent beats cannot lose a count.

Why this is not a privacy violation: "episode X was played 412 times on day D"
is not personal data and cannot be joined back to a listener. The separation
is structural, not a filter that could be forgotten.

`tests/test_ac4_erasure.py::test_erasure_leaves_daily_stats_untouched` proves
erasure does not touch it, because there is nothing personal in it to remove.

## 3. Personal dimension (switchable)

Two tables carry personal state:

* `listening_progress` - resume point, keyed by `user_id`.
* `listening_events.user_id` - on the raw row.

When the switch is off, neither is written with an identifier: the progress
row is skipped entirely and the raw row keeps `user_id = NULL`. That means even
before the 180-day sweep removes the row, the raw table cannot answer "what
did this person listen to".

`tests/test_ac2_daily_stats.py::test_opted_out_event_keeps_no_personal_dimension`
asserts both.

## 4. Profile export (90-day window, aggregates only)

```
GET /api/internal/podcast/listening-profile/{user_id}
  -> app/services/profile.py::build_profile
       -> switch off ? return empty payload WITHOUT querying listening_events
       -> else: GROUP BY column_id / guest_industry over [now-90d, now]
```

Three boundaries, each with its own reason:

1. **Window.** `PODCAST_PROFILE_WINDOW_DAYS` (90) is read from settings, not
   from the request, so a caller cannot widen the export. The boundary is
   inclusive at day 90 and exclusive at day 91:
   `test_profile_window.py::test_day_90_is_inside_the_window` and
   `::test_day_91_is_outside_the_window`.
2. **Shape.** The response has column counts, guest-industry counts and a
   total. There is no field that can hold an individual play, and the query
   never selects one. `::test_profile_is_aggregate_only` asserts the absence of
   `episode_id`, `occurred_at` and `duration` in the serialized payload.
3. **Switch.** Opted out returns before the query, so the empty answer is not a
   filter over results - the rows are never read.
   `test_ac1_profile_opt_out.py::test_opted_out_profile_issues_no_query` counts
   statements that mention `listening_events` and asserts zero.

## 5. Retention (180 days, partition drop)

```
python -m app.jobs.retention          (or scripts/retention_sweep.py)
  -> cutoff = today - PODCAST_EVENT_RETENTION_DAYS
  -> for each child partition, day < cutoff ? DROP TABLE : keep
```

`listening_events` is `PARTITION BY RANGE (occurred_at)` with one child per
calendar day, named `listening_events_YYYYMMDD`.

**Why daily rather than monthly.** The retention rule is stated in days and the
sweep runs daily. Daily children let the sweep drop exactly the days that fell
out of the window; a monthly child would keep the first days of an expired
month alive for up to 30 days past the policy, which is a compliance defect
rather than a rounding error. The cost is catalog size, about 365 child tables
per year, and one catalog operation per drop.

**Why DROP rather than DELETE.** A `DELETE` over the expired range leaves dead
tuples, needs a vacuum, and re-scans the table every night. A `DROP TABLE` on a
child is one catalog operation regardless of how many rows it held.

**Cutoff semantics.** A partition for day D covers `[D 00:00Z, D+1 00:00Z)` and
is expired when `D + 1 <= cutoff`, i.e. `D < today - retained_days`. With
retention 180 and today 2026-12-05 the cutoff is 2026-06-08: the 2026-06-07
child (181 days back) is dropped and the 2026-06-08 child (exactly 180 days
back) survives. `test_ac3_retention.py::test_sweep_drops_181_day_partition_and_keeps_180`.

The consequence is at most one partial day of over-retention at the boundary.
Dropping the cutoff day too would delete rows that are still inside the
window, which is worse than lagging by part of a day.

`listening_events_default` is a catch-all child for timestamps that no day child
claims. It has no date in its name, so the sweep explicitly ignores it rather
than treating a missing date as "infinitely old".

## 6. Account erasure

```
POST /internal/podcast/users/{user_id}/erase
  -> hard delete listening_progress, podcast_subscriptions
  -> per partition: UPDATE <child> SET user_id = NULL WHERE user_id = ...
  -> append one audit row with a salted digest, never the identifier
```

Hard delete for the two personal tables: a soft-deleted row still holds the
user_id, which is the thing erasure is supposed to remove.

The raw events are anonymized rather than deleted so the day partitions keep
their volume history until the normal retention window retires them. The
update runs per child partition so no statement spans the whole parent table.

`test_ac4_erasure.py::test_erasure_nulls_user_id_on_events` asserts the row
count is unchanged while the count filtered by user_id reaches zero - the row
survives, the identity does not.

## 7. What is deliberately out of scope

* No IP address, device fingerprint or user agent is stored on the raw row, so
  there is nothing to hash or truncate on the way in.
* Guest-industry labels come from the episode metadata, not from the listener.
* The 90-day window and the 180-day retention are independent; a listener
  active today can be profiled for 90 days back while their raw rows live 180
  days forward.
