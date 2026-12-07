# TripMate: improvements and fixes

A running summary of the work done on TripMate, newest first. One bullet per change: what was wrong or missing, what changed, and how it was checked.

## 2026-12-07

- **A cancelled hotel no longer stays in Preferences as a "Past stay".** TripMate saves each booked hotel so you can later say "same kind of hotel as my Delhi trip". Cancelling the booking used to leave that entry behind, so TripMate could compare new hotels with a stay that never happened. Cancelling now removes it, both when you cancel yourself and when TripMate cancels everything after a failed booking. Checked with a new automated test (393 pass).

- **A request from Claude now survives signing in, and signing in no longer gets stuck.** Opening a "continue in TripMate" link while signed out used to land on the chat after sign-in with the request gone. The request is now kept through sign-in. Only its text travels with you, and sign-in always returns to the chat page, so it can't be used to redirect anywhere else. Sign-in itself could also hang on the login page after a correct password, so it now loads the chat page fully. Checked in the browser as Alice: signed out, opened the link, signed in, and the request was waiting.

- **TripMate can now be used from Claude Desktop or Claude Code (MCP server, v2).** A new local server gives Claude 12 TripMate tools:
  - **Search and look up:** flights, hotels, travel-policy questions, your trips and notifications.
  - **Preferences:** see, save and forget what TripMate remembers.
  - **Planning:** plan a trip, answer TripMate's follow-up questions, and start a cancellation.

  Claude can't approve, pay, book or cancel. A plan stops at the approval step and gives a link that opens the web app with the request ready to send. The agents themselves refuse booking and payment requests from the MCP server, there are per-minute and daily search limits, and every call is logged. Checked with 26 new automated tests (392 pass), including a real stdio connection, and a run against the dev database.

- **Hotel address lookup turned off for now** to save SerpApi searches (250 a month on the free plan). It is a setting, `HOTEL_ADDRESS_LOOKUP`, which is off by default. Setting it to `true` brings the addresses back. With it off, cards show no address and a hotel booking costs no extra search. Checked with a new test (366 pass) and a live hotel booking that used 0 searches.
- **Hotel cards now show a short address**, e.g. "Satya Nagar, Bamanwada, Andheri East, Mumbai". Google's hotel search results don't include addresses, so TripMate looks up the address once for the hotel being booked (one extra SerpApi search per hotel booking) and saves it with the booking. Cancellation cards show it too. If the lookup fails, the booking goes ahead without it. Checked with new automated tests (365 pass) and a live hotel booking.
- **Booking and cancellation results now show as detailed cards.** They used to be one line of text. Each card shows:
  - **Flights:** airline and flight number, departure and arrival times and airports, duration, stops, date, passengers, booking reference and fare.
  - **Hotels:** name, stars, rating, distance, check-in and check-out dates, nights, nightly price, amenities, booking reference and total.
  - **Money and status:** total paid and payment ID, cancellation fee and refund, and a status badge per item (Confirmed, Cancelled, Couldn't book).
  - **Partial failures:** "hotel failed after the flight" outcomes get the same card, saying what couldn't be booked.

  Card data comes from the booking records, never from the AI. Checked with updated automated tests (361 pass), a visual check in light and dark mode, and a live book-then-cancel run.
- **Booking a hotel right after a flight offered the flight again.** After "book a flight from Delhi to Mumbai" was booked, "also book a hotel for 2 nights" showed the same flight again next to the hotels, so it could have been booked twice. TripMate now tells the model which items are already booked, and code removes any already-booked item from the next request. The follow-up shows only the hotel (near the arrival airport, from the arrival date). Checked with a new automated test (360 pass) and two live replays of the original conversation.
- **"Flight booked, hotel failed" now works the way the architecture describes (§10.2).** Before, TripMate could only ask "keep the flight or cancel everything?". Now:
  - **Short network errors are retried.** A booking that fails on a timeout or dropped connection is retried up to 3 times with the same idempotency key, so a retry can never book twice. A real rejection from the hotel is not retried.
  - **A replacement hotel is offered.** If the next-ranked hotel costs no more than what was already paid for the failed one, the card offers it ("Book Hotel Y at ₹963 instead"). Choosing it refunds the price difference and books the replacement. No new payment is ever taken, and only one replacement is offered per hotel.
  - **No answer means cancel.** If the traveller doesn't answer within 15 minutes, the flight is cancelled and everything refunded. Closing the card still keeps the flight.
  - **Checks:** 7 new automated tests (359 pass), and all four paths (replacement, keep the flight, cancel everything, no answer) were run against the real agents, sandbox gateway and `hotel_fail` switch. In each, the ledger shows exactly one charge, the right refund and no duplicate bookings.
- **Health check of every API and service.** Started the full Docker stack (11 containers) and checked every external key (Groq ×2, Gemini chat + embeddings, SerpApi, Resend, Langfuse, exchange rates), every backend route (including rejection of bad or missing credentials), all 7 agents and the web sign-in. Everything passed except flight search (next bullet).
- **Flight search returned "no results" for routes that have flights.** SerpApi kept serving a stale, empty Google Flights answer from its own cache. TripMate now retries such an empty answer once with SerpApi's cache turned off. New automated test; a live Mumbai → Delhi search now shows flights. Limit: SerpApi sometimes returns empty twice in a row, so a rare failure can still happen.
- **The chat misread answers to its own questions.** Asked "where are you flying from?", the reply "gujrat, 3 night" was taken as the hotel location and "ahemdabad" became a second hotel. TripMate's questions are now passed along with the user's replies, so each answer fills the field that was asked. It also understands misspelt cities ("ahemdabad", "banglore", "dilli"), asks for a city when given a state, puts a package's hotel in the destination city, and knows all 14 supported cities. Checked with an updated automated test and a live replay of the original conversation.
