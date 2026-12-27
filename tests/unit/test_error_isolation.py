"""Tests for per-device error isolation and malformed device responses."""

import sys
from importlib import import_module
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

alpaca_exporter = import_module("alpaca-exporter")
exporter_core = import_module("exporter_core")

LABELS = {"device_type": "telescope", "device_number": 0, "attribute": "altitude"}


def _response(text, status=200):
    r = Mock()
    r.status_code = status
    r.text = text
    return r


@pytest.mark.parametrize("body", ["<html>oops</html>", "[1, 2]", '{"ErrorNumber": 0}'])
def test_get_value_malformed_response_returns_none_and_counts_error(body):
    with patch("requests.get", return_value=_response(body)), patch("metrics_utility.inc") as inc:
        assert alpaca_exporter.getValue("http://x/api/v1", "telescope", 0, "altitude") is None
    inc.assert_called_once_with("alpaca_error_total", LABELS)


def test_get_value_malformed_response_not_counted_when_not_recording():
    with patch("requests.get", return_value=_response("<html>")), patch("metrics_utility.inc") as inc:
        assert alpaca_exporter.getValue("http://x/api/v1", "telescope", 0, "altitude", "", False) is None
    inc.assert_not_called()


def test_process_device_missing_config_returns_empty(capsys):
    assert exporter_core.process_device("safetymonitor", 0, {}, "http://x", False, {}, {}, {}, Mock(), Mock()) == []
    assert "config/safetymonitor.yaml" in capsys.readouterr().out


def test_process_device_switch_count_unavailable_skips_switch_metrics(capsys):
    configurations = {"switch": {"metrics": [{"alpaca_name": "getswitchvalue"}]}}

    def get_value(_url, _device_type, _device_number, attribute, *_args):
        return "sw" if attribute == "name" else None

    with patch("metrics_utility.set"):
        result = exporter_core.process_device("switch", 0, configurations, "http://x", False, {}, {}, {}, get_value, get_value)
    assert [m[0] for m in result] == ["alpaca_device_connected", "alpaca_device_name"]
    assert "switch count unavailable" in capsys.readouterr().out


def test_load_configurations_warns_when_no_files(tmp_path, capsys):
    alpaca_exporter.loadConfigurations(str(tmp_path))
    assert "No configuration files found" in capsys.readouterr().out


def _run_main(process_device, argv):
    """Run main() for exactly two cycles."""
    sleeps = Mock(side_effect=[None, KeyboardInterrupt])
    with (
        patch.object(sys, "argv", ["alpaca-exporter", *argv]),
        patch("metrics_utility.metrics"),
        patch.object(alpaca_exporter, "loadConfigurations"),
        patch.object(alpaca_exporter.time, "sleep", sleeps),
        patch.object(exporter_core, "process_device", process_device),
        patch.object(exporter_core, "cleanup_stale_metrics") as cleanup,
        pytest.raises(KeyboardInterrupt),
    ):
        alpaca_exporter.main()
    return cleanup


def test_main_one_failing_device_keeps_other_devices_metrics():
    camera = ["alpaca_device_connected", {"device_type": "camera", "device_number": 0}]
    telescope = ["alpaca_device_connected", {"device_type": "telescope", "device_number": 0}]
    calls = {"n": 0}

    def process_device(device_type, _device_number, *_args):
        calls["n"] += 1
        if device_type == "camera":
            if calls["n"] > 2:
                msg = "boom"
                raise ValueError(msg)
            return [camera]
        return [telescope]

    with patch("metrics_utility.inc") as inc, patch("metrics_utility.set") as mset:
        cleanup = _run_main(process_device, ["--camera", "0", "--telescope", "0"])
    mset.assert_called_once_with("alpaca_device_connected", 0, {"device_type": "camera", "device_number": 0})
    inc.assert_called_once_with("alpaca_error_total", {"device_type": "camera", "device_number": 0, "attribute": "process_device"})
    # second cycle: camera raised, but its previous metric is carried over and telescope still reported
    previous, current = cleanup.call_args_list[1].args
    assert camera in current
    assert telescope in current
    assert previous == [camera, telescope]


def test_main_error_before_first_cycle_completes_does_not_raise_name_error(capsys):
    with patch.object(exporter_core, "get_manual_device_list", side_effect=RuntimeError("early")):
        cleanup = _run_main(Mock(), ["--camera", "0"])
    assert cleanup.call_args.args == ([], [])
    assert "early" in capsys.readouterr().out


def test_main_conflicting_modes_exit_code_1():
    with patch.object(sys, "argv", ["alpaca-exporter", "--discover", "--camera", "0"]), pytest.raises(SystemExit) as exc:
        alpaca_exporter.main()
    assert exc.value.code == 1
