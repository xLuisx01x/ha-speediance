"""Konstanten für die Speediance-Integration."""

DOMAIN = "speediance"

CONF_REGION = "region"
CONF_DEVICE_TYPE = "device_type"
CONF_WEIGHT_UNIT = "weight_unit"
CONF_HISTORY_DAYS = "history_days"
CONF_SCAN_MINUTES = "scan_minutes"

REGION_EU = "EU"
REGION_GLOBAL = "Global"
REGION_AUTO = "Auto"

BASE_URLS = {
    REGION_GLOBAL: "https://api2.speediance.com/api",
    REGION_EU: "https://euapi.speediance.com/api",
}

UNIT_KG = "kg"
UNIT_LBS = "lbs"
KG_TO_LBS = 2.20462

DEFAULT_DEVICE_TYPE = 1
DEFAULT_HISTORY_DAYS = 42
DEFAULT_SCAN_MINUTES = 30

# Header-Werte exakt wie die Android-App (der Server ist sehr pingelig).
APP_VERSION_CODE = "40400"
MOBILE_DEVICES = (
    '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64",'
    '"os":"","os_version":"31","manufacturer":"Google"}'
)
CODE_TOKEN_EXPIRED = 91

SERVICE_GET_WORKOUTS = "get_workouts"
SERVICE_GET_SESSION = "get_session"
SERVICE_GET_LIBRARY = "get_library"
SERVICE_CREATE_PROGRAM = "create_program"
SERVICE_RESERVE_PROGRAM = "reserve_program"
