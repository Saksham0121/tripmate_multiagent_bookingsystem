"""Airport coordinates and distances."""

import math
import re

# shortcut: hard-coded major Indian airports; load the OurAirports CSV when we go beyond them
AIRPORTS: dict[str, tuple[float, float]] = {
    "BOM": (19.0896, 72.8656), "DEL": (28.5562, 77.1000), "BLR": (13.1986, 77.7066),
    "MAA": (12.9941, 80.1709), "HYD": (17.2403, 78.4294), "CCU": (22.6547, 88.4467),
    "GOI": (15.3808, 73.8314), "GOX": (15.7300, 73.8620), "PNQ": (18.5821, 73.9197),
    "AMD": (23.0772, 72.6347), "COK": (10.1520, 76.4019), "JAI": (26.8242, 75.8122),
    "LKO": (26.7606, 80.8893), "TRV": (8.4821, 76.9201),
}
CITY_TO_IATA = {
    "mumbai": "BOM", "bombay": "BOM", "delhi": "DEL", "new delhi": "DEL", "bengaluru": "BLR", "bangalore": "BLR",
    "chennai": "MAA", "hyderabad": "HYD", "kolkata": "CCU", "goa": "GOI", "pune": "PNQ", "ahmedabad": "AMD",
    "kochi": "COK", "cochin": "COK", "jaipur": "JAI", "lucknow": "LKO", "thiruvananthapuram": "TRV",
}

IATA_CITY = {v: k for k, v in reversed(CITY_TO_IATA.items())}  # first spelling wins ("delhi", not "new delhi")


def city_near(point: tuple[float, float], max_km: float) -> str | None:
    """Display name of the known city whose airport is nearest to `point`, if within max_km: (28.6, 77.2) -> "Delhi"."""
    code, km = min(((c, haversine_km(point, ll)) for c, ll in AIRPORTS.items()), key=lambda x: x[1])
    return IATA_CITY[code].title() if km <= max_km else None


def resolve_near(text: str | None) -> tuple[float, float] | None:
    """Coordinates for "DEL airport" / "near Delhi airport"; None for anything that isn't an airport."""
    if not text:
        return None
    for token in re.findall(r"\b[A-Z]{3}\b", text):
        if token in AIRPORTS:
            return AIRPORTS[token]
    low = text.lower()
    if "airport" not in low:
        return None
    for city in sorted(CITY_TO_IATA, key=len, reverse=True):
        if city in low:
            return AIRPORTS[CITY_TO_IATA[city]]
    return None


def city_of(text: str | None) -> str:
    """Normalised city for memory metadata: "DEL airport" -> "delhi", "Calangute, Goa" -> "goa"."""
    text = text or ""
    iata_city = IATA_CITY
    for token in re.findall(r"\b[A-Z]{3}\b", text):
        if token in iata_city:
            return iata_city[token]
    low = text.lower()
    for city in sorted(CITY_TO_IATA, key=len, reverse=True):
        if re.search(rf"\b{re.escape(city)}\b", low):
            return iata_city[CITY_TO_IATA[city]]  # "new delhi" -> "delhi", "bangalore" -> "bengaluru"
    return low.strip()


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))
