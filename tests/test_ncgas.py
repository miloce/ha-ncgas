"""Exercise the password flow against a synthetic portal using real HA helpers."""

import os
from asyncio import run
from base64 import b64decode, b64encode
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from shutil import copytree

from aiohttp import ClientSession, TCPConnector, ThreadedResolver, web
from aiohttp.test_utils import TestServer
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_der_public_key,
)
from homeassistant import config_entries, loader
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry, entity_registry

from custom_components.ncgas import api, config_flow, coordinator, readings

LOGIN = {CONF_USERNAME: "13900000000", CONF_PASSWORD: "test-only-password"}
ACCOUNT = "00000001"
SECOND_ACCOUNT = "00000002"
BILL = {
    "resConsFee": {
        "lastBalance": "56.00",
        "amt": "3.1",
        "totalRcvblPenalty": "0.02",
        "otherFee": "0.10",
    },
    "resBillInfos": [
        {"readMeterDate": "2026-11-01", "totalAmt": "12.10", "gasNum": "4.1"},
        {
            "readMeterDate": "2026-12-01",
            "totalAmt": "21.00",
            "gasNum": "6.0",
            "gasAmt": "20.22",
        },
    ],
}


def _public_key(key):
    return b64encode(
        key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    ).decode()


def test_password_flow_and_multiple_bound_accounts(monkeypatch, tmp_path):
    if os.name == "nt":
        monkeypatch.setattr(os, "fchmod", lambda _fd, _mode: None, raising=False)

    async def scenario():
        copytree(Path(api.__file__).parent, tmp_path / "custom_components" / "ncgas")
        private_key = rsa.generate_private_key(65537, 1024)
        client_key = None
        logins = 0
        expire_next = False
        calls = []
        today = datetime.now(readings.PORTAL_TIMEZONE).date()

        async def portal(request):
            nonlocal client_key, logins, expire_next
            path = request.path
            calls.append(path)
            body = await request.json() if request.method == "POST" else {}
            if path == "/api/sec/serverKey":
                assert not request.headers["token"]
                client_key = load_der_public_key(b64decode(body["key"]))
                return web.json_response(
                    {
                        "success": True,
                        "obj": {"key": "session-id", "data": _public_key(private_key)},
                    }
                )
            if path == "/api/app/busyToken":
                return web.json_response(
                    {"success": True, "obj": "test-business-token"}
                )
            session = api.PortalSession(
                private_key, client_key, "session-id", b"0123456789ABCDEF"
            )
            if path == "/api/login/doLoginByPwd":
                assert request.headers["secret"] == "session-id"
                assert request.headers["busyToken"] == "test-business-token"
                login = api.decrypt_payload(body, session)
                assert login["mobile"] == LOGIN[CONF_USERNAME]
                assert login["wechatProId"] == ""
                if login["password"] != LOGIN[CONF_PASSWORD]:
                    return web.json_response(
                        api.encrypt_payload({"success": False, "code": "999"}, session)
                    )
                logins += 1
                obj = {"token": "test-authenticated-token"}
            elif path == "/api/gascard/getDomainCarData":
                assert request.headers["token"] == "test-authenticated-token"
                if expire_next:
                    expire_next = False
                    return web.json_response({"success": False, "code": "120"})
                assert api.decrypt_payload(body, session) == {}
                obj = [
                    {
                        "datas": [
                            {"consNo": ACCOUNT, "domainId": 30},
                            {"consNo": "other-region", "domainId": 12},
                        ]
                    },
                    {
                        "datas": [
                            {"consNo": ACCOUNT, "domainId": 30},
                            {"consNo": SECOND_ACCOUNT, "domainId": 30},
                        ]
                    },
                ]
            elif path == "/api/micro/bill/ncBill":
                assert request.headers["token"] == "test-authenticated-token"
                number = api.decrypt_payload(body, session)["consNo"]
                assert number in {ACCOUNT, SECOND_ACCOUNT}
                obj = (
                    BILL
                    if number == ACCOUNT
                    else {
                        "resConsFee": {"lastBalance": "92.00"},
                        "resBillInfos": BILL["resBillInfos"],
                    }
                )
            elif path == "/api/readMeter/lastNum":
                assert request.headers["token"] == "test-authenticated-token"
                assert api.decrypt_payload(body, session) == {"consNo": SECOND_ACCOUNT}
                obj = {"lastMrNum": "412.8", "lastMrDate": "2026-11-23"}
            elif path == "/api/micro/bill/arrearage":
                assert api.decrypt_payload(body, session) == {"consNo": ACCOUNT}
                obj = {"zlj": "68.00"}
            elif path == "/ncgasApi/nbMeter/isNbMeter":
                assert body["consNo"] in {ACCOUNT, SECOND_ACCOUNT}
                assert request.headers["busyToken"] == "test-business-token"
                return web.json_response(
                    {
                        "success": True,
                        "obj": "true" if body["consNo"] == ACCOUNT else "false",
                    }
                )
            elif path == "/ncgasApi/nbMeter/gasMonthConsumptionList":
                assert body == {
                    "consNo": ACCOUNT,
                    "startTime": f"{today.year}-01-01 00:00:00",
                    "endTime": f"{today.year}-12-31 23:59:59",
                }
                amounts = {f"m{month:02}": "0" for month in range(1, 13)}
                obj = [{"myear": str(today.year), **amounts, "m01": "418"}]
                return web.json_response({"success": True, "obj": obj})
            else:
                assert path == "/ncgasApi/nbMeter/gasDayConsumptionList"
                assert body["consNo"] == ACCOUNT
                obj = [
                    {
                        "lastMeterReadDate": str(today),
                        "meterReadDate": f"{today} 06:00:00",
                        "gasConsumption": "5",
                        "thisReadNum": "25.2",
                    }
                ]
                return web.json_response({"success": True, "obj": obj})
            return web.json_response(
                api.encrypt_payload({"success": True, "obj": obj}, session)
            )

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", portal)
        connector = TCPConnector(resolver=ThreadedResolver())
        async with (
            TestServer(app) as server,
            ClientSession(connector=connector) as session,
        ):
            monkeypatch.setattr(api, "ORIGIN", str(server.make_url("/")).rstrip("/"))
            monkeypatch.setattr(
                config_flow, "async_get_clientsession", lambda _: session
            )
            monkeypatch.setattr(
                coordinator, "async_get_clientsession", lambda _: session
            )
            hass = HomeAssistant(str(tmp_path))
            loader.async_setup(hass)
            hass.config_entries = config_entries.ConfigEntries(hass, {})
            try:
                await hass.config_entries.async_initialize()
                await device_registry.async_load(hass)
                await entity_registry.async_load(hass)
                form = await hass.config_entries.flow.async_init(
                    "ncgas", context={"source": config_entries.SOURCE_USER}
                )
                assert form["type"] is FlowResultType.FORM
                assert set(form["data_schema"].schema) == {CONF_USERNAME, CONF_PASSWORD}
                rejected = await hass.config_entries.flow.async_configure(
                    form["flow_id"], {**LOGIN, CONF_PASSWORD: "incorrect"}
                )
                assert rejected["errors"] == {"base": "invalid_auth"}
                result = await hass.config_entries.flow.async_configure(
                    form["flow_id"], LOGIN
                )
                assert result["type"] is FlowResultType.CREATE_ENTRY
                await hass.async_block_till_done()
                entry = result["result"]
                assert entry.state is config_entries.ConfigEntryState.LOADED
                poller = entry.runtime_data
                values = poller.data[ACCOUNT]
                assert values["balance"] == Decimal("56.00")
                assert values["arrears"] == Decimal("3.22")
                assert values["bill_amount"] == Decimal("21.00")
                assert values["bill_date"] == date(2026, 12, 1)
                assert values["meter_total"] == Decimal("25.2")
                assert values["meter_balance"] == Decimal("68.00")
                assert values["month_usage"] == 5
                month_cost = Decimal("16.05" if today.month == 1 else "17.01")
                year_cost = Decimal("16.05" if today.month == 1 else "1358.79")
                assert values["yesterday_usage"] is None
                assert set(poller.data) == {ACCOUNT, SECOND_ACCOUNT}
                devices = device_registry.async_get(hass)
                entities = entity_registry.async_get(hass)
                for number, balance, count in (
                    (ACCOUNT, "56.00", 12),
                    (SECOND_ACCOUNT, "92.00", 7),
                ):
                    device = devices.async_get_device(identifiers={("ncgas", number)})
                    assert device is not None
                    assert device.config_entries == {entry.entry_id}
                    assert device.name == f"南昌燃气 {number}"
                    sensors = entity_registry.async_entries_for_device(
                        entities, device.id
                    )
                    assert len(sensors) == count
                    assert all(
                        sensor.unique_id.startswith(f"{number}_") for sensor in sensors
                    )
                    balance_sensor = next(
                        sensor
                        for sensor in sensors
                        if sensor.unique_id == f"{number}_balance"
                    )
                    assert Decimal(
                        hass.states.get(balance_sensor.entity_id).state
                    ) == Decimal(balance)
                for key, expected in (
                    ("estimated_month_cost", month_cost),
                    ("estimated_year_cost", year_cost),
                ):
                    entity_id = entities.async_get_entity_id(
                        "sensor", "ncgas", f"{ACCOUNT}_{key}"
                    )
                    state = hass.states.get(entity_id)
                    assert state.attributes["unit_of_measurement"] == "CNY"
                    assert Decimal(state.state) == expected
                    assert (
                        entities.async_get_entity_id(
                            "sensor", "ncgas", f"{SECOND_ACCOUNT}_{key}"
                        )
                        is None
                    )
                regular_total = entities.async_get_entity_id(
                    "sensor", "ncgas", f"{SECOND_ACCOUNT}_meter_total"
                )
                assert Decimal(hass.states.get(regular_total).state) == Decimal("412.8")
                regular_date = entities.async_get_entity_id(
                    "sensor", "ncgas", f"{SECOND_ACCOUNT}_meter_read_date"
                )
                assert hass.states.get(regular_date).state == "2026-11-23"
                assert len(hass.states.async_all("sensor")) == 19
                assert logins == 2

                expire_next = True
                await poller.async_refresh()
                assert poller.last_update_success
                assert logins == 3
                assert calls.count("/api/micro/bill/ncBill") == 4
                assert await hass.config_entries.async_unload(entry.entry_id)
            finally:
                await hass.async_stop(force=True)

    run(scenario())


