# Home Assistant Ukrposhta integration

Counts the Ukrposhta parcels waiting for you at the post office: one sensor per branch.

## Highlights

- One entry per account, so every person in the household can have their own.
- A sensor per branch with parcels to pick up, for example
  `sensor.dmytro_delivered_parcels_in_kyiv_1`. Its state is the number of
  parcels there; the `parcels` attribute lists their barcodes, `postcode` and `address`
  tell the branch.
- A branch's sensor appears with its first parcel and stays after you pick everything
  up, as `unavailable` until the next one arrives.
- **Configure** picks the branches to have sensors for. Pick none to have all of them.
- While Ukrposhta doesn't answer, sensors keep the last known parcels for up to a day.

Only incoming parcels that have arrived at a branch count (status `21700`, "Надходження
до ВПЗ"). Parcels on the way, sent ones, deliveries to the door and picked-up ones don't.

## Installation

Add `https://github.com/krasnoukhov/homeassistant-ukrposhta` to HACS as a custom
repository (type **Integration**), install **Ukrposhta** and restart Home Assistant.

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

The token lasts about a year. When it expires, or Ukrposhta stops accepting it, Home
Assistant shows a repair and asks to sign in again: repeat the steps above and paste the
new values under **Reconfigure**. Network errors and Ukrposhta's own outages don't ask
for a new token; the integration just tries again.

## Diagnostics

Diagnostics show the last HTTP status, how many records Ukrposhta returned, the token's
expiry and a short fingerprint of it. They don't include the token, the client ID or
any parcel.
