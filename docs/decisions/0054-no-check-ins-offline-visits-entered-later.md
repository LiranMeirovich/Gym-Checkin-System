# 0054. No check-ins while the internet is down; staff enter the visits afterwards, and a backdated check-in comes later

- Status: Accepted
- Date: 2026-12-03

## Context
The old design ran both apps on the gym PC, so an instructor could still check people in at the desk when the internet was down. Since the move to a dedicated server (decision 0046), later in the town's server room, the desk PC reaches the admin app through the Cloudflare Tunnel like any other computer (decision 0053; access gate in milestone 6, feature 7). If the gym or the server loses internet, neither phones nor the desk can check anyone in.

Entering the visits afterwards only partly works today: a manual check-in is always recorded at the moment it's entered (decision 0033). Visits entered the same day are fine. Visits entered on a later day land on that day, which at a month's end moves them into the next month (its plan and punch card entries, so the report), and several entries for one customer within 10 minutes hit the repeat guard.

## Options
- **Keep a local way in at the gym**: the server at the gym, or the admin app reachable on the gym's own network. It keeps working offline, but puts the server, or a way into it, where it's less protected than a locked server room.
- **Accept the outage and enter visits afterwards** with today's manual check-in, the same day where possible.
- **Add a check-in with an earlier date and time** for visits during an outage, so they land on the right day and month.

## Decision
Accept that check-ins need the internet: a server locked in the server room, reached only through the tunnel, is more secure than one at the gym. During an outage, staff note who came in and enter them in the admin app once it's back, the same day if possible. A check-in with an earlier date and time will be added as its own feature. It changes check-in and report rules (a protected area), so it needs its own design: who may use it (likely managers only), how far back, how it's logged, and how it interacts with the repeat guard, plans, punch cards and reports already generated.

## Consequences
- The design doc's Availability paragraph says so, and `docs/follow-ups.md` lists the backdated check-in.
- Until that feature exists, an outage that crosses midnight, or a month's end, puts those visits on the wrong day or month.
- The gym needs a simple way to note visits during an outage (a paper list at the desk); confirm with the manager before launch.
