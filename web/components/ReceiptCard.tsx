"use client";

import { CopilotChatAssistantMessage } from "@copilotkit/react-core/v2";
import { BedDouble, CalendarPlus, ChevronDown, CircleCheck, CircleX, Luggage, MapPin, Plane, TriangleAlert } from "lucide-react";
import type { ComponentProps } from "react";
import { inr } from "@/components/ApprovalCard";
import { downloadCalendar } from "@/lib/ics";

type Money = { amount_minor: number; currency: string };
type Status = "CONFIRMED" | "CANCELLED" | "FAILED" | "NOT_BOOKED" | "CHANGED" | "PENDING";
type Flight = {
  airline: string;
  flight_numbers: string[];
  origin: string | null;
  destination: string | null;
  departs_at: string;
  arrives_at: string;
  duration_min: number;
  stops: number;
};
type Hotel = {
  name: string;
  check_in: string;
  nights: number;
  stars: number | null;
  rating: number | null;
  distance_km: number | null;
  price_per_night: Money;
  amenities: string[];
  address?: string | null; // short address, looked up when the hotel was booked
};
type Item = { ref: string | null; status: Status; amount: Money; offer: Flight | Hotel };
// A booking in a trips card ("which city is my hotel in?"): built from the ledger, never by the LLM.
export type TripItem = Item & {
  kind: "flight" | "hotel";
  title?: string; // from the ledger, e.g. "IndiGo 6E 656 BOM→DEL" (absent in cards sent before it was added)
  city: string | null;
  starts_on: string;
  upcoming: boolean;
  refund: Money | null;
  passengers: number | null;
  partial?: boolean; // paid together with an item that failed to book (My Trips)
};
type Trips = { kind: "trips"; items: TripItem[]; headline: string };
type Receipt = {
  kind: "booked" | "cancelled" | "partially_booked" | "refunded";
  items: Item[];
  total_paid?: Money;
  refund?: Money;
  fee?: Money;
  passengers?: number;
  payment_id?: string | null;
  note?: string | null;
  reason?: string; // partial outcomes: which item couldn't be booked and why
  timed_out?: boolean;
};

// The backend appends this to booking/cancellation replies; built from state and the ledger, never by the LLM.
const MARKER = /<!--tripmate-receipt ([\s\S]*?)-->/;

export function parseReceipt(content: string): { text: string; receipt: Receipt | Trips } | null {
  const m = content.match(MARKER);
  if (!m) return null;
  try {
    return { text: content.slice(0, m.index).trim(), receipt: JSON.parse(m[1]) as Receipt | Trips };
  } catch {
    return null;
  }
}

const HEADINGS: Record<Receipt["kind"], { title: string; tone: "ok" | "muted" | "warn" }> = {
  booked: { title: "Trip booked", tone: "ok" },
  cancelled: { title: "Booking cancelled", tone: "muted" },
  partially_booked: { title: "Part of your trip is booked", tone: "warn" },
  refunded: { title: "Trip cancelled and refunded", tone: "muted" },
};
const BADGE: Record<Status, string> = {
  CONFIRMED: "bg-green-100 text-green-900 dark:bg-green-950 dark:text-green-200",
  CANCELLED: "bg-zinc-200 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-200",
  FAILED: "bg-red-100 text-red-900 dark:bg-red-950 dark:text-red-200",
  NOT_BOOKED: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
  CHANGED: "bg-zinc-200 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-200",
  PENDING: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
};
const STATUS_LABEL: Record<Status, string> = {
  CONFIRMED: "Confirmed",
  CANCELLED: "Cancelled",
  FAILED: "Couldn't book",
  NOT_BOOKED: "Not booked",
  CHANGED: "Changed",
  PENDING: "Pending",
};

