# TripMate: improvements and fixes (report 3, 9 December)

Continues [report8dec.md](report8dec.md). Newest first.

## New: add to calendar, cheapest day to fly, and price insights on flights

### Add to calendar
- Every upcoming booking in My Trips has an **"Add to calendar"** button, and the Upcoming section has **"Add all N to calendar"**. A new booking's receipt in chat has an "Add to calendar" button too.
- It downloads a standard calendar file (.ics) that Google Calendar, Apple Calendar and Outlook can import.
- Flights appear at their departure and landing times; hotels appear as all-day events from check-in to check-out.
- Each event notes that it is a demo booking, not a real ticket.

### Cheapest day to fly
- Ask "Which day is cheapest to fly from Mumbai to Delhi between 14 and 20 December?" and TripMate lists the lowest fare for each day, marks the cheapest days, and suggests "show flights on 14 Dec".
- **One search covers up to a week either side** (Google Flights' price calendar). Before, each date cost a full search and only 2 days either side were compared.
- The company policy still applies: only approved airlines count, and dates too soon to book are left out.
- If the price calendar fails, TripMate falls back to the old date-by-date comparison.
- Follow-ups work: "show flights on 16 Dec" searches that route on that day.

### Is this a good price? Price insights on every flight
- Flight results now show **"Usual price for this route and date: ₹6,000–₹7,000"**.
- Each option is labelled **low, typical or high price** against that range.
- Each option also shows:
  - **"Often delayed 30+ min"** when Google flags it;
  - the **legroom**;
  - **CO₂** (e.g. "92 kg CO₂, 19% below typical").
- This data came with every search already, so it costs nothing extra. It shows in the chat text, the booking card and Claude's `search_flights` tool.

### Checks
- 427 automated tests and 134 database tests passed, along with 12 live AI routing tests. Lint and type checks clean.
- In the browser on the rebuilt app:
  - the cheapest-day question gave live prices for 7 days from one search;
  - the follow-up showed 5 flights with labels, delays, legroom and CO₂;
  - the booking card showed the same (left unapproved);
  - "Add all 12 to calendar" produced 12 correct events.
- SerpApi use: 3 searches in total.
- Not checked: the receipt's calendar button on a brand-new booking (it uses the same code), and opening the file in a calendar app.

## Update: filters moved to the top of My Trips

- **Fixed: the Type dropdown's blue focus ring was cut off on its left edge.** My Trips scrolls inside its own box, which hid anything drawn past its edge. The box now has 6px of padding, offset by a negative margin so nothing moves, and the full ring shows. Checked in the browser.
- **Why:** the filters sat inside "Past and cancelled", under the whole Upcoming list, so they were hard to find. "Confirmed (travelled)" also found nothing for an account whose confirmed trips are all still upcoming.
- **Now the filter bar is the first thing in My Trips** and filters both sections, Upcoming and Past and cancelled.
- **Status "Confirmed"** replaces "Confirmed (travelled)" and covers upcoming and travelled trips. Cancelled, changed and partly booked work as before.
- **City** lists every city in your bookings, upcoming ones included.
- **Sort by** has a new default, "Travel date": upcoming soonest first and past most recent first, as before. "Newest first", "oldest first" and the two price orders apply to both sections.
- **One count line** under the bar: "16 bookings", or "Showing 12 of 16 bookings" when filtered. Each section says when nothing in it matches.
- **Checked** in the browser after rebuilding the web container: every combination of type × status × city × sort (375) matched the booking data in both sections, with the count and Clear filters correct each time. The bar is above Upcoming, and Clear filters resets all four dropdowns. TypeScript and ESLint are clean.

## Filters and sorting in My Trips: Past and cancelled

- **New filter bar above "Past and cancelled"** in the My Trips tab, with four dropdowns that can be combined:
  - **Type:** flights and hotels, flights only, or hotels only.
  - **Status:** any status, confirmed (travelled), cancelled, changed (a flight moved to another date), or partly booked.
  - **City:** all cities, or one of the cities in your past and cancelled bookings. The list is built from your own bookings, so it only offers cities you have.
  - **Sort by:** travel date newest first (the default, as before), travel date oldest first, price high to low, or price low to high.
- **A count line** shows "4 bookings", or "Showing 2 of 4 bookings" when a filter is on. Screen readers announce it when it changes.
- **"Clear filters"** appears when any filter or sort is changed, and puts everything back to the default.
- **Empty result:** "No bookings match these filters." instead of a blank list.
- **"Partly booked" label:** past bookings from a partly booked trip show a small "Partly booked" note under their status, so the filter's results are visible in the list.
- **The Upcoming section is unchanged:** it still lists confirmed trips that haven't happened yet, soonest first.

## What "partly booked" means and how it is found

- A trip is partly booked when one item of a flight + hotel booking failed (for example the hotel provider rejected it), the user chose to keep what was booked, and the failed item was refunded.
- It is worked out from the booking records, not guessed by the AI. A booking is marked partly booked when:
  - another item paid in the same payment failed to book;
  - no replacement was booked for that failed item ("book the next option instead" makes the trip complete, so that is not partly booked);
  - and this booking wasn't refunded by a "cancel everything" choice (then nothing stayed booked).
- On the real data this marks exactly one booking (DEMO-9NC5XS, the one trip where the flight was kept and the hotel refunded). It does not mark the trip where a replacement hotel was booked, or the two trips cancelled in full.

## Technical changes

- `tripmate/agents/booking_agent/sandbox.py`: `list_bookings` returns a new `partial` flag per booking, computed in the same query. A code comment explains the rule and the booking key formats it relies on.
- `tripmate/shared/schemas.py`: `BookingView` has `partial: bool = False`, so every other reader of bookings is unaffected.
- `web/components/MyTrips.tsx`: the filter bar, filter and sort logic (all in the browser; no extra server calls), the count line, Clear filters and the empty message.
- `web/components/ReceiptCard.tsx`: trip rows accept an optional `partial` flag and show the "Partly booked" note.

## Checks

- New database test `test_list_bookings_marks_partly_booked_trips` builds three trips where the hotel fails after the flight: one kept (partly booked), one with a replacement hotel (not partly booked), one cancelled in full (not partly booked).
- Offline suite 421 passed, database tests 134 passed; ruff, TypeScript and ESLint clean.
- In the browser as the test user Alice:
  - Hotels + price high to low gave 2 of 4 bookings, highest price first.
  - Partly booked gave "No bookings match these filters." (Alice has none).
  - A city filter, Clear filters and the count line all worked.
  - `/api/trips` returns the `partial` field on all 16 bookings.
- The SQL rule was run against the real database and marked only the kept-flight trip.

## Known limits

- The filters reset when you leave the My Trips tab; they aren't saved.
- My Trips shows the newest 100 bookings (unchanged limit of the booking list).

## Retest (after rebuilding the Docker images)

- The booking agent, API and web images were rebuilt; all containers healthy.
- Automated tests: 421 offline and 134 database tests passed; lint and type checks clean.
- A browser script tried every combination of type, status, city and sort (180 in total) and compared the list, its order, the count line, the empty message and the Clear filters button with the booking data: **180 of 180 correct**.
- The city dropdown offered exactly the cities in the past bookings (Bengaluru, Delhi), and Clear filters reset all four dropdowns.
- On a phone-sized screen the dropdowns wrap onto two rows and stay usable.
- Not seen on screen: the "Partly booked" label, because the test user has no partly booked trip. The database test and the check on the real data cover it.
