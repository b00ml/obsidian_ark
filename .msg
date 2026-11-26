fix(test): stop three helpers from disagreeing with the code they check

Which `.md` files in the collect data directory are entries is decided in one place
- the plugin skips `categories.md` and `scheduler.md` - but three test helpers
re-derived it as "every `.md`". The day collect gained a catch-up schedule, the
helpers started counting `scheduler.md` as an entry and three lifecycle tests plus
one submit test failed. `RESERVED_NOTES` and `is_entry_note()` now hold that rule
once, and the helpers apply it instead of restating it.

The retry test pinned a sequence the plugin deliberately no longer follows. It
expected a write to fail and be reported; the plugin checks `_summary_exists`
*first*, so a retry onto an existing note is refused (400) before the pipeline runs.
That is the stronger behaviour - a user's note is never a target to overwrite - so
the test now asserts the refusal, no extra model call, and the note untouched.

The tasks-view test never froze the clock, unlike every other test in its file. It
passed until the wall clock passed the fixture's "future" due date, at which point
the fixture grew an overdue task and the bar it asserts absent appeared. The test
was right about the behaviour and wrong about the time.
