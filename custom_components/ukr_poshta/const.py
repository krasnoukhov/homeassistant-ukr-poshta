"""Constants for the Ukrposhta integration."""

from datetime import timedelta

DOMAIN = "ukr_poshta"

CONF_BRANCHES = "branches"

UPDATE_INTERVAL = timedelta(minutes=15)
# Keep the last known parcels through outages up to this long
STALE_AFTER = timedelta(days=1)

LOGIN_URL = "https://my.ukrposhta.ua/login"

# exec_status.code of a parcel waiting at the branch ("Надходження до ВПЗ").
# Add codes only from live responses, not by their names.
READY_CODES = frozenset({"21700"})
# deliveryType "1" is "До відділення"; a ready parcel came with none at all
BRANCH_DELIVERY_TYPES = frozenset({"", "1"})
# status.category of a parcel on its way (another is "arrivedToOffice")
IN_TRANSIT_CATEGORY = "inTransit"

EVENT_PARCEL_STATUS = f"{DOMAIN}_parcel_status"
