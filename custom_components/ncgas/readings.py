"""Map the customer portal's billing and metering responses to sensor values."""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from .api import NcGasClient

PORTAL_TIMEZONE = ZoneInfo("Asia/Shanghai")
type Reading = Decimal | date | datetime | None


def _number(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def bill_readings(bill: dict) -> dict[str, Reading]:
    """Keep settlement figures separate from smart-meter data."""
    summary = bill["resConsFee"]
    totals = [
        _number(summary.get(key) or 0)
        for key in ("amt", "totalRcvblPenalty", "otherFee")
    ]
    arrears = (
        sum((total for total in totals if total is not None), Decimal(0))
        if None not in totals
        else None
    )
    # Published reference rates for standard residential service.
    # https://www.ncgas.com.cn/fwyew/4.html
    readings = {
        "balance": _number(summary.get("lastBalance")),
        "arrears": arrears,
        "tier_1_price": Decimal("3.21"),
        "tier_2_price": Decimal("3.53"),
        "tier_3_price": Decimal("4.17"),
    }
    dated = [
        (when, row)
        for row in bill.get("resBillInfos") or []
        if (when := _date(row.get("readMeterDate"))) is not None
    ]
    if dated:
        when, latest = max(dated, key=lambda item: item[0])
        usage = _number(latest.get("gasNum"))
        gas_charge = _number(latest.get("gasAmt"))
        average_price = (
            (gas_charge / usage).quantize(Decimal("0.0001"))
            if gas_charge is not None and usage is not None and usage > 0
            else None
        )
        readings.update(
            bill_date=when,
            bill_amount=_number(latest.get("totalAmt")),
            bill_usage=usage,
            bill_gas_charge=gas_charge,
            bill_average_price=average_price,
        )
    return readings


def meter_readings(rows: list[dict], today: date) -> dict[str, Reading]:
    """Use the beginning of each reading interval as the consumption date."""
    readings: dict[str, Reading] = {}
    usage: dict[date, Decimal] = {}
    latest: datetime | None = None
    for row in rows:
        when = _date(row.get("lastMeterReadDate"))
        amount = _number(row.get("gasConsumption"))
        if when is not None and amount is not None:
            usage[when] = usage.get(when, Decimal(0)) + amount
        current = _number(row.get("thisReadNum"))
        if current is not None and row.get("meterReadDate"):
            read_at = datetime.fromisoformat(row["meterReadDate"])
            if read_at.tzinfo is None:
                read_at = read_at.replace(tzinfo=PORTAL_TIMEZONE)
            if latest is None or read_at > latest:
                latest = read_at
                readings["meter_total"] = current
                readings["meter_read_at"] = read_at.astimezone(UTC)
    this_month = [
        amount
        for when, amount in usage.items()
        if today.replace(day=1) <= when <= today
    ]
    readings["month_usage"] = sum(this_month, Decimal(0)) if this_month else None
    readings["yesterday_usage"] = usage.get(today - timedelta(days=1))
    return readings


async def read_account(client: NcGasClient, number: str) -> dict[str, Reading]:
    """Read settlement figures and, for NB meters, recent consumption."""
    readings = bill_readings(await client.bill(number))
    is_nb_meter = await client.meter("isNbMeter", number)
    if str(is_nb_meter).lower() not in {"true", "false"}:
        raise ValueError("Invalid meter type")
    if str(is_nb_meter).lower() == "false":
        return readings
    meter_balance = await client.meter_balance(number)
    readings["meter_balance"] = _number(meter_balance.get("zlj"))
    today = datetime.now(PORTAL_TIMEZONE).date()
    previous_month = today.replace(day=1) - timedelta(days=1)
    rows_by_interval = {}
    for month in (previous_month, today):
        first = month.replace(day=1)
        last = month.replace(day=monthrange(month.year, month.month)[1])
        rows = await client.meter(
            "gasDayConsumptionList",
            number,
            startTime=f"{first} 00:00:00",
            endTime=f"{last} 23:59:59",
        )
        for row in rows:
            interval = (
                row.get("meterNum"),
                row.get("lastMeterReadDate"),
                row.get("meterReadDate"),
            )
            rows_by_interval[interval] = row
    readings.update(meter_readings(list(rows_by_interval.values()), today))
    return readings
