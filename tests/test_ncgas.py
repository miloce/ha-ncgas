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
REGULAR_ACCOUNT = "00000003"
SENSOR_COUNT = 7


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
        stale_next = False
        calls = []
        today = datetime.now(readings.PORTAL_TIMEZONE).date()
        monthly = {f"m{month:02}": "0" for month in range(1, 13)}
        meters = {
            ACCOUNT: {"balance": "68.00", "usage": "5", "total": "25.2"},
            SECOND_ACCOUNT: {"balance": "92.00", "usage": "2", "total": "412.8"},
        }

        async def portal(request):
            nonlocal client_key, logins, stale_next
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
                if stale_next:
                    stale_next = False
                    # The portal answers a dead key-exchange session with 999.
                    return web.json_response(
                        {
                            "success": False,
                            "code": "999",
                            "msg": "网络不给力，请稍后重试",
                        }
                    )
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
                            {"consNo": REGULAR_ACCOUNT, "domainId": 30},
                        ]
                    },
                ]
            elif path == "/api/micro/bill/arrearage":
                number = api.decrypt_payload(body, session)["consNo"]
                assert number in meters
                obj = {"zlj": meters[number]["balance"]}
            elif path == "/ncgasApi/nbMeter/isNbMeter":
                assert body["consNo"] in {*meters, REGULAR_ACCOUNT}
                assert request.headers["busyToken"] == "test-business-token"
                return web.json_response(
                    {
                        "success": True,
                        "obj": "false" if body["consNo"] == REGULAR_ACCOUNT else "true",
                    }
                )
            elif path == "/ncgasApi/nbMeter/gasMonthConsumptionList":
                assert body == {
                    "consNo": body["consNo"],
                    "startTime": f"{today.year}-01-01 00:00:00",
                    "endTime": f"{today.year}-12-31 23:59:59",
                }
                rows = dict(monthly)
                if body["consNo"] == ACCOUNT:
                    rows["m01"] = "418"
                return web.json_response(
                    {"success": True, "obj": [{"myear": str(today.year), **rows}]}
                )
            else:
                assert path == "/ncgasApi/nbMeter/gasDayConsumptionList"
                number = body["consNo"]
                assert number in meters
                obj = [
                    {
                        "lastMeterReadDate": str(today),
                        "meterReadDate": f"{today} 06:00:00",
                        "gasConsumption": meters[number]["usage"],
                        "thisReadNum": meters[number]["total"],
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

                # Only NB smart meters become devices; the regular meter is skipped.
                assert set(poller.data) == {ACCOUNT, SECOND_ACCOUNT}

                values = poller.data[ACCOUNT]
                assert values["meter_balance"] == Decimal("68.00")
                assert values["meter_total"] == Decimal("25.2")
                assert values["month_usage"] == Decimal(5)
                assert values["yesterday_usage"] is None
                assert values["meter_read_at"].tzinfo is not None

                expected = readings.estimated_costs(
                    Decimal(5),
                    [{"myear": str(today.year), **monthly, "m01": "418"}],
                    today,
                )
                assert (
                    values["estimated_month_cost"] == expected["estimated_month_cost"]
                )
                assert values["estimated_year_cost"] == expected["estimated_year_cost"]
                assert values["estimated_month_cost"] == Decimal(
                    "16.05" if today.month == 1 else "17.01"
                )

                devices = device_registry.async_get(hass)
                entities = entity_registry.async_get(hass)
                for number, balance, total in (
                    (ACCOUNT, "68.00", "25.2"),
                    (SECOND_ACCOUNT, "92.00", "412.8"),
                ):
                    device = devices.async_get_device(identifiers={("ncgas", number)})
                    assert device is not None
                    assert device.config_entries == {entry.entry_id}
                    assert device.name == f"南昌燃气 {number}"
                    sensors = entity_registry.async_entries_for_device(
                        entities, device.id
                    )
                    assert len(sensors) == SENSOR_COUNT
                    assert all(
                        sensor.unique_id.startswith(f"{number}_") for sensor in sensors
                    )
                    for key, expected_state in (
                        ("meter_balance", Decimal(balance)),
                        ("meter_total", Decimal(total)),
                    ):
                        entity_id = entities.async_get_entity_id(
                            "sensor", "ncgas", f"{number}_{key}"
                        )
                        state = hass.states.get(entity_id)
                        assert state.attributes["unit_of_measurement"] in {
                            "CNY",
                            "m³",
                        }
                        assert Decimal(state.state) == expected_state

                assert (
                    devices.async_get_device(identifiers={("ncgas", REGULAR_ACCOUNT)})
                    is None
                )
                assert len(hass.states.async_all("sensor")) == 2 * SENSOR_COUNT
                assert logins == 2
                # Billing history is no longer part of the refresh cycle.
                assert "/api/micro/bill/ncBill" not in calls
                assert "/api/readMeter/lastNum" not in calls

                stale_next = True
                await poller.async_refresh()
                assert poller.last_update_success
                assert logins == 3
                assert calls.count("/api/micro/bill/arrearage") == 4
                assert await hass.config_entries.async_unload(entry.entry_id)

                # Upgrading from a build that exposed billing sensors drops them.
                registry = entity_registry.async_get(hass)
                stale = registry.async_get_or_create(
                    "sensor", "ncgas", f"{ACCOUNT}_balance", config_entry=entry
                )
                assert registry.async_get(stale.entity_id) is not None
                assert await hass.config_entries.async_setup(entry.entry_id)
                await hass.async_block_till_done()
                assert registry.async_get(stale.entity_id) is None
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
