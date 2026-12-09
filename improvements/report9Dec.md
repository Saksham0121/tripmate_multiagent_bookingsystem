# TripMate: improvements (report 3, 9 December)

Continues [report8dec.md](report8dec.md). The changes worth recording, newest first.

- **Ready to scale out.** All database traffic now goes through PgBouncer, a connection pooler, and the API runs 4 worker processes instead of 1. Postgres sees at most about 45 real connections however many processes are added, so more workers or servers fit under its 100-connection limit. Four missing indexes were added for payment and refund lookups, which used to read whole tables. A startup crash was also fixed: several workers starting on a new database collided on the conversation-store setup (3 of 4 crashed in a test). Load test with recorded data (no SerpApi or AI calls): 500 bookings with no failures. Throughput on one laptop stays at about 18–20 bookings a second because the machine's CPU is the limit; the gain comes from adding machines.

- **Every flight shows whether it's a good price.** Results show the route's usual price range (e.g. "₹6,000–₹7,000") and label each option as a low, typical or high price. Each option also shows "often delayed 30+ min", legroom and CO₂. This data came with every search already, so it costs nothing extra. It appears in the chat, the booking card and Claude's flight search tool.

- **Cheapest day to fly in one search.** "Which day is cheapest to fly Mumbai to Delhi between 14 and 20 Dec?" lists the lowest fare for each day and marks the cheapest. One search now covers up to a week either side; before, every date cost a full search and only 2 days either side were compared. The company travel policy still applies (approved airlines only, no dates too soon to book). If the price calendar fails, the old date-by-date comparison runs. "Show flights on 16 Dec" works as a follow-up.

- **Add trips to a calendar.** Upcoming bookings in My Trips, the "Add all to calendar" button and new booking receipts in the chat download a standard .ics file for Google, Apple or Outlook calendars. Flights get their exact times and hotels show as all-day stays. Each event says it's a demo booking.

- **Filter and sort bookings in My Trips.** A filter bar at the top of My Trips filters both Upcoming and Past and cancelled. You can filter by type (flights or hotels), status (confirmed, cancelled, changed, partly booked) and city, and sort by travel date or price. A count line ("Showing 12 of 16 bookings") and a Clear filters button come with it.

- **"Partly booked" trips are recognised.** A trip is partly booked when one item of a flight + hotel trip failed to book, the rest was kept, and the failed item was refunded. It is worked out from the booking records, not guessed by the AI. Trips where a replacement was booked, or that were cancelled in full, don't count.

**Testing:** 427 automated tests, 134 database tests and 12 live AI tests passed. In the browser, every combination of the four filters (375) was checked against the booking data, and the new features were tried with live searches (3 SerpApi searches in total).

**Known limits:**
- Filters reset when you leave My Trips.
- My Trips shows only the newest 100 bookings.
- The receipt's calendar button wasn't checked on a brand-new booking.
