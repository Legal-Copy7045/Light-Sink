import pytest

from custom_components.light_sink.cloud import (
    CyncCloudError,
    clean_code,
    login_error,
    homes_from_subscriptions,
    mesh_id_from_device_id,
    normalise_mac,
    parse_home,
)

# Synthetic export, shaped like the Cync API's answers
HOME = {
    "id": 123456789,
    "product_id": "prod0001",
    "name": "Test Home",
    "mac": "ABCDEF012345",
    "access_key": 424242,
}
HUB_ENTRY = {"id": 555, "product_id": "prod0002", "name": ""}
PROPERTIES = {
    "groupsArray": [
        {"groupID": 32769, "displayName": "Tops", "deviceIDArray": [7, 12]},
        {"groupID": 32770, "displayName": "Has unknown", "deviceIDArray": [12, 99]},
        {"groupID": 32771, "displayName": "Only unknown", "deviceIDArray": [99]},
        {"groupID": 5, "displayName": "Not a group address", "deviceIDArray": [7]},
        {"displayName": "No id"},
    ],
    "bulbsArray": [
        {
            "deviceID": 123456789012,
            "displayName": "Left Strip",
            "mac": "AABBCC000001",
            "deviceType": 72,
            "firmwareVersion": "1.2.3",
            "wifiMac": "AABBCC0000F1",
        },
        {
            "deviceID": 1234567891007,
            "displayName": "Right Strip",
            "mac": "aa:bb:cc:00:00:02",
            "deviceType": 72,
            "firmwareVersion": "1.2.3",
        },
        {"deviceID": 123456789003, "displayName": "No MAC", "deviceType": 72},
        {"deviceID": "garbage", "displayName": "Bad", "mac": "AABBCC000009", "deviceType": 1},
        {
            "deviceID": 123456789012,
            "displayName": "Duplicate id",
            "mac": "AABBCC000003",
            "deviceType": 72,
        },
    ]
}


def test_normalise_mac():
    assert normalise_mac("aabbcc000001") == "AA:BB:CC:00:00:01"
    assert normalise_mac("AA-BB-CC-00-00-01") == "AA:BB:CC:00:00:01"
    with pytest.raises(ValueError):
        normalise_mac("AABBCC")


def test_mesh_id():
    assert mesh_id_from_device_id(123456789012) == 12
    assert mesh_id_from_device_id("1234567891007") == 7
    with pytest.raises(ValueError):
        mesh_id_from_device_id(123456789000)  # would be broadcast
    with pytest.raises(ValueError):
        mesh_id_from_device_id("12345")


def test_homes_skip_hub_entries_and_raise_on_error():
    assert homes_from_subscriptions([HOME, HUB_ENTRY, "junk"]) == [HOME]
    with pytest.raises(CyncCloudError):
        homes_from_subscriptions({"error": {"msg": "Access-Token Expired", "code": 4031021}})


def test_parse_home():
    result = parse_home(HOME, PROPERTIES)
    assert result["mesh_name"] == "ABCDEF012345"
    assert result["mesh_password"] == "424242"
    assert result["devices"] == [
        {"mesh_id": 7, "name": "Right Strip", "mac": "AA:BB:CC:00:00:02", "device_type": 72, "firmware": "1.2.3"},
        {"mesh_id": 12, "name": "Left Strip", "mac": "AA:BB:CC:00:00:01", "device_type": 72, "firmware": "1.2.3"},
    ]


def test_parse_home_needs_credentials_and_devices():
    with pytest.raises(CyncCloudError):
        parse_home({"id": 1, "name": "x"}, PROPERTIES)
    with pytest.raises(CyncCloudError):
        parse_home(HOME, {"bulbsArray": []})
    with pytest.raises(CyncCloudError):
        parse_home(HOME, {})


def test_parsed_credentials_work_with_cync_lan():
    from cync_lan.ble_mesh import mesh_credentials_from_home

    name, password = mesh_credentials_from_home(HOME)
    result = parse_home(HOME, PROPERTIES)
    assert (result["mesh_name"], result["mesh_password"]) == (name, password)


def test_clean_code():
    assert clean_code("\u200b012345\u200b") == "012345"
    assert clean_code(" 012 345 ") == "012345"
    assert clean_code("Code: 012345") == "012345"


def test_login_error_tells_password_from_code():
    pw = login_error(400, {"error": {"msg": "password error", "code": 4001007}})
    assert pw.password_wrong and str(pw) == "password error (4001007)"
    code = login_error(400, {"error": {"msg": "two factor code error", "code": 4041011}})
    assert not code.password_wrong
    assert str(login_error(502, None)) == "HTTP 502"


def test_groups_are_parsed():
    groups = parse_home(HOME, PROPERTIES)["groups"]
    assert groups == [
        {"address": 32769, "name": "Tops", "mesh_ids": [7, 12]},
        {"address": 32770, "name": "Has unknown", "mesh_ids": [12]},
    ]
