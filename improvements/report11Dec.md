# TripMate: improvements (report 4, 11 December)

Continues [report9Dec.md](report9Dec.md). A full audit of the app for security holes, slow paths and anything that
grows without limit, then a fix for each finding. Newest first.

- **Every user route has a rate limit.** Before, only sending a chat message was limited. My Trips, saved
  preferences, notifications, chat history and the demo checkout had no limit, so one signed-in user could flood
  them. They now share a budget of 120 requests a minute per user, which is well above what the app itself uses
  (the notification bell checks 6 times a minute).

- **A busy user's past hotel stays could vanish from "like my last trip".** The memory search used a fast
  approximate index, which picks the 40 closest memories across all users and only then keeps this user's. Once
  one user had many memories, the database chose that index, and a search for their 3 past stays found none.
  Reproduced on the test database: 0 of 3 with the index, 3 of 3 without. The index is gone. Each user has a few
  hundred memories at most, so an exact search over their own rows is correct and still fast.

- **No more paying twice for one slow search.** When many people run the same search, one of them fetches it and
  the others wait for the result. The lock for this expired after 20 seconds, but a slow search can take 32. The
  first request then removed the next one's lock, and a third paid search started. The lock now lasts 40 seconds
  and can only be removed by the request that took it. A related fix: failure and rate-limit counters could
  lose their expiry if a process crashed at the wrong moment, and then count forever.

- **Saved conversations stop piling up.** LangGraph saves the conversation after every step and never deletes
  anything, and each save copies the whole chat again. An hourly cleanup now keeps only the latest save of
  conversations idle for an hour. It deletes conversations idle for 30 days, unless a payment is still waiting on
  them. One run on the test database cut the saved rows from 47,242 to 6,981 and the storage from 602 MB to about
  152 MB.

- **Logins can no longer be faked between the web app and the AI backend.** The backend used to accept the user's
  name in a plain header next to one fixed password. Anyone holding that password could act as any user, including
  an admin. Now the web app signs a pass that names the user and expires after 60 seconds, and the backend trusts
  only the signature. Checked in the browser: sign-in, chat, My Trips and the admin panel work, and the old trick is
  refused.

- **Bookings are 7–12× faster under load.** Every time the main agent called another agent (dozens of times per
  booking), it built a new network client and connection from scratch. These are now kept and reused. One call
  went from 6.6 ms to 2.6 ms. Load test with agents as separate servers, 200 people booking at once, run twice each
  way: before, half of them waited more than 2–3.4 seconds for their booking; after, under 0.3 seconds, with 0
  failures. At 500 people both versions are limited by running all 7 agents in one process (gain ~8%).

- **The agents no longer slowly run out of memory.** Each agent kept a record of every request it ever answered,
  including the full flight and hotel results, and never deleted any. Measured: 300 calls left 300 records in
  memory. Under steady use an agent would grow until the system killed it. Each agent now keeps only the latest
  1,000 finished requests. The Google ADK hotel agent had the same problem with its sessions, now fixed the same way.

**Testing:** 452 automated tests passed (18 new test cases covering every fix). The login change was checked in the browser
(sign-in, a chat answer, My Trips, notifications, saved preferences, admin metrics). Load tests are described in
docs/LOAD_TEST.md.

**Known limits:**
- The web app and backend still share one secret key to sign logins; a production setup would give the web app a
  private key that the backend cannot use to sign.
- At 500 people booking at once, the single process running all 7 agents is the limit; Docker already runs each agent
  separately.
- A test that checks database query plans failed once before these changes, depending on leftover test data; it
  passed in every later run.
