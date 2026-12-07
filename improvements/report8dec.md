# TripMate: improvements and fixes (report 2)

Continues [report7Dec.md](report7Dec.md). Newest first. One bullet per change: what was wrong or missing, what changed, and how it was checked.

- **Ask about your bookings in plain words.** "In which city is my hotel booked in?" used to dump every booking. Now TripMate answers the question:
  - **one hotel:** "Your hotel X is in Delhi";
  - **several hotels:** grouped by city;
  - **narrower questions:** "my Delhi hotels" or "my flights to Delhi" show just those.

  It also uses the conversation. "My hotel" right after booking one means that one, and follow-ups like "only the Delhi ones" build on the last answer. Only your own confirmed bookings are shown, and the filtering is done by code, not the model. Checked with 4 new automated tests (403 pass) and live as Alice.