def test_meter_assigns_usage_to_interval_start_at_month_boundary():
    result = readings.meter_readings(
        [
            {
                "lastMeterReadDate": "2026-11-30",
                "meterReadDate": "2026-12-01 00:15:00",
                "gasConsumption": "1.5",
                "thisReadNum": "15.5",
            },
            {
                "lastMeterReadDate": "2026-12-01",
                "meterReadDate": "2026-12-02 00:00:00",
                "gasConsumption": "0",
                "thisReadNum": "15.5",
            },
        ],
        date(2026, 12, 1),
    )
    assert result["month_usage"] == 0
    assert result["yesterday_usage"] == Decimal("1.5")
    assert result["meter_read_at"] == datetime(2026, 12, 1, 16, tzinfo=UTC)


def test_estimated_costs_split_consumption_across_both_tier_limits():
    assert readings.estimated_costs(
        Decimal(260), [{"myear": "2026", "m01": "410"}], date(2026, 2, 20)
    ) == {
        "estimated_month_cost": Decimal("921.00"),
        "estimated_year_cost": Decimal("2237.10"),
    }


def test_estimated_costs_reset_in_january_and_require_reported_usage():
    assert readings.estimated_costs(
        Decimal(5), [{"myear": "2026", "m12": "700"}], date(2027, 1, 8)
    ) == {
        "estimated_month_cost": Decimal("16.05"),
        "estimated_year_cost": Decimal("16.05"),
    }
    unknown = {"estimated_month_cost": None, "estimated_year_cost": None}
    assert readings.estimated_costs(Decimal(5), [], date(2027, 2, 8)) == unknown
    assert readings.estimated_costs(None, [], date(2027, 1, 8)) == unknown
