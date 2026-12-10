from custom_components.light_sink.models import default_selection, is_colour_light, is_strip, model_name


def test_strip_types():
    assert is_strip(72) and is_strip(71)
    assert not is_strip(43)  # under-cabinet bar
    assert is_colour_light(43)
    assert "Strip" in model_name(72)
    assert model_name(99999) == "Cync device type 99999"


def test_default_selection_prefers_strips():
    devices = [
        {"mesh_id": 1, "device_type": 72},
        {"mesh_id": 2, "device_type": 43},
        {"mesh_id": 3, "device_type": 71},
    ]
    assert default_selection(devices) == [1, 3]
    assert default_selection([{"mesh_id": 2, "device_type": 43}]) == [2]
