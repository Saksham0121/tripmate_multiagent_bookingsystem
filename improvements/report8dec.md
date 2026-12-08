# TripMate: improvements and fixes (report 2)

Continues [report7Dec.md](report7Dec.md). Newest first. One bullet per change: what was wrong or missing, what changed, and how it was checked.

- **Spending and billing history in Claude.** Claude could list bookings but couldn't answer "how much have I spent on hotels?" or "was my refund sent?". Two read-only tools now answer them from the database: `trip_spend` (paid, refunded and net by kind, city and month, checked against the payments ledger) and `billing_history` (each payment with the bookings it paid for and its refunds). Both are fixed queries limited to the signed-in user and need no new permissions. Checked by a database test and by 25 question-style checks against the real server, each compared with the database: the owner account's totals matched its 24 payments exactly.

- **List bookings by kind and status.** "List all my hotel bookings" used to list every booking, flights included, and never showed cancelled ones, because the AI step dropped "hotel" and nothing read "confirmed". Two new fields now carry the kind (hotel, flight or any) and the status filter (all, upcoming confirmed, past or cancelled), and code applies them. "All" shows every booking made, cancelled and changed included; "confirmed" shows only confirmed trips not yet travelled. Claude's `list_trips` has the same filter. Fixing it also exposed and fixed a crash in the trips card when a list mixed cancelled and past bookings. Checked with database tests, 9 live AI-routing tests and in the browser.

- **Cancelling a flight now offers to cancel its hotel.** A flight and hotel of the same trip were unrelated, so cancelling the flight left the hotel booked with no warning. They are now linked: by the payment that paid for both, or by the same date and city. After the flight is cancelled, TripMate names the hotel and shows a "Cancel the hotel too?" card with its refund, and the user picks Cancel or Keep. Covered by 4 database tests.

- **Full feature audit against the architecture.** Every request type, follow-up and demo switch was run through the real agents and AI models with recorded search data, so no paid searches were used. These were found and fixed:
  - **Demo switches never fired from the chat.** Searches and price re-checks didn't say which user was acting, so the scenario switches (price jump, Akasa conflict, prompt injection, provider timeout, hotel question) did nothing outside the tests. They now pass the user, and all five were checked working end to end.
  - **"Is it cheaper on the 16th instead of the 15th?"** answered "couldn't find flights". It now compares the dates and says which is cheapest, or that the fare is the same on every date.
  - **"Can I book business class for a 2-hour flight?"** answered "the policy doesn't cover that". Policy search now matches exact words as well as meaning, and 12 sample questions all get the right answer and section.
  - **"Only ones with free breakfast"** was ignored. It now filters to hotels with free breakfast (a paid breakfast no longer counts), hotel results say "free breakfast", and a remembered breakfast preference moves those hotels up. Claude's hotel search has the same option.
  - **The chat after a restart.** The welcome screen with example prompts had disappeared, and after a web restart the old conversation came back in the wrong order. The welcome screen is back, and the chat is restored in order from the saved conversation, for its owner only.
  - **My Trips redesigned:** Upcoming and Past-and-cancelled sections, the city on each booking, full details on click, and Change date / Cancel only where they make sense.
  - **Notifications** show when each happened, and the panel no longer runs off the screen on phones.
  - **Fewer paid searches:** a search result is reused for 30 minutes instead of 5, so narrowing a search or asking again costs nothing.
  - **Checked** with 414 automated tests, 32 live AI tests and the browser on desktop and mobile.
- **Booking answers are now a detailed card, not a text list.** Asking about your trips shows a card with a one-line summary on top, such as "4 hotels in 3 cities · 4 upcoming" or "Your hotel X is in Mumbai". Bookings are grouped by city.
  - **Each booking** shows what it is, its dates (and times for flights or nights for hotels), its price and its status. Selecting it opens the full details: check-in and check-out, nightly price, reference, amenities, flight times and passengers, and any refund.
  - **Upcoming trips come first.** Cancelled, changed and past ones sit at the bottom of each city, dimmed.
  - **Built from the booking records, never from the AI.** Claude gets the same answer as plain text.
  - **Checked** with automated tests (406 pass) and live as Alice.
- **The same booking lookup in Claude.** Claude's `list_trips` tool can now filter by kind (flight or hotel), city ("Bombay" counts as Mumbai) and confirmed-only. Every trip it returns names its city, so Claude can answer "in which city is my hotel booked?" directly. Checked with a new automated test (404 pass) and over a real connection with Alice's trips.
- **Ask about your bookings in plain words.** "In which city is my hotel booked in?" used to dump every booking. Now TripMate answers the question:
  - **one hotel:** "Your hotel X is in Delhi";
  - **several hotels:** grouped by city;
  - **narrower questions:** "my Delhi hotels" or "my flights to Delhi" show just those.

  It also uses the conversation. "My hotel" right after booking one means that one, and follow-ups like "only the Delhi ones" build on the last answer. Only your own confirmed bookings are shown, and the filtering is done by code, not the model. Checked with 4 new automated tests (403 pass) and live as Alice.
