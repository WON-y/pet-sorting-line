"""게이트웨이 포트 자동 찾기 (communication/serial_bridge/links.py)."""
from types import SimpleNamespace as P

from communication.serial_bridge.links import MICROBIT_VID, find_microbit_port


def test_finds_single_microbit():
    ports = [P(device="COM3", vid=None), P(device="COM9", vid=MICROBIT_VID), P(device="COM4", vid=0x2341)]
    assert find_microbit_port(ports) == "COM9"


def test_none_when_no_microbit():
    assert find_microbit_port([P(device="COM3", vid=None), P(device="COM4", vid=0x2341)]) is None


def test_none_when_several_microbits():
    # 손 micro:bit도 같이 꽂혀 있으면 어느 것이 게이트웨이인지 모르므로 고르지 않는다
    ports = [P(device="COM5", vid=MICROBIT_VID), P(device="COM9", vid=MICROBIT_VID)]
    assert find_microbit_port(ports) is None
