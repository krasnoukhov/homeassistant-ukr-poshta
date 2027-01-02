# Home Assistant Ukrposhta integration

Counts the Ukrposhta parcels waiting for you at the post office, one sensor per branch,
and the ones still on their way.

## Highlights

- One entry per account, so every person in the household can have their own. Name it
  after the person: the device becomes "Ukrposhta Dmytro" and entity IDs start with
  `ukr_poshta_dmytro_`, so they don't clash with a Nova Poshta entry of the same name.
- A sensor per branch with parcels to pick up, named by place and postcode, for example
  `sensor.ukr_poshta_dmytro_delivered_parcels_in_kyiv_01001`. Its state is the number of
  parcels there; the `parcels` attribute lists their barcodes, `postcode` and `address`
  tell the branch.
- `sensor.ukr_poshta_dmytro_incoming_parcels_in_transit` counts the parcels on their way
  to you, whichever branch or door they go to. With branches picked in **Configure**,
  only the ones going there count.
- `sensor.ukr_poshta_dmytro_parcels_to_send` counts the parcels made in your account
  (status group `created`, "Створено") that you haven't handed over yet.
- All of them have a `details` attribute: per parcel its number, status and status code,
  when it was created, last updated and is `expected` (Ukrposhta's planned delivery),
  the sender and recipient, where from, the branch it goes to (or the city and postcode
  while there's no branch yet), its type, declared value and what's left to pay, and
  `redirect_to`: where Ukrposhta lets you redirect it right now (`branch`, `locker`,
  `address`; empty when it doesn't), as its app checks. The `ukr_poshta.redirect_parcel`
  action below redirects it. While a parcel waits, it also has `returns_on`, the day its storage
  ends, from the app's notifications a few minutes after the parcel. `details` isn't kept
  in history. The two sensors above also have `next_expected`, the earliest expected
  delivery. Ukrposhta has no contents description in what it lists.
- **Show parcel locker codes** in **Configure**, off by default, adds `pickup_code` to
  `details`: the code that opens the locker, also from the notifications. Every user of
  your Home Assistant can read it there, and so can anyone who sees a dashboard that shows
  it. It's never in the event below, since events are kept in history.
- `sensor.ukr_poshta_dmytro_last_update` tells when Ukrposhta last answered.
- A `ukr_poshta_parcel_status` event fires when a parcel's status changes or a new one
  shows up. Its data is the parcel's `details`, plus `entry_id`, `direction`
  (`incoming` or `sent`) and `previous_status_code`. Statuses are remembered across
  restarts, so a restart neither repeats nor misses an event.
- A branch's sensor appears with its first parcel and stays after you pick everything
  up, at 0 until the next one arrives.
- **Configure** picks the branches to have sensors for (none picks all of them), and
  **Show in English**. Ukrposhta speaks only Ukrainian, so the English status is by its
  status group (created, on the way, arrived at the branch or parcel locker, received), less
  detailed than its own names; a group without English keeps the Ukrainian name. Where parcels
  come from is in Latin letters. It starts on for a new entry when Home Assistant isn't
  set to Ukrainian.
- While Ukrposhta doesn't answer, sensors keep the last known parcels for up to a day,
  also across a Home Assistant restart.

A branch's sensor counts only incoming parcels that have arrived there: status `21700`,
"Надходження до ВПЗ", or `21761`, "Надходження до поштомату", for a parcel locker, which
gets a sensor of its own. Sent ones, deliveries to the door and picked-up ones don't count.

Ukrposhta gives dates without a time zone. They match its UTC timestamps, so they're read
as UTC.

```yaml
automation:
  - alias: Parcel arrived
    triggers:
      - trigger: event
        event_type: ukr_poshta_parcel_status
        event_data:
          direction: incoming
          status_code: "21700" # "21761" for a parcel locker
    actions:
      - action: notify.notify
        data:
          message: "{{ trigger.event.data.number }} from {{ trigger.event.data.sender }} is at {{ trigger.event.data.to }}"
```

## Redirecting a parcel

`ukr_poshta.redirect_parcel` sends an incoming parcel to another branch or parcel locker,
given by its postcode, with the same request as the Ukrposhta app. It reads the parcels
again first, so it goes by what Ukrposhta allows right now (`redirect_to`): a parcel locker
needs `locker` there. A parcel can be redirected only once. Ukrposhta can charge for it;
`to_pay` in `details` shows what's left to pay.

Its response has `result`:

- `redirected`: the parcel goes there now. `accepted`: Ukrposhta took the request, but its
  list still shows the old branch. `already`: it went there before.
- `not_allowed`, `locker_not_allowed`: Ukrposhta doesn't allow it now, so nothing was sent.
- `refused`: Ukrposhta said no; `reason` is its own message, in Ukrainian.

It also has `office` and `office_type` (`П-т` for a parcel locker), and `number` and
`postcode`. Called without `response_variable`, anything but the first three results is an
error. A postcode that isn't 5 digits or has no open office, a parcel that isn't in the
account, and Ukrposhta not answering are errors either way. `config_entry_id` picks the
account; without it, the one the parcel is in.

```yaml
automation:
  - alias: Parcels for Київ 1 to the locker
    triggers:
      - trigger: state
        entity_id: sensor.ukr_poshta_dmytro_incoming_parcels_in_transit
    variables:
      parcels: >-
        {{ state_attr('sensor.ukr_poshta_dmytro_incoming_parcels_in_transit', 'details')
           | selectattr('postcode', 'eq', '01001')
           | selectattr('redirect_to', 'contains', 'locker') | list }}
    actions:
      - repeat:
          for_each: "{{ parcels }}"
          sequence:
            - action: ukr_poshta.redirect_parcel
              data:
                number: "{{ repeat.item.number }}"
                postcode: "01301"
              response_variable: redirect
            - action: notify.notify
              data:
                message: "{{ repeat.item.number }}: {{ redirect.result }} {{ redirect.reason or '' }}"
```

A redirected parcel no longer goes to 01001, so it drops out; a refused one is tried again
on the sensor's next change, so keep the numbers tried somewhere if that matters.

## Installation

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=krasnoukhov&repository=homeassistant-ukr-poshta&category=Integration)

Open the repository in HACS with the button above, or search HACS for **Ukrposhta** and pick
`krasnoukhov/homeassistant-ukr-poshta`. Download it and restart Home Assistant.

The domain is `ukr_poshta`, so it can sit next to
[ha-ukrposhta](https://github.com/ha-parcel-integrations/ha-ukrposhta), which tracks
parcels by number under `ukrposhta`.

### Upgrading from 0.6

`pickup_code` is no longer in `details` unless you turn on **Show parcel locker codes** in
**Configure**, and no longer in the `ukr_poshta_parcel_status` event at all.

### Upgrading from 0.2

0.3.0 moved the domain from `ukrposhta` to `ukr_poshta`, and Home Assistant can't carry
an entry over to a new domain. Set it up again with the same token:

1. Delete the Ukrposhta entry under **Settings → Devices & services**, before updating.
2. Update in HACS and restart Home Assistant.
3. Add **Ukrposhta** again with the same `flutter.A_JWT` and `flutter.A_CLIENT_ID`, and
   pick the branches under **Configure** if you had.
4. Entity IDs now start with `ukr_poshta_` instead of `ukrposhta_`, and the event is
   `ukr_poshta_parcel_status`: update dashboards and automations.

## Setup

Ukrposhta has no public API for your own parcels, so the integration reads the same list
as the [my.ukrposhta.ua](https://my.ukrposhta.ua/login) web app, with that app's token:

1. Sign in at [my.ukrposhta.ua](https://my.ukrposhta.ua/login) with your phone number
   and the SMS code.
2. Open the browser's developer tools → **Application** → **Local storage** →
   `https://my.ukrposhta.ua`.
3. In Home Assistant, add the **Ukrposhta** integration and paste the values of
   `flutter.A_JWT` and `flutter.A_CLIENT_ID`. Quotes around them are fine.

The integration never asks for your password and never signs in by itself. It only
reads the shipment list, every 15 minutes.

The token lasts about a year. Two weeks before it ends, a repair says on which day, while
the parcels keep updating: repeat the steps above and paste the new values under
**Reconfigure** (in the entry's ⋮ menu), and the warning goes away. When the token has
ended, or Ukrposhta stops accepting it, Home Assistant shows a repair and asks to sign in
again the same way. Network errors and Ukrposhta's own outages don't ask for a new
token; the integration just tries again.

## Diagnostics

Diagnostics show the last HTTP status, how many records Ukrposhta returned, parcel
counts and statuses, the token's expiry and a short fingerprint of it. They don't include
the token, the client ID or any parcel.
