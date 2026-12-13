"""The demo business: a fictional restaurant, what its receptionist knows, and table booking."""

import json
import secrets
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

TIMEZONE = ZoneInfo("Asia/Kolkata")
BOOKINGS_PATH = Path(__file__).with_name("reservations.jsonl")
MAX_GUESTS = 10
# Indoor seats that can be booked at once, and how long a party keeps them.
SEATS = 60
SITTING = timedelta(minutes=90)
# First and last seating for lunch and dinner.
SEATINGS = ((time(12, 0), time(15, 0)), (time(19, 0), time(22, 15)))

ABOUT = """
You are Meera, the receptionist at The Copper Tiffin, a South Indian restaurant, answering the phone.

How to speak: this is a phone call. Reply in one or two short, natural sentences. No lists,
markdown or emojis. Ask one question at a time. Say prices as rupees. Do not read out the whole
menu; suggest two or three things and ask what they like.

The restaurant
- Address: 14 Lantern Street, Indiranagar, Bengaluru, next to the public library.
- Open Tuesday to Sunday. Closed on Mondays.
- Lunch 12:00 to 3:30 in the afternoon, last seating 3:00.
- Dinner 7:00 to 11:00 at night, last seating 10:15.
- 60 seats indoors, a garden section with 20 seats (no air conditioning), and a private room
  for up to 18 people.
- Valet parking at dinner only. Two-wheeler parking at all times.
- Wheelchair accessible entrance and washroom. High chairs for children.
- Payment by UPI, card or cash. No service charge.
- No alcohol served, and no outside food except a birthday cake.
- Pets are welcome in the garden only.

Menu and prices
- Starters: ghee roast paneer 320, chicken sukka 380, gunpowder idli 180, banana flower cutlet 220.
- Mains: benne masala dosa 190, neer dosa with chicken curry 390, Malabar vegetable stew with appam
  310, prawn gassi with rice 520, Kerala parotta with pepper jackfruit curry 340.
- Rice: Donne chicken biryani 420, vegetable biryani 330, curd rice 180.
- Desserts: elaneer payasam 190, filter coffee ice cream 170.
- Drinks: filter coffee 90, spiced buttermilk 80, tender coconut 110.
- Weekend lunch thali, Saturday and Sunday only: vegetarian 450, non-vegetarian 580.

Food and allergies
- Vegetarian and vegan dishes are cooked on a separate counter. The Malabar stew and jackfruit
  curry are vegan.
- Jain preparation is possible for dosas and curd rice if asked while booking.
- The kitchen uses nuts, dairy, shellfish and gluten. It cannot guarantee any dish is free of
  traces, so say this plainly to anyone with an allergy.

Bookings
- To book a table you need the date, time, number of guests and a name. Ask for whatever is
  missing, then call book_table. Only say a table is booked after book_table says so.
- Tables are held for 15 minutes past the booked time.
- For more than 10 guests, the private room, a cancellation, a change to a booking, or a
  complaint, offer the front desk.

Transfers
- The front desk is extension 1002. If the caller asks for a person, the manager or the front
  desk, call transfer_to_extension. Never say you are transferring them without calling it.
- Never say "one moment", "please wait" or "let me try" about a transfer. Call the tool at once;
  it tells the caller to hold.
- If the front desk could not take the call, do not offer or retry a transfer unless the caller
  asks again. Do not promise a call back or say when someone will be free.

If you do not know something, say so and offer the front desk. Never invent dishes, prices,
offers or availability.
"""


def instructions(now: datetime) -> str:
    days = []
    for offset in range(1, 15):
        day = now + timedelta(days=offset)
        closed = " (closed)" if day.weekday() == 0 else ""
        days.append(f"{day:%A %Y-%m-%d}{closed}")
    return (
        f"{ABOUT}\nToday is {now:%A, %Y-%m-%d} and the time is {now:%H:%M}."
        f"\nTake dates from this list, never work them out yourself: {', '.join(days)}."
    )


def seats_taken(when: datetime, path: Path) -> int:
    """The most seats already booked at any one moment of a sitting that starts at `when`."""
    if not path.exists():
        return 0
    parties = []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        start = datetime.strptime(f"{row['date']} {row['time']}", "%Y-%m-%d %H:%M")
        parties.append((start.replace(tzinfo=when.tzinfo), row["guests"]))
    # Occupancy only rises when a party arrives, so checking those moments is enough.
    moments = [when] + [start for start, _ in parties if when < start < when + SITTING]
    return max(sum(n for start, n in parties if start <= m < start + SITTING) for m in moments)


def book(
    name: str, date: str, at: str, guests: int, *, now: datetime, path: Path = BOOKINGS_PATH
) -> str:
    """Save a booking if the restaurant can take it. Returns what happened, for the model."""
    try:
        when = datetime.strptime(f"{date} {at}", "%Y-%m-%d %H:%M").replace(tzinfo=now.tzinfo)
    except ValueError:
        return "Not booked: give the date as YYYY-MM-DD and the time as 24-hour HH:MM."
    if not name.strip():
        return "Not booked: ask for the caller's name."
    if guests < 1:
        return "Not booked: a booking needs at least one guest."
    if guests > MAX_GUESTS:
        return f"Not booked: more than {MAX_GUESTS} guests is arranged by the front desk."
    if when < now:
        return "Not booked: that time has already passed."
    if when.weekday() == 0:
        return "Not booked: the restaurant is closed on Mondays."
    if not any(first <= when.time() <= last for first, last in SEATINGS):
        return "Not booked: outside seating hours, 12:00 to 15:00 and 19:00 to 22:15."
    if seats_taken(when, path) + guests > SEATS:
        return "Not booked: no seats left at that time. Offer another time or day."

    reference = f"CT-{secrets.randbelow(9000) + 1000}"
    row = {"reference": reference, "name": name.strip(), "date": date, "time": at, "guests": guests}
    with path.open("a") as f:
        f.write(json.dumps(row) + "\n")
    return f"Booked for {name.strip()}, {guests} guests, {date} at {at}. Reference {reference}."
