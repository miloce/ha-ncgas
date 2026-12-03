"""Map the customer portal's billing and metering responses to sensor values."""

from __future__ import annotations

from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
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
    readings = {"balance": _number(summary.get("lastBalance")), "arrears": arrears}
    dated = [
        (when, row)
        for row in bill.get("resBillInfos") or []
        if (when := _date(row.get("readMeterDate"))) is not None
    ]
    if dated:
        when, latest = max(dated, key=lambda item: item[0])
        readings.update(
            bill_date=when,
            bill_amount=_number(latest.get("totalAmt")),
            bill_usage=_number(latest.get("gasNum")),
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


def _residential_cost(usage: Decimal) -> Decimal:
    """Apply the published standard residential tariff to year-to-date usage."""
    # https://www.ncgas.com.cn/fwyew/4.html
    first_limit = Decimal(420)
    second_limit = Decimal(660)
    return (
        min(usage, first_limit) * Decimal("3.21")
        + max(Decimal(0), min(usage, second_limit) - first_limit) * Decimal("3.53")
        + max(Decimal(0), usage - second_limit) * Decimal("4.17")
    )


def estimated_costs(
    month_usage: Decimal | None, monthly_rows: list[dict], today: date
) -> dict[str, Reading]:
    """Estimate this month's incremental charge and the current year's charge."""
    result: dict[str, Reading] = {
        "estimated_month_cost": None,
        "estimated_year_cost": None,
    }
    if month_usage is None or month_usage < 0:
        return result

    prior_usage = Decimal(0)
    if today.month > 1:
        annual_row = next(
            (
                row
                for row in monthly_rows
                if isinstance(row, dict) and str(row.get("myear")) == str(today.year)
            ),
            {},
        )
        for month in range(1, today.month):
            usage = _number(annual_row.get(f"m{month:02}"))
            if usage is None or usage < 0:
                return result
            prior_usage += usage

    year_cost = _residential_cost(prior_usage + month_usage)
    return {
        "estimated_month_cost": (year_cost - _residential_cost(prior_usage)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ),
        "estimated_year_cost": year_cost.quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        ),
    }


async def read_account(client: NcGasClient, number: str) -> dict[str, Reading]:
    """Read settlement figures and, for NB meters, recent consumption."""
    readings = bill_readings(await client.bill(number))
    is_nb_meter = await client.meter("isNbMeter", number)
    if str(is_nb_meter).lower() not in {"true", "false"}:
        raise ValueError("Invalid meter type")
    if str(is_nb_meter).lower() == "false":
        latest = await client.last_meter_reading(number)
        readings["meter_total"] = _number(latest.get("lastMrNum"))
        readings["meter_read_date"] = _date(latest.get("lastMrDate"))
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
    meter_values = meter_readings(list(rows_by_interval.values()), today)
    readings.update(meter_values)
    month_usage = meter_values["month_usage"]
    if isinstance(month_usage, Decimal) and today.month > 1:
        monthly_rows = await client.monthly_meter_usage(number, today.year)
    else:
        monthly_rows = []
    readings.update(
        estimated_costs(
            month_usage if isinstance(month_usage, Decimal) else None,
            monthly_rows,
            today,
        )
    )
    return readings
