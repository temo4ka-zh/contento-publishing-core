"""Compare declared persona attributes without inferring network location."""

import re
from functools import lru_cache
from importlib.resources import files
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


@lru_cache(maxsize=1)
def geographic_data():
    root = files("tzdata.zoneinfo")
    countries = set()
    for line in root.joinpath("iso3166.tab").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            countries.add(line.split("\t", 1)[0])
    zones = {}
    for line in root.joinpath("zone.tab").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            country, _, timezone, *_ = line.split("\t")
            zones.setdefault(timezone, set()).add(country)
    return countries, zones


class PersonaAttributes(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    country: str | None = Field(default=None, max_length=2)
    city: str | None = Field(default=None, min_length=1, max_length=120)
    timezone: str | None = Field(default=None, max_length=100)
    locale: str | None = Field(default=None, max_length=35)
    asn: int | None = Field(default=None, strict=True, ge=1, le=4294967295)
    network_country: str | None = Field(default=None, max_length=2)
    device_timezone: str | None = Field(default=None, max_length=100)
    device_locale: str | None = Field(default=None, max_length=35)

    @field_validator("country", "network_country")
    @classmethod
    def valid_country(cls, value):
        if value is None:
            return value
        value = value.upper()
        if value not in geographic_data()[0]:
            raise ValueError("Expected an ISO 3166-1 alpha-2 country code")
        return value

    @field_validator("timezone", "device_timezone")
    @classmethod
    def valid_timezone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError("Expected an IANA timezone") from None
        return value

    @field_validator("locale", "device_locale")
    @classmethod
    def valid_locale(cls, value):
        if value is None:
            return value
        if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", value):
            raise ValueError("Expected a language tag such as ru-RU")
        parts = value.split("-")
        return "-".join(
            [
                parts[0].lower(),
                *(p.upper() if len(p) == 2 and p.isalpha() else p for p in parts[1:]),
            ]
        )


def locale_region(locale):
    if not locale:
        return None
    for part in locale.split("-")[1:]:
        if len(part) == 2 and part.isalpha() and part.upper() in geographic_data()[0]:
            return part.upper()
    return None


def consistency_report(persona):
    warnings = []
    unverified = []
    country = persona["country"]
    timezone = persona["timezone"]
    locale = persona["locale"]
    network_country = persona["network_country"]
    device_timezone = persona["device_timezone"]
    device_locale = persona["device_locale"]

    def compare(name, a, b, description):
        if not a or not b:
            unverified.append(name)
        elif a != b:
            warnings.append({"code": name.upper() + "_MISMATCH", "message": description})

    if not country or not timezone or timezone not in geographic_data()[1]:
        unverified.append("country_timezone")
    elif country not in geographic_data()[1][timezone]:
        warnings.append(
            {
                "code": "COUNTRY_TIMEZONE_MISMATCH",
                "message": "Страна и часовой пояс могут не совпадать.",
            }
        )
    compare("country_locale", country, locale_region(locale), "Регион языка отличается от страны.")
    compare(
        "country_network",
        country,
        network_country,
        "Заявленная страна сети отличается от страны персоны.",
    )
    compare(
        "device_timezone",
        timezone,
        device_timezone,
        "Часовой пояс устройства отличается от персоны.",
    )
    compare("device_locale", locale, device_locale, "Язык устройства отличается от персоны.")
    # An ASN identifies a network, not a trustworthy country or IP location.
    unverified.append("asn_geolocation")
    # Matching operator-entered fields does not attest a network or device measurement.
    unverified.extend(("network_observation", "device_observation"))
    return {
        "status": "warning" if warnings else "incomplete" if unverified else "consistent",
        "warnings": warnings,
        "unverified": unverified,
    }
