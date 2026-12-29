"""Constants for the Ukrposhta integration."""

from datetime import timedelta

DOMAIN = "ukr_poshta"

CONF_BRANCHES = "branches"
CONF_ENGLISH = "english"
CONF_PICKUP_CODE = "pickup_code"

UPDATE_INTERVAL = timedelta(minutes=15)
# Keep the last known parcels through outages up to this long
STALE_AFTER = timedelta(days=1)
# Warn this long before the token ends
EXPIRY_WARNING = timedelta(days=14)

LOGIN_URL = "https://my.ukrposhta.ua/login"

# exec_status.code of a parcel waiting to be picked up: at a branch ("Надходження
# до ВПЗ") and in a locker ("Надходження до поштомату").
# Add codes only from live responses, not by their names.
READY_CODES = frozenset({"21700", "21761"})
# deliveryType "1" is "До відділення"; a ready parcel came with none at all
BRANCH_DELIVERY_TYPES = frozenset({"", "1"})
# status.category of a parcel on its way (another is "arrivedToOffice")
IN_TRANSIT_CATEGORY = "inTransit"
# status.category of one made in the account, not handed over ("Створено")
CREATED_CATEGORY = "created"
# Ukrposhta speaks only Ukrainian: English by status.category, the rest stays
CATEGORY_ENGLISH = {
    CREATED_CATEGORY: "Created",
    IN_TRANSIT_CATEGORY: "On the way",
    "arrivedToOffice": "Arrived at the branch",
    "arrivedToParcelLocker": "Arrived at the parcel locker",
    "shipped": "Received",
}

# Office type of a parcel locker (поштомат) in get_postoffices and in a
# parcel's ForbiddenDepartmentTypes
LOCKER_OFFICE_TYPE = "П-т"

EVENT_PARCEL_STATUS = f"{DOMAIN}_parcel_status"
