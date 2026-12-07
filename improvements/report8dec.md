# TripMate: improvements and fixes (report 2)

Continues [report7Dec.md](report7Dec.md). Newest first. One bullet per change: what was wrong or missing, what changed, and how it was checked.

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
