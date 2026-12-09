// "Add to calendar": an iCalendar (.ics) file for bookings, built in the browser from the booking records.

type Flight = {
  airline: string;
  flight_numbers: string[];
  origin: string | null;
  destination: string | null;
  departs_at: string; // airport-local, no zone (India domestic)
  arrives_at: string;
};
type Hotel = { name: string; check_in: string; nights: number; address?: string | null };
export type CalendarBooking = { ref: string; offer: Flight | Hotel };

const isFlight = (o: Flight | Hotel): o is Flight => "flight_numbers" in o;
const pad = (n: number) => String(n).padStart(2, "0");
const utc = (d: Date) =>
  `${d.getUTCFullYear()}${pad(d.getUTCMonth() + 1)}${pad(d.getUTCDate())}T` +
  `${pad(d.getUTCHours())}${pad(d.getUTCMinutes())}${pad(d.getUTCSeconds())}Z`;
// shortcut: flight times are taken as India time (+05:30), like the booking records; use the airport's zone when
// TripMate books international flights.
const istToUtc = (local: string) => utc(new Date(`${local.slice(0, 16)}:00+05:30`));
const dateOnly = (iso: string, plusDays = 0) => {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + plusDays));
  return `${t.getUTCFullYear()}${pad(t.getUTCMonth() + 1)}${pad(t.getUTCDate())}`;
};
// RFC 5545 text escaping, and folding of lines longer than 75 characters.
const text = (s: string) => s.replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,").replace(/\r?\n/g, "\\n");
const fold = (line: string) => line.match(/.{1,74}/gu)!.join("\r\n ");

function event(b: CalendarBooking, stamp: string): string[] {
  const o = b.offer;
  const note = `TripMate demo booking ${b.ref}. Not a real ticket or reservation.`;
  if (isFlight(o)) {
    const route = o.origin && o.destination ? ` ${o.origin} → ${o.destination}` : "";
    return [
      "BEGIN:VEVENT",
      `UID:${b.ref}@tripmate.demo`,
      `DTSTAMP:${stamp}`,
      `DTSTART:${istToUtc(o.departs_at)}`,
      `DTEND:${istToUtc(o.arrives_at)}`,
      `SUMMARY:${text(`Flight ${o.airline} ${o.flight_numbers.join(", ")}${route}`)}`,
      ...(o.origin ? [`LOCATION:${text(`${o.origin} airport`)}`] : []),
      `DESCRIPTION:${text(note)}`,
      "END:VEVENT",
    ];
  }
  return [
    "BEGIN:VEVENT",
    `UID:${b.ref}@tripmate.demo`,
    `DTSTAMP:${stamp}`,
    `DTSTART;VALUE=DATE:${dateOnly(o.check_in)}`,
    `DTEND;VALUE=DATE:${dateOnly(o.check_in, o.nights)}`, // the check-out day (all-day end is exclusive)
    `SUMMARY:${text(`Hotel: ${o.name}`)}`,
    ...(o.address ? [`LOCATION:${text(o.address)}`] : []),
    `DESCRIPTION:${text(note)}`,
    "END:VEVENT",
  ];
}

export function calendarFile(bookings: CalendarBooking[], now = new Date()): string {
  const stamp = utc(now);
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//TripMate//Demo bookings//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    ...bookings.flatMap((b) => event(b, stamp)),
    "END:VCALENDAR",
  ];
  return lines.map(fold).join("\r\n") + "\r\n";
}

export function downloadCalendar(bookings: CalendarBooking[], name: string): void {
  const url = URL.createObjectURL(new Blob([calendarFile(bookings)], { type: "text/calendar;charset=utf-8" }));
  const a = Object.assign(document.createElement("a"), { href: url, download: `${name}.ics` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000); // revoking at once can cancel the download
}