const isFlight = (o: Flight | Hotel): o is Flight => "flight_numbers" in o;
const hhmm = (iso: string) => iso.slice(11, 16);
const dur = (min: number) => `${Math.floor(min / 60)}h ${min % 60}m`;
const day = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T00:00:00`).toLocaleDateString("en-IN", {
    weekday: "short",
    day: "numeric",
    month: "short",
    year: "numeric",
  });
const addDays = (iso: string, n: number) => {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); // UTC both ways: no timezone shift
};

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4 text-sm">
      <span className="text-muted">{label}</span>
      <span className={strong ? "font-semibold tabular-nums" : "tabular-nums"}>{value}</span>
    </div>
  );
}

function ItemHeader({ item, icon, title }: { item: Item; icon: React.ReactNode; title: string }) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2">
      <span className="grid size-7 place-items-center rounded-lg bg-sunken text-muted">{icon}</span>
      <span className="min-w-0 flex-1 font-medium">{title}</span>
      <span className={`rounded-md px-2 py-0.5 text-xs font-medium ${BADGE[item.status]}`}>
        {STATUS_LABEL[item.status]}
      </span>
    </div>
  );
}

function FlightBlock({
  item,
  flight,
  passengers,
  header = true,
}: {
  item: Item;
  flight: Flight;
  passengers: number;
  header?: boolean;
}) {
  const stops = flight.stops === 0 ? "Non-stop" : `${flight.stops} stop${flight.stops > 1 ? "s" : ""}`;
  return (
    <>
      {header && (
        <ItemHeader
          item={item}
          icon={<Plane aria-hidden className="size-4 -rotate-45" strokeWidth={1.75} />}
          title={`${flight.airline} · ${flight.flight_numbers.join(", ")}`}
        />
      )}
      <div className="mb-3 grid grid-cols-[auto_1fr_auto] items-center gap-3">
        <div>
          <div className="text-lg font-semibold tabular-nums">{hhmm(flight.departs_at)}</div>
          <div className="text-sm text-muted">{flight.origin ?? ""}</div>
        </div>
        <div className="flex flex-col items-center text-xs text-muted">
          <span>{dur(flight.duration_min)}</span>
          <span className="my-1 h-px w-full bg-line" aria-hidden />
          <span>{stops}</span>
        </div>
        <div className="text-right">
          <div className="text-lg font-semibold tabular-nums">{hhmm(flight.arrives_at)}</div>
          <div className="text-sm text-muted">{flight.destination ?? ""}</div>
        </div>
      </div>
      <div className="space-y-1">
        <Row label="Date" value={day(flight.departs_at)} />
        <Row label="Passengers" value={String(passengers)} />
        {item.ref && <Row label="Booking reference" value={item.ref} />}
        <Row label="Fare" value={inr(item.amount)} />
      </div>
    </>
  );
}

function HotelBlock({ item, hotel, header = true }: { item: Item; hotel: Hotel; header?: boolean }) {
  const nights = `${hotel.nights} night${hotel.nights === 1 ? "" : "s"}`;
  const facts = [
    hotel.stars ? `${hotel.stars}★` : null,
    hotel.rating ? `Rated ${hotel.rating}` : null,
    hotel.distance_km != null ? `${hotel.distance_km} km away` : null,
  ].filter(Boolean);
  return (
    <>
      {header && (
        <ItemHeader item={item} icon={<BedDouble aria-hidden className="size-4" strokeWidth={1.75} />} title={hotel.name} />
      )}
      {hotel.address && (
        <p className="mb-1 flex items-start gap-1.5 text-sm">
          <MapPin aria-hidden className="mt-0.5 size-3.5 shrink-0 text-muted" strokeWidth={1.75} />
          {hotel.address}
        </p>
      )}
      {facts.length > 0 && <p className="mb-2 text-sm text-muted">{facts.join(" · ")}</p>}
      <div className="space-y-1">
        <Row label="Check-in" value={day(hotel.check_in)} />
        <Row label="Check-out" value={day(addDays(hotel.check_in, hotel.nights))} />
        <Row label="Stay" value={`${nights} · ${inr(hotel.price_per_night)}/night`} />
        {item.ref && <Row label="Booking reference" value={item.ref} />}
        <Row label="Total" value={inr(item.amount)} />
      </div>
      {hotel.amenities.length > 0 && (
        <p className="mt-2 text-xs text-muted">{hotel.amenities.slice(0, 5).join(" · ")}</p>
      )}
    </>
  );
}

const shortDay = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });

// One line per booking: what, when, how much, status. Opens to the full details (same blocks as a receipt).
export function TripRow({
  item,
  open,
  actions,
  showCity = false,
}: {
  item: TripItem;
  open: boolean;
  actions?: React.ReactNode;
  showCity?: boolean; // rows not already under a city heading (My Trips)
}) {
  const o = item.offer;
  const flight = isFlight(o) ? o : null;
  const hotel = isFlight(o) ? null : o;
  const number = flight ? `${flight.airline} ${flight.flight_numbers.join(", ")}` : "";
  const title = !flight
    ? hotel!.name
    : flight.origin && flight.destination
      ? `${number} · ${flight.origin} → ${flight.destination}`
      : (item.title ?? number); // older bookings: the route is only in the ledger title
  const active = item.status === "CONFIRMED" && item.upcoming;
  const when = flight
    ? `${shortDay(flight.departs_at)} · ${hhmm(flight.departs_at)} → ${hhmm(flight.arrives_at)}`
    : `${shortDay(hotel!.check_in)} → ${shortDay(addDays(hotel!.check_in, hotel!.nights))} · ` +
      `${hotel!.nights} night${hotel!.nights === 1 ? "" : "s"}`;
  const Icon = flight ? Plane : BedDouble;
  return (
    <details open={open} className={`group rounded-xl border border-line ${active ? "" : "opacity-75"}`}>
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-xl p-3 hover:bg-sunken [&::-webkit-details-marker]:hidden">
        <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-sunken text-muted">
          <Icon aria-hidden className={`size-4 ${flight ? "-rotate-45" : ""}`} strokeWidth={1.75} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 block text-sm font-medium">{title}</span>
          <span className="block text-xs text-muted tabular-nums">
            {showCity && item.city && `${item.city} · `}
            {when}
            {!item.upcoming && " · Past"}
          </span>
        </span>
        <span className="flex shrink-0 flex-col items-end gap-1">
          <span className="text-sm font-semibold tabular-nums">{inr(item.amount)}</span>
          <span className={`rounded-md px-1.5 py-0.5 text-[11px] font-medium ${BADGE[item.status]}`}>
            {STATUS_LABEL[item.status]}
          </span>
          {item.partial && <span className="text-[11px] text-muted">Partly booked</span>}
        </span>
        <ChevronDown
          aria-hidden
          className="size-4 shrink-0 text-muted transition-transform duration-200 group-open:rotate-180 motion-reduce:transition-none"
          strokeWidth={1.75}
        />
      </summary>
      <div className="border-t border-line p-3 sm:p-4">
        {flight ? (
          <FlightBlock item={item} flight={flight} passengers={item.passengers ?? 1} header={false} />
        ) : (
          <HotelBlock item={item} hotel={hotel!} header={false} />
        )}
        {item.refund && (
          <div className="mt-1">
            <Row label="Refunded" value={inr(item.refund)} />
          </div>
        )}
        {actions && <div className="mt-3 flex flex-wrap gap-2 border-t border-line pt-3">{actions}</div>}
      </div>
    </details>
  );
}

// Answer to "which city is my hotel in?" / "show my trips": bookings grouped by city, soonest first.
export function TripsCard({ trips }: { trips: Trips }) {
  const byCity = new Map<string, TripItem[]>();
  for (const it of trips.items) byCity.set(it.city ?? "Other", [...(byCity.get(it.city ?? "Other") ?? []), it]);
  const single = trips.items.length === 1;
  return (
    <section
      aria-label="Your trips"
      className="not-prose my-2 w-full max-w-xl rounded-2xl border border-line bg-raised p-4 text-ink sm:p-5"
    >
      <p className="mb-1 flex items-center gap-2 text-xs font-medium tracking-wide text-muted uppercase">
        <Luggage aria-hidden className="size-4" strokeWidth={1.75} />
        Your trips
      </p>
      <h2 className="text-base font-semibold text-balance">{trips.headline}</h2>
      <div className="mt-4 space-y-4">
        {[...byCity].map(([city, items]) => (
          <section key={city} aria-label={city}>
            <h3 className="mb-2 flex items-center gap-1.5 text-sm font-semibold">
              <MapPin aria-hidden className="size-3.5 text-muted" strokeWidth={2} />
              {city}
              <span className="font-normal text-muted">· {items.length}</span>
            </h3>
            <ul className="space-y-2">
              {items.map((it, n) => (
                <li key={it.ref ?? n}>
                  <TripRow item={it} open={single} />
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
      {!single && <p className="mt-3 text-xs text-muted">Select a booking to see its details.</p>}
    </section>
  );
}

export function ReceiptCard({ receipt }: { receipt: Receipt }) {
  const head = HEADINGS[receipt.kind] ?? HEADINGS.booked;
  const Icon = head.tone === "ok" ? CircleCheck : head.tone === "warn" ? TriangleAlert : CircleX;
  const iconTone =
    head.tone === "ok" ? "text-green-600 dark:text-green-400" : head.tone === "warn" ? "text-amber-600" : "text-muted";
  const explain = receipt.timed_out
    ? `${receipt.reason ?? ""} We didn't hear back, so the trip was cancelled.`.trim()
    : (receipt.reason ?? null);
  const feeShown = receipt.fee && receipt.fee.amount_minor > 0;
  const booked = receipt.items.filter((i) => i.status === "CONFIRMED" && i.ref);
  return (
    <section
      aria-label={head.title}
      className="not-prose my-2 w-full max-w-xl rounded-2xl border border-line bg-raised p-4 text-ink sm:p-5"
    >
      <h2 className="mb-1 flex items-center gap-2 text-base font-semibold">
        <Icon aria-hidden className={`size-5 ${iconTone}`} strokeWidth={2} />
        {head.title}
      </h2>
      {explain && <p className="mb-1 text-sm text-muted">{explain}</p>}
      <ul className="mt-3 space-y-3">
        {receipt.items.map((item, n) => (
          <li key={item.ref ?? n} className="rounded-xl border border-line p-3 sm:p-4">
            {isFlight(item.offer) ? (
              <FlightBlock item={item} flight={item.offer} passengers={receipt.passengers ?? 1} />
            ) : (
              <HotelBlock item={item} hotel={item.offer} />
            )}
          </li>
        ))}
      </ul>
      <div className="mt-3 space-y-1 border-t border-line pt-3">
        {receipt.total_paid && <Row label="Total paid" value={inr(receipt.total_paid)} strong />}
        {feeShown && <Row label="Cancellation fee" value={inr(receipt.fee!)} />}
        {receipt.refund && <Row label="Refunded" value={inr(receipt.refund)} strong />}
        {receipt.payment_id && <Row label="Payment ID" value={receipt.payment_id} />}
      </div>
      {receipt.refund && receipt.refund.amount_minor > 0 && (
        <p className="mt-2 text-xs text-muted">The refund goes back to the original payment method.</p>
      )}
      {receipt.note && <p className="mt-2 text-sm text-amber-700 dark:text-amber-400">{receipt.note}</p>}
      {booked.length > 0 && (
        <button
          type="button"
          onClick={() =>
            downloadCalendar(
              booked.map((i) => ({ ref: i.ref!, offer: i.offer })),
              `tripmate-${booked.map((i) => i.ref).join("-")}`,
            )
          }
          className="mt-3 flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-sm transition-colors hover:bg-sunken focus-visible:outline-2 focus-visible:outline-offset-2"
        >
          <CalendarPlus aria-hidden className="size-4" strokeWidth={1.75} />
          Add to calendar
        </button>
      )}
    </section>
  );
}

// Assistant-message renderer: draws a receipt as a card, anything else as normal markdown.
export function ReceiptAwareMarkdown(props: ComponentProps<typeof CopilotChatAssistantMessage.MarkdownRenderer>) {
  const parsed = parseReceipt(props.content ?? "");
  if (!parsed) return <CopilotChatAssistantMessage.MarkdownRenderer {...props} />;
  if (parsed.receipt.kind === "trips") return <TripsCard trips={parsed.receipt} />;
  return <ReceiptCard receipt={parsed.receipt} />;
}
