# TripMate: improvements and fixes

A running summary of the work done on TripMate, newest first. One bullet per change: what was wrong or missing, what changed, and how it was checked.

## Highlights

One idea runs through all of these: **the LLM proposes, code decides.** Wherever a model's mistake could cost money, book something twice or leak data, a code check stands behind it, and a test proves it. That's 406 automated tests, and every item below was also run live.

**Opening the system to AI agents, safely**
- **An MCP server, so Claude can use TripMate.** Claude Desktop and Claude Code get 12 tools (search, policy, trips, preferences, planning), built with least privilege:
  - Claude's server signs its requests with its own token issuer and secret. The agents check its scopes themselves, so a compromised server still can't book, pay or cancel.
  - Every booking still stops at a human approval in the web app.
  - Calls have per-minute and daily limits, every call is logged with its arguments hashed, and every call is traced.
  - 26 tests cover it, including a real stdio connection.
- **A safe hand-off from Claude to the web app.** The link Claude gives keeps the request and the chosen options through sign-in, with no open-redirect risk. The options travel as validated ids, and those ids are deterministic, so Claude's choice matches the web app's own run.

**Reliability and money**
- **Partial-failure handling across agents (the saga pattern).** For example, the flight books but the hotel fails:
  - Only network errors are retried, with the same idempotency key, so a retry can never charge or book twice.
  - TripMate offers a replacement hotel, but only one that costs no more than what was already paid, and it never takes a new payment.
  - If the user doesn't answer within 15 minutes, TripMate cancels everything automatically.
  - All four outcomes were checked against the ledger: one charge each, and the right refund.
- **No duplicate bookings in follow-ups.** "Also book a hotel" used to offer the already-booked flight again. Booked items are now removed in code rather than trusted to the model.
- **Receipts built from the ledger, not the LLM.** Booking and cancellation cards show the record of what happened, and the card data is escaped so provider text can't inject markup.

**Conversation correctness**
- **A search can't quietly become a booking.** A code check stops a refinement like "only after 6pm" from moving to booking unless the user asks to book. A test fails without it.
- **Clarifying answers fill the field that was asked.** The model now sees its own questions alongside the replies, which fixed answers being misread (for example, a home city taken as the hotel location).
- **Booking questions answered from the query and the conversation.** "Which city is my hotel in?" is answered directly, with hotels grouped by city and follow-ups ("only the Delhi ones") narrowing the last answer, in the web chat and in Claude. The model reads the question; code filters the user's own confirmed bookings.
- **Chats survive reloads, and stay private.** The conversation and any pending approval come back after a reload, scoped to the signed-in user. A test showed one user can't replay another user's chat.

**Data integrity and operations**
- **Memory stays consistent with bookings.** Cancelling a booking now removes its "past stay" memory, so personalisation never learns from a trip that didn't happen. A memory failure can't undo a cancellation that already went through.
- **Recovering from a stale upstream cache.** When the search API serves an empty, cached result, TripMate retries once with the cache turned off.
- **Cost control.** An optional per-booking address lookup is now behind a setting, saving API quota on the free tier.

## Full log

### 2026-12-07

- **Booking answers are now a detailed card, not a text list.** Asking about your trips shows a card with a one-line summary on top, such as "4 hotels in 3 cities · 4 upcoming" or "Your hotel X is in Mumbai". Bookings are grouped by city.
  - **Each booking** shows what it is, its dates (and times for flights or nights for hotels), its price and its status. Selecting it opens the full details: check-in and check-out, nightly price, reference, amenities, flight times and passengers, and any refund.
  - **Upcoming trips come first.** Cancelled, changed and past ones sit at the bottom of each city, dimmed.
  - **Built from the booking records, never from the AI.** Claude gets the same answer as plain text.
  - **Checked** with automated tests (406 pass) and live as Alice.
- **Ask about your bookings in plain words.** "In which city is my hotel booked in?" used to dump every booking. Now TripMate answers the question:
  - **one hotel:** "Your hotel X is in Delhi";
  - **several hotels:** grouped by city;
  - **narrower questions:** "my Delhi hotels" or "my flights to Delhi" show just those.

  It also uses the conversation. "My hotel" right after booking one means that one, and follow-ups like "only the Delhi ones" build on the last answer. Only your own confirmed bookings are shown, and the filtering is done by code, not the model. Checked with 4 new automated tests (403 pass) and live as Alice.
- **The same booking lookup in Claude.** Claude's `list_trips` tool can now filter by kind (flight or hotel), city ("Bombay" counts as Mumbai) and confirmed-only. Every trip it returns names its city, so Claude can answer "in which city is my hotel booked?" directly. Checked with a new automated test (404 pass) and over a real connection with Alice's trips.
- **The web chat now survives a page reload.** Reloading used to start an empty chat, losing the conversation and any approval card waiting for you. The chat now comes back as it was, including an open approval card that still works. A new **New chat** button starts over. Each user only ever gets their own chat back. Limit: restarting the web server still clears chats. Checked in the browser: reload keeps the chat, the card still approves or cancels, and another test user asking for Alice's chat gets nothing.
- **Narrowing a search no longer turns it into a booking.** After "search flights Delhi to Mumbai", replying "only after 6pm" used to jump to an approval card as if you'd asked to book. It now shows the narrowed search results. Saying book, reserve, buy, confirm, pay, go ahead or proceed, or picking an option, still moves to booking. Checked with a new automated test (fails without the fix) and live in the browser.
- **An option you choose in Claude is now pre-selected in the web app.** Claude can record which flight or hotel you picked (new `choose_options` tool), and the "continue in TripMate" link carries that choice. The approval card then has it selected, or says it's no longer offered at that price and selects the cheapest. You still approve in the web app. Checked with a new automated test (397 pass) and live: picking the 4th flight in Claude pre-selected it on the card.

- **Claude couldn't cancel a flight booked through it.** Claude's TripMate tools were set up to act as the Alice test account, while the web app was signed in to the owner's own account. A trip planned in Claude and then approved in the web app was booked in the owner's account, so "cancel my 18 December flight" in Claude looked at Alice's trips and found nothing. The MCP server now acts as the owner's own account (`MCP_USER_ID` in `.env`), so Claude and the web app see the same trips. Checked: the server finds the 18 December booking, and cancelling it from Claude works.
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
